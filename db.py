"""Storage for FinNex: SQLite by default, PostgreSQL when DATABASE_URL is set.

Every row belongs to a user. The current user is held in a context variable that the web layer sets
per request (db.set_user), so query helpers stay free of user-id plumbing and cannot forget the filter.
Dummy data only.
"""
import json
import contextvars
import os
import random
import re
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

def _clean_database_url(raw):
    """Accept the bare URL, or a pasted `.env` snippet / `psql '...'` command, and return the first postgres URL."""
    m = re.search(r"postgres(?:ql)?://[^\s\"']+", raw or "")
    return m.group(0) if m else (raw or "").strip()


DATABASE_URL = _clean_database_url(os.getenv("DATABASE_URL", ""))
IS_PG = DATABASE_URL.startswith(("postgres://", "postgresql://"))
if DATABASE_URL and not IS_PG:
    import logging
    logging.getLogger("db").error("DATABASE_URL is set but does not start with postgresql://, so SQLite is being used.")
DB_PATH = os.getenv("DB_PATH", os.path.join(os.path.dirname(__file__), "data", "finance.db"))
TZ = ZoneInfo(os.getenv("APP_TZ", "Asia/Kolkata"))

CATEGORIES = [
    "Food & Dining", "Groceries", "Transport", "Shopping",
    "Bills & Utilities", "Entertainment", "Education", "Health", "Other",
]

DEFAULT_BUDGETS = {
    "Food & Dining": 6000, "Groceries": 4000, "Transport": 2500, "Shopping": 3000,
    "Bills & Utilities": 3500, "Entertainment": 2000, "Education": 1500,
    "Health": 1500, "Other": 1000,
}

# Choices offered for custom categories (kept to fixed lists so nothing arbitrary is stored or rendered)
ICONS = ["paw", "home", "plane", "gift", "coffee", "glass", "gamepad", "dumbbell", "sparkles", "baby", "car", "phone",
         "receipt", "grad", "wrench", "briefcase", "sprout", "music", "book", "pill", "pizza", "fuel", "puzzle", "wallet"]
COLORS = ["#004225", "#5E8B6E", "#6B7B2E", "#B8964A", "#8A6A1F", "#A08C6A", "#4A4A4A", "#7D8076", "#5B6770", "#7A2E2A"]
_OLD_COLORS = ["#059669", "#166534", "#0D9488", "#0284C7", "#4F46E5", "#7C3AED", "#DC2626", "#991B1B", "#65A30D", "#64748B"]  # forest/emerald era
# Categories saved before the switch to line icons stored an emoji and an older colour: show them with the new set.
_LEGACY_ICONS = dict(zip(["🐶", "🏠", "✈️", "🎁", "☕", "🍺", "🎮", "🏋️", "💄", "👶", "🚗", "📱", "🧾", "🎓", "🛠️", "💼",
                          "🌱", "🎵", "📚", "💊", "🍕", "⛽", "🧸", "💰"], ICONS))
_LEGACY_COLORS = dict(zip(["#ff9500", "#34c759", "#007aff", "#ff2d55", "#ffb400", "#af52de", "#5856d6", "#00c7be", "#a2845e", "#8e8e93"],
                          ["#059669", "#166534", "#0284C7", "#DC2626", "#65A30D", "#7C3AED", "#4F46E5", "#0D9488", "#64748B", "#64748B"]))
_LEGACY_COLORS.update({"#DB2777": "#DC2626", "#E11D48": "#991B1B"})  # pinks from the first green palette
_LEGACY_COLORS = {k: dict(zip(_OLD_COLORS, COLORS)).get(v, v) for k, v in _LEGACY_COLORS.items()} | dict(zip(_OLD_COLORS, COLORS))
MAX_CUSTOM_CATEGORIES = 20
_SPLIT_TABLES = ("split_shares", "split_settlements", "split_expenses", "split_members", "split_groups")  # children first
_user = contextvars.ContextVar("bb_user_id", default=None)


def set_user(user_id):
    return _user.set(user_id)


def clear_user():
    _user.set(None)


def uid():
    v = _user.get()
    if v is None:
        raise RuntimeError("No current user: call db.set_user() first.")
    return v


def today() -> date:
    return datetime.now(TZ).date()


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


# ---------------- connection layer (SQLite / PostgreSQL) ----------------
class _Conn:
    """Thin wrapper giving both engines the same API: execute / insert / many / script."""

    def __init__(self, raw):
        self.raw = raw

    def execute(self, sql, args=()):
        if IS_PG:
            sql = sql.replace("?", "%s")
        return self.raw.execute(sql, tuple(args))

    def insert(self, sql, args=()):
        """Run an INSERT and return the new row id."""
        if IS_PG:
            return self.raw.execute(sql.replace("?", "%s") + " RETURNING id", tuple(args)).fetchone()["id"]
        return self.raw.execute(sql, tuple(args)).lastrowid

    def many(self, sql, rows):
        rows = [tuple(r) for r in rows]
        if IS_PG:  # psycopg 3 pipelines executemany: one round trip instead of one per row
            with self.raw.cursor() as cur:
                cur.executemany(sql.replace("?", "%s"), rows)
        else:
            self.raw.executemany(sql, rows)

    def script(self, ddl):
        for stmt in (s.strip() for s in ddl.split(";")):
            if stmt:
                self.raw.execute(stmt)


def _open_raw():
    if IS_PG:
        import psycopg
        from psycopg.rows import dict_row
        return psycopg.connect(DATABASE_URL, row_factory=dict_row, connect_timeout=15)
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    raw = sqlite3.connect(DB_PATH)
    raw.row_factory = sqlite3.Row
    raw.execute("PRAGMA foreign_keys = ON")
    return raw


# One web request = one database connection. Opening a connection to a hosted database costs hundreds of
# milliseconds (TLS and login), so every query of a request shares it instead of opening its own.
_request = contextvars.ContextVar("bb_request_conn", default=None)


_tls = threading.local()   # PostgreSQL only: each server thread keeps its connection between requests


def _pg_shared():
    """A long-lived connection for this thread. Reconnecting costs ~2 s to a remote database, so it is kept
    open, and checked with a cheap ping when it has been idle (the host may have closed it)."""
    raw, last = getattr(_tls, "raw", None), getattr(_tls, "last", 0.0)
    if raw is not None:
        try:
            if raw.closed:
                raise RuntimeError("closed")
            if time.monotonic() - last > 20:
                raw.execute("SELECT 1")
                raw.rollback()
        except Exception:
            try:
                raw.close()
            except Exception:
                pass
            raw = None
    if raw is None:
        raw = _tls.raw = _open_raw()
    _tls.last = time.monotonic()
    return raw


def begin_request():
    _request.set({"raw": None})


def end_request():
    holder = _request.get()
    _request.set(None)
    if holder and holder["raw"] is not None:
        try:
            if IS_PG:
                holder["raw"].rollback()      # leave the shared connection clean; keep it open
                _tls.last = time.monotonic()
            else:
                holder["raw"].close()
        except Exception:
            _tls.raw = None


@contextmanager
def conn():
    """Yield a connection; commit on success, roll back on error. Reused within a web request, otherwise opened and closed here."""
    holder = _request.get()
    if holder is not None:
        if holder["raw"] is None:
            holder["raw"] = _pg_shared() if IS_PG else _open_raw()
        raw = holder["raw"]
        try:
            yield _Conn(raw)
            raw.commit()
        except Exception:
            try:
                raw.rollback()
            except Exception:
                holder["raw"] = None  # connection is unusable: open a fresh one next time
                _tls.raw = None
            raise
        return
    raw = _open_raw()
    try:
        yield _Conn(raw)
        raw.commit()
    except Exception:
        raw.rollback()
        raise
    finally:
        raw.close()


def _rows(cur):
    return [dict(r) for r in cur.fetchall()]


def _schema(pg):
    # users.voice_token is no longer used (the voice webhooks were dropped) but stays to avoid a migration
    _ID = "SERIAL PRIMARY KEY" if pg else "INTEGER PRIMARY KEY AUTOINCREMENT"
    _NUM = "DOUBLE PRECISION"
    return f"""
CREATE TABLE IF NOT EXISTS users (
    id {_ID},
    email TEXT UNIQUE,
    password_hash TEXT,
    is_guest INTEGER NOT NULL DEFAULT 0,
    voice_token TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    monthly_income {_NUM}
);
CREATE TABLE IF NOT EXISTS user_photos (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    mime TEXT NOT NULL,
    data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS password_resets (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    token_hash TEXT NOT NULL UNIQUE,
    expires_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS expenses (
    id {_ID},
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    date TEXT NOT NULL,
    amount {_NUM} NOT NULL CHECK (amount > 0),
    category TEXT NOT NULL,
    description TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'manual',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_expenses_user_date ON expenses(user_id, date);
CREATE TABLE IF NOT EXISTS categories (
    id {_ID},
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    icon TEXT NOT NULL,
    color TEXT NOT NULL,
    UNIQUE (user_id, name)
);
CREATE TABLE IF NOT EXISTS budgets (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    category TEXT NOT NULL,
    monthly_limit {_NUM} NOT NULL CHECK (monthly_limit >= 0),
    PRIMARY KEY (user_id, category)
);
CREATE TABLE IF NOT EXISTS recurring (
    id {_ID},
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    description TEXT NOT NULL,
    amount {_NUM} NOT NULL CHECK (amount > 0),
    category TEXT NOT NULL,
    day INTEGER NOT NULL CHECK (day BETWEEN 1 AND 31),
    active INTEGER NOT NULL DEFAULT 1,
    last_applied TEXT
);
CREATE TABLE IF NOT EXISTS goals (
    id {_ID},
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    target {_NUM} NOT NULL CHECK (target > 0),
    saved {_NUM} NOT NULL DEFAULT 0 CHECK (saved >= 0),
    deadline TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS split_groups (
    id {_ID},
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS split_members (
    id {_ID},
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    group_id INTEGER NOT NULL REFERENCES split_groups(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    is_me INTEGER NOT NULL DEFAULT 0,
    account_id INTEGER,
    invite_code TEXT,
    invite_expires TEXT
);
CREATE TABLE IF NOT EXISTS split_expenses (
    id {_ID},
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    group_id INTEGER NOT NULL REFERENCES split_groups(id) ON DELETE CASCADE,
    description TEXT NOT NULL,
    amount {_NUM} NOT NULL CHECK (amount > 0),
    category TEXT NOT NULL,
    date TEXT NOT NULL,
    paid_by INTEGER NOT NULL,
    personal_expense_id INTEGER,
    added_by INTEGER,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS split_shares (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    split_expense_id INTEGER NOT NULL REFERENCES split_expenses(id) ON DELETE CASCADE,
    member_id INTEGER NOT NULL,
    share {_NUM} NOT NULL,
    personal_expense_id INTEGER,
    PRIMARY KEY (split_expense_id, member_id)
);
CREATE TABLE IF NOT EXISTS split_settlements (
    id {_ID},
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    group_id INTEGER NOT NULL REFERENCES split_groups(id) ON DELETE CASCADE,
    from_member INTEGER NOT NULL,
    to_member INTEGER NOT NULL,
    amount {_NUM} NOT NULL CHECK (amount > 0),
    date TEXT NOT NULL,
    created_at TEXT NOT NULL
)
"""


_SCHEMA = _schema(IS_PG)


_ACCOUNT_COLUMNS = (("users", "google_sub", "TEXT"), ("users", "photo_at", "TEXT"))   # Google sign-in, profile photo
_HOUSEHOLD_COLUMNS = (("split_members", "account_id", "INTEGER"), ("split_members", "invite_code", "TEXT"),
                      ("split_members", "invite_expires", "TEXT"), ("split_expenses", "added_by", "INTEGER"),
                      ("split_shares", "personal_expense_id", "INTEGER"))


def init_db():
    with conn() as c:
        if not IS_PG:
            cols = [r["name"] for r in c.execute("PRAGMA table_info(expenses)").fetchall()]
            if cols and "user_id" not in cols:  # pre-accounts prototype database (dummy data only): rebuild
                for t in ("expenses", "budgets", "recurring", "goals"):
                    c.execute(f"DROP TABLE IF EXISTS {t}")
        c.script(_SCHEMA)
        # Columns added after the first release: add them to existing databases
        if IS_PG:
            c.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS monthly_income DOUBLE PRECISION")
            c.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS name TEXT")
            c.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS settings TEXT")
        else:
            have = [r["name"] for r in c.execute("PRAGMA table_info(users)").fetchall()]
            if "monthly_income" not in have:
                c.execute("ALTER TABLE users ADD COLUMN monthly_income DOUBLE PRECISION")
            if "name" not in have:
                c.execute("ALTER TABLE users ADD COLUMN name TEXT")
            if "settings" not in have:
                c.execute("ALTER TABLE users ADD COLUMN settings TEXT")
        # households: split members linked to real accounts (added 3 Dec 2026)
        for table, col, typ in _HOUSEHOLD_COLUMNS + _ACCOUNT_COLUMNS:
            if IS_PG:
                c.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {col} {typ}")
            elif col not in [r["name"] for r in c.execute(f"PRAGMA table_info({table})").fetchall()]:
                c.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
        c.execute("UPDATE split_members SET account_id=user_id WHERE is_me=1 AND account_id IS NULL")


# ---------------- users ----------------
def _new_token():
    return secrets.token_hex(16)


def create_user(email=None, password_hash=None, is_guest=False, name=None):
    """Create a user with default budgets; guests also get ~2 months of dummy expenses."""
    with conn() as c:
        user_id = c.insert("INSERT INTO users(email, password_hash, is_guest, voice_token, created_at, monthly_income, name) VALUES (?,?,?,?,?,?,?)",
                           (email, password_hash, 1 if is_guest else 0, _new_token(), _now(), DEMO_INCOME if is_guest else None, name))
        c.many("INSERT INTO budgets(user_id, category, monthly_limit) VALUES (?,?,?)",
               [(user_id, k, v) for k, v in DEFAULT_BUDGETS.items()])
        if is_guest:
            seed_demo(c, user_id)
    return user_id


def _user_row(cur):
    r = cur.fetchone()
    return dict(r) if r else None


def get_user(user_id):
    with conn() as c:
        return _user_row(c.execute("SELECT * FROM users WHERE id=?", (user_id,)))


def get_user_by_email(email):
    with conn() as c:
        return _user_row(c.execute("SELECT * FROM users WHERE email=?", (email,)))


def upgrade_guest(user_id, email, password_hash, name=None):
    with conn() as c:
        c.execute("UPDATE users SET email=?, password_hash=?, is_guest=0, name=? WHERE id=? AND is_guest=1",
                  (email, password_hash, name, user_id))


def get_user_by_google(sub):
    with conn() as c:
        return _user_row(c.execute("SELECT * FROM users WHERE google_sub=?", (sub,)))


def link_google(user_id, sub):
    with conn() as c:
        c.execute("UPDATE users SET google_sub=? WHERE id=?", (sub, user_id))


# ---------------- profile photo ----------------
# Stored apart from users so the photo isn't loaded on every request; photo_at versions its URL.
def set_photo(user_id, mime, data_b64):
    with conn() as c:
        c.execute("DELETE FROM user_photos WHERE user_id=?", (user_id,))
        if data_b64:
            c.execute("INSERT INTO user_photos(user_id, mime, data) VALUES (?,?,?)", (user_id, mime, data_b64))
        c.execute("UPDATE users SET photo_at=? WHERE id=?", (_now().replace(" ", "T") if data_b64 else None, user_id))


def get_photo(user_id):
    with conn() as c:
        return _user_row(c.execute("SELECT mime, data FROM user_photos WHERE user_id=?", (user_id,)))


def set_name(user_id, name):
    with conn() as c:
        c.execute("UPDATE users SET name=? WHERE id=?", (name, user_id))


# ---------------- password reset ----------------
def save_reset(user_id, token_hash, expires_at):
    """One active reset link per user: a new request replaces the old one."""
    with conn() as c:
        c.execute("DELETE FROM password_resets WHERE user_id=?", (user_id,))
        c.execute("INSERT INTO password_resets(user_id, token_hash, expires_at) VALUES (?,?,?)", (user_id, token_hash, expires_at))


def find_reset(token_hash):
    with conn() as c:
        return _user_row(c.execute("SELECT user_id, expires_at FROM password_resets WHERE token_hash=?", (token_hash,)))


def set_password(user_id, password_hash):
    with conn() as c:
        c.execute("UPDATE users SET password_hash=? WHERE id=?", (password_hash, user_id))
        c.execute("DELETE FROM password_resets WHERE user_id=?", (user_id,))


def delete_user(user_id):
    with conn() as c:
        c.execute("UPDATE split_members SET account_id=NULL WHERE account_id=? AND user_id<>?", (user_id, user_id))
        for t in _SPLIT_TABLES + ("expenses", "budgets", "recurring", "goals", "categories", "password_resets", "user_photos"):  # explicit: SQLite FK cascade needs a pragma
            c.execute(f"DELETE FROM {t} WHERE user_id=?", (user_id,))
        c.execute("DELETE FROM users WHERE id=?", (user_id,))


def purge_old_guests(days=7):
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
    with conn() as c:
        ids = [r["id"] for r in c.execute("SELECT id FROM users WHERE is_guest=1 AND created_at < ?", (cutoff,)).fetchall()]
    for i in ids:
        delete_user(i)
    return len(ids)


# ---------------- demo data ----------------
DEMO_INCOME = 30000  # monthly take-home pay used for demo accounts
# (description, category, min, max)
_DEMO = [
    ("Lunch at canteen", "Food & Dining", 120, 260),
    ("Swiggy dinner", "Food & Dining", 280, 520),
    ("Cafe coffee with friends", "Food & Dining", 180, 420),
    ("Zomato pizza", "Food & Dining", 350, 650),
    ("Vegetables and fruits", "Groceries", 250, 700),
    ("Monthly kirana order", "Groceries", 900, 1600),
    ("Metro card recharge", "Transport", 200, 500),
    ("Uber to office", "Transport", 140, 380),
    ("Auto rickshaw", "Transport", 60, 160),
    ("Myntra t-shirt", "Shopping", 600, 1500),
    ("Amazon headphones case", "Shopping", 400, 1200),
    ("Mobile recharge", "Bills & Utilities", 299, 299),
    ("WiFi bill", "Bills & Utilities", 699, 699),
    ("Electricity bill", "Bills & Utilities", 650, 1100),
    ("Netflix subscription", "Entertainment", 199, 199),
    ("Movie tickets", "Entertainment", 300, 700),
    ("Spotify", "Entertainment", 119, 119),
    ("Udemy course", "Education", 450, 900),
    ("Notebook and stationery", "Education", 120, 350),
    ("Pharmacy", "Health", 150, 450),
    ("Gym day pass", "Health", 200, 350),
    ("Gift for friend", "Other", 300, 800),
]


def seed_demo(c, user_id):
    """Fill one user's account with ~2 months of realistic dummy expenses (deterministic)."""
    rng = random.Random(42)
    t = today()
    start = (t.replace(day=1) - timedelta(days=1)).replace(day=1)  # first day of last month
    if t.day < 15:  # early in a month, add one more month so the history is never thin (flags and savings need it)
        start = (start - timedelta(days=1)).replace(day=1)
    rows, d, now = [], start, _now()
    while d <= t:
        for _ in range(rng.choice([1, 2, 2])):  # food-heavy, a few purchases on most days
            desc, cat, lo, hi = rng.choices(
                _DEMO, weights=[7, 6, 4, 4, 3, 0, 2, 2, 3, 2, 1, 0, 0, 0, 0, 3, 0, 1, 1, 1, 1, 1],
            )[0]
            rows.append((user_id, d.isoformat(), round(rng.uniform(lo, hi)), cat, desc, "demo", now))
        d += timedelta(days=1)
    month_starts, m = [], start
    while m <= t:
        month_starts.append(m); m = (m + timedelta(days=32)).replace(day=1)
    for m_start in month_starts:  # fixed monthly items for every month covered
        for desc, cat, amt, day in [
            ("Mobile recharge", "Bills & Utilities", 299, 3), ("WiFi bill", "Bills & Utilities", 699, 5),
            ("Electricity bill", "Bills & Utilities", 870, 9), ("Netflix subscription", "Entertainment", 199, 7),
            ("Spotify", "Entertainment", 119, 7), ("Monthly kirana order", "Groceries", 1350, 2),
        ]:
            dd = m_start.replace(day=day)
            if dd <= t:
                rows.append((user_id, dd.isoformat(), amt, cat, desc, "demo", now))
    # A few patterns worth flagging, so the "Unusual spending" panel has something to show in the demo
    planted = [(1, 4200, "Shopping", "Myntra sneakers"),            # outlier against the usual Shopping spend
               (2, 486, "Food & Dining", "Swiggy dinner"), (2, 486, "Food & Dining", "Swiggy dinner"),  # likely double charge
               (10, 299, "Health", "Cult.fit membership")]       # a subscription, last month and this month
    for back, amt, cat, desc in planted:
        dd = t - timedelta(days=back)
        if dd >= start:
            rows.append((user_id, dd.isoformat(), amt, cat, desc, "demo", now))
    if (t - timedelta(days=40)) >= start:
        rows.append((user_id, (t - timedelta(days=40)).isoformat(), 299, "Health", "Cult.fit membership", "demo", now))
    for back in range(0, 21, 3):                                  # small fees that add up
        dd = t - timedelta(days=back)
        if dd >= start:
            rows.append((user_id, dd.isoformat(), rng.choice([25, 29, 35]), "Food & Dining", "Delivery & platform fee", "demo", now))
    c.many("INSERT INTO expenses(user_id, date, amount, category, description, source, created_at) VALUES (?,?,?,?,?,?,?)", rows)
    c.execute("INSERT INTO goals(user_id, name, target, saved, deadline, created_at) VALUES (?,?,?,?,?,?)",
              (user_id, "Emergency fund", 20000, 6500, (t.replace(day=1) + timedelta(days=200)).isoformat(), now))
    _seed_split_demo(c, user_id, t)


def _seed_split_demo(c, user_id, t):
    """A shared flat of four, so the Split tab has something to show in the demo."""
    gid = c.insert("INSERT INTO split_groups(user_id, name, created_at) VALUES (?,?,?)", (user_id, "Flat 302", _now()))
    ids = [c.insert("INSERT INTO split_members(user_id, group_id, name, is_me, account_id) VALUES (?,?,?,?,?)",
                    (user_id, gid, n, int(n == "You"), user_id if n == "You" else None))
           for n in ("You", "Rahul", "Aisha", "Karan")]
    for back, desc, amt, cat, payer, who in [(9, "Maid salary", 2400, "Bills & Utilities", 1, (0, 1, 2, 3)),
                                              (6, "Big grocery run", 1880, "Groceries", 0, (0, 1, 2, 3)),
                                              (4, "Wi-Fi recharge", 999, "Bills & Utilities", 2, (0, 1, 2, 3)),
                                              (2, "Pizza night", 960, "Food & Dining", 3, (1, 2, 3))]:
        on = max(t - timedelta(days=back), t.replace(day=1)).isoformat()
        _insert_split(c, user_id, gid, desc, amt, cat, on, ids[payer], [ids[i] for i in who], user_id)


def equal_shares(amount, n):
    """Split an amount into n equal parts in paise; the first parts absorb the leftover paise."""
    paise = round(amount * 100)
    base, extra = divmod(paise, n)
    return [(base + (1 if i < extra else 0)) / 100 for i in range(n)]


def _insert_split(c, owner_id, gid, desc, amount, category, on_date, paid_by, members, added_by):
    """Insert a shared expense split equally over `members`. Every member who has joined with their own account
    gets their share logged as a personal expense in that account (a custom category they don't have becomes Other)."""
    shares = dict(zip(members, equal_shares(amount, len(members))))
    accounts = {r["id"]: r["account_id"] for r in c.execute(
        "SELECT id, account_id FROM split_members WHERE group_id=? AND user_id=?", (gid, owner_id)).fetchall()}
    sid = c.insert("INSERT INTO split_expenses(user_id, group_id, description, amount, category, date, paid_by, personal_expense_id, added_by, created_at) "
                   "VALUES (?,?,?,?,?,?,?,?,?,?)", (owner_id, gid, desc[:120], float(amount), category, on_date, paid_by, None, added_by, _now()))
    for m, v in shares.items():
        acc, pid = accounts.get(m), None
        if acc:
            cat = category
            if cat not in CATEGORIES and not c.execute("SELECT 1 FROM categories WHERE user_id=? AND name=?", (acc, cat)).fetchone():
                cat = "Other"
            pid = c.insert("INSERT INTO expenses(user_id, date, amount, category, description, source, created_at) VALUES (?,?,?,?,?,?,?)",
                           (acc, on_date, v, cat, f"{desc} (split {len(members)} ways)"[:120], "split", _now()))
        c.execute("INSERT INTO split_shares(user_id, split_expense_id, member_id, share, personal_expense_id) VALUES (?,?,?,?,?)",
                  (owner_id, sid, m, v, pid))
    return sid


def reset_demo():
    """Reload the sample data for the current (guest) user."""
    u = uid()
    with conn() as c:
        for t in _SPLIT_TABLES + ("expenses", "budgets", "recurring", "goals", "categories"):
            c.execute(f"DELETE FROM {t} WHERE user_id=?", (u,))
        c.many("INSERT INTO budgets(user_id, category, monthly_limit) VALUES (?,?,?)",
               [(u, k, v) for k, v in DEFAULT_BUDGETS.items()])
        seed_demo(c, u)


# ---------------- expenses (current user) ----------------
def add_expense(amount, description, category, on_date=None, source="manual"):
    on_date = on_date or today().isoformat()
    with conn() as c:
        return c.insert(
            "INSERT INTO expenses(user_id, date, amount, category, description, source, created_at) VALUES (?,?,?,?,?,?,?)",
            (uid(), on_date, float(amount), category, description.strip()[:120], source, _now()))


def add_expenses_bulk(items, source="statement"):
    """Insert many expenses in one round trip. items: dicts with amount, description, category, date."""
    now, u = _now(), uid()
    with conn() as c:
        c.many("INSERT INTO expenses(user_id, date, amount, category, description, source, created_at) VALUES (?,?,?,?,?,?,?)",
               [(u, i["date"], float(i["amount"]), i["category"], i["description"].strip()[:120], source, now) for i in items])
    return len(items)


def rows_between(lo, hi):
    """The current user's expenses with lo <= date <= hi (ISO strings), oldest first."""
    with conn() as c:
        return _rows(c.execute("SELECT * FROM expenses WHERE user_id=? AND date >= ? AND date <= ? ORDER BY date, id",
                               (uid(), lo, hi)))


# ---------------- income ----------------
def get_income():
    with conn() as c:
        r = c.execute("SELECT monthly_income FROM users WHERE id=?", (uid(),)).fetchone()
        return r["monthly_income"] if r and r["monthly_income"] else None


def set_income(amount):
    with conn() as c:
        c.execute("UPDATE users SET monthly_income=? WHERE id=?", (float(amount) if amount else None, uid()))


# ---------------- plan settings ----------------
# One JSON blob per user for the Plan page's choices:
#   cap    monthly spending cap (₹): what the category limits should add up to; income - cap is planned savings
#   kinds  {category: "need" | "want"}: overrides the built-in need/want split (and covers custom categories)
#   fixed  [category]: fixed monthly costs (rent, bills); counted once at their amount, never projected from pace
#   alloc  {goal_id: ₹ a month}: how the planned savings are shared between goals
#   alloc_done  "YYYY-MM" of the last month whose savings were moved into goals
SETTINGS_DEFAULT = {"cap": None, "kinds": {}, "fixed": [], "alloc": {}, "alloc_done": None}


def get_settings():
    if _user.get() is None:
        return json.loads(json.dumps(SETTINGS_DEFAULT))
    with conn() as c:
        r = c.execute("SELECT settings FROM users WHERE id=?", (uid(),)).fetchone()
    try:
        data = json.loads(r["settings"]) if r and r["settings"] else {}
    except (TypeError, ValueError):
        data = {}
    out = json.loads(json.dumps(SETTINGS_DEFAULT))
    out.update({k: v for k, v in data.items() if k in SETTINGS_DEFAULT})
    return out


def update_settings(**changes):
    cur = get_settings()
    cur.update({k: v for k, v in changes.items() if k in SETTINGS_DEFAULT})
    with conn() as c:
        c.execute("UPDATE users SET settings=? WHERE id=?", (json.dumps(cur), uid()))
    return cur


def delete_expense(expense_id):
    with conn() as c:
        return c.execute("DELETE FROM expenses WHERE id=? AND user_id=?", (expense_id, uid())).rowcount


def get_expense(expense_id):
    with conn() as c:
        return _user_row(c.execute("SELECT * FROM expenses WHERE id=? AND user_id=?", (expense_id, uid())))


def update_expense(expense_id, amount, description, category, on_date):
    with conn() as c:
        return c.execute("UPDATE expenses SET amount=?, description=?, category=?, date=? WHERE id=? AND user_id=?",
                         (float(amount), description.strip()[:120], category, on_date, expense_id, uid())).rowcount


def list_expenses(month=None, limit=50):
    q, args = "SELECT * FROM expenses WHERE user_id=?", [uid()]
    if month:
        q += " AND date LIKE ?"
        args.append(month + "-%")
    q += " ORDER BY date DESC, id DESC LIMIT ?"
    args.append(limit)
    with conn() as c:
        return _rows(c.execute(q, args))


def month_rows(month):
    with conn() as c:
        return _rows(c.execute("SELECT * FROM expenses WHERE user_id=? AND date LIKE ?", (uid(), month + "-%")))


# ---------------- budgets ----------------
def get_budgets():
    with conn() as c:
        return {r["category"]: r["monthly_limit"] for r in c.execute("SELECT category, monthly_limit FROM budgets WHERE user_id=?", (uid(),)).fetchall()}


def set_budgets(new):
    with conn() as c:
        for cat, limit in new.items():
            c.execute("INSERT INTO budgets(user_id, category, monthly_limit) VALUES (?,?,?) "
                      "ON CONFLICT(user_id, category) DO UPDATE SET monthly_limit=excluded.monthly_limit",
                      (uid(), cat, float(limit)))


# ---------------- recurring bills ----------------
def list_recurring():
    with conn() as c:
        return _rows(c.execute("SELECT * FROM recurring WHERE user_id=? ORDER BY day, id", (uid(),)))


def add_recurring(description, amount, category, day):
    """Add a recurring bill. If its day has already passed this month it starts next month."""
    import calendar
    t = today()
    due = min(int(day), calendar.monthrange(t.year, t.month)[1])
    last = t.strftime("%Y-%m") if due < t.day else None
    with conn() as c:
        return c.insert("INSERT INTO recurring(user_id, description, amount, category, day, last_applied) VALUES (?,?,?,?,?,?)",
                        (uid(), description.strip()[:120], float(amount), category, int(day), last))


def set_recurring_active(rid, active):
    with conn() as c:
        return c.execute("UPDATE recurring SET active=? WHERE id=? AND user_id=?", (1 if active else 0, rid, uid())).rowcount


def delete_recurring(rid):
    with conn() as c:
        return c.execute("DELETE FROM recurring WHERE id=? AND user_id=?", (rid, uid())).rowcount


def apply_recurring():
    """Post each active recurring bill once per month, on or after its day. Idempotent."""
    import calendar
    t = today()
    month = t.strftime("%Y-%m")
    added = 0
    with conn() as c:
        for r in c.execute("SELECT * FROM recurring WHERE active=1 AND user_id=?", (uid(),)).fetchall():
            if r["last_applied"] == month:
                continue
            day = min(r["day"], calendar.monthrange(t.year, t.month)[1])
            if t.day < day:
                continue
            c.execute("INSERT INTO expenses(user_id, date, amount, category, description, source, created_at) VALUES (?,?,?,?,?,?,?)",
                      (uid(), t.replace(day=day).isoformat(), r["amount"], r["category"], r["description"], "recurring", _now()))
            c.execute("UPDATE recurring SET last_applied=? WHERE id=?", (month, r["id"]))
            added += 1
    return added


# ---------------- savings goals ----------------
def list_goals():
    with conn() as c:
        return _rows(c.execute("SELECT * FROM goals WHERE user_id=? ORDER BY id", (uid(),)))


def add_goal(name, target, deadline=None, saved=0):
    with conn() as c:
        return c.insert("INSERT INTO goals(user_id, name, target, saved, deadline, created_at) VALUES (?,?,?,?,?,?)",
                        (uid(), name.strip()[:60], float(target), float(saved), deadline, _now()))


def contribute_goal(gid, amount):
    with conn() as c:
        return c.execute("UPDATE goals SET saved = CASE WHEN saved + ? < 0 THEN 0 ELSE saved + ? END WHERE id=? AND user_id=?",
                         (float(amount), float(amount), gid, uid())).rowcount


def delete_goal(gid):
    with conn() as c:
        return c.execute("DELETE FROM goals WHERE id=? AND user_id=?", (gid, uid())).rowcount


# ---------------- categories (9 built-in + the user's own) ----------------
def list_custom_categories():
    with conn() as c:
        rows = _rows(c.execute("SELECT name, icon, color FROM categories WHERE user_id=? ORDER BY id", (uid(),)))
    for r in rows:
        r["icon"] = _LEGACY_ICONS.get(r["icon"], r["icon"]) if r["icon"] in _LEGACY_ICONS or r["icon"] in ICONS else "dots"
        r["color"] = _LEGACY_COLORS.get(r["color"], r["color"])
    return rows


def user_categories():
    """Built-in categories plus the current user's custom ones. Falls back to the built-ins with no signed-in user."""
    if _user.get() is None:
        return list(CATEGORIES)
    return CATEGORIES + [r["name"] for r in list_custom_categories()]


def category_meta():
    """{name: [icon, color]} for the current user's custom categories (built-ins are styled in the browser)."""
    if _user.get() is None:
        return {}
    return {r["name"]: [r["icon"], r["color"]] for r in list_custom_categories()}


def add_category(name, icon, color, budget=0):
    with conn() as c:
        cid = c.insert("INSERT INTO categories(user_id, name, icon, color) VALUES (?,?,?,?)", (uid(), name, icon, color))
        c.execute("INSERT INTO budgets(user_id, category, monthly_limit) VALUES (?,?,?) "
                  "ON CONFLICT(user_id, category) DO UPDATE SET monthly_limit=excluded.monthly_limit", (uid(), name, float(budget)))
        return cid


def update_category(name, icon, color):
    with conn() as c:
        return c.execute("UPDATE categories SET icon=?, color=? WHERE user_id=? AND name=?", (icon, color, uid(), name)).rowcount


def delete_category(name):
    """Remove a custom category; its expenses and recurring bills move to Other so no history is lost."""
    with conn() as c:
        n = c.execute("DELETE FROM categories WHERE user_id=? AND name=?", (uid(), name)).rowcount
        if n:
            c.execute("UPDATE expenses SET category='Other' WHERE user_id=? AND category=?", (uid(), name))
            c.execute("UPDATE recurring SET category='Other' WHERE user_id=? AND category=?", (uid(), name))
            c.execute("DELETE FROM budgets WHERE user_id=? AND category=?", (uid(), name))
    if n:  # forget its need/want and fixed choices too
        st = get_settings()
        st["kinds"].pop(name, None)
        update_settings(kinds=st["kinds"], fixed=[x for x in st["fixed"] if x != name])
    return n


def count_expenses():
    with conn() as c:
        return c.execute("SELECT COUNT(*) AS n FROM expenses WHERE user_id=?", (uid(),)).fetchone()["n"]


# ---------------- split bills (shared households) ----------------
# A group belongs to the account that created it (split_*.user_id). Other people in it are names, and any of
# them can be linked to their own account with an invite code: they then see the group, add expenses and record
# payments, and their share lands in their own expenses. Nobody in a group sees another member's income,
# personal expenses, budgets or goals: only the group's shared records.
MAX_SPLIT_MEMBERS = 20
INVITE_DAYS = 7
_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"   # no 0/O or 1/I: easy to read out


def _group_owner(c, gid):
    """The owner's id if the signed-in user may use this group (owner, or a member linked to their account)."""
    r = c.execute("SELECT g.user_id FROM split_groups g WHERE g.id=? AND (g.user_id=? OR EXISTS "
                  "(SELECT 1 FROM split_members m WHERE m.group_id=g.id AND m.account_id=?))", (gid, uid(), uid())).fetchone()
    return r["user_id"] if r else None


def list_split_groups():
    with conn() as c:
        groups = _rows(c.execute("SELECT g.id, g.name, g.created_at, g.user_id AS owner_id FROM split_groups g WHERE g.user_id=? OR EXISTS "
                                 "(SELECT 1 FROM split_members m WHERE m.group_id=g.id AND m.account_id=?) ORDER BY g.id", (uid(), uid())))
        ids = [g["id"] for g in groups] or [0]
        members = _rows(c.execute(f"SELECT m.id, m.group_id, m.name, m.account_id, m.invite_code, m.invite_expires, u.photo_at "
                                  f"FROM split_members m LEFT JOIN users u ON u.id = m.account_id "
                                  f"WHERE m.group_id IN ({','.join('?' * len(ids))}) ORDER BY m.id", ids))
    me = uid()
    for g in groups:
        owner = g.pop("owner_id")
        g["i_own"] = owner == me
        g["members"] = [{"id": m["id"], "name": m["name"], "is_me": m["account_id"] == me,
                         "joined": m["account_id"] is not None, "is_owner": m["account_id"] == owner,
                         "photo": f"/api/split/groups/{g['id']}/members/{m['id']}/photo?v={m['photo_at']}" if m["photo_at"] else None,
                         # only the owner sees pending invite codes
                         **({"invite_code": m["invite_code"], "invite_expires": m["invite_expires"]}
                            if owner == me and m["invite_code"] and m["account_id"] is None else {})}
                        for m in members if m["group_id"] == g["id"]]
    return groups


def split_member_account(gid, mid):
    """The account linked to a member of a group the signed-in user can see (for their photo), else None."""
    with conn() as c:
        owner = _group_owner(c, gid)
        r = owner and c.execute("SELECT account_id FROM split_members WHERE id=? AND group_id=? AND user_id=?", (mid, gid, owner)).fetchone()
        return r["account_id"] if r else None


def get_split_group(gid):
    return next((g for g in list_split_groups() if g["id"] == gid), None)


def add_split_group(name, member_names):
    """member_names[0] is the account owner ("You")."""
    with conn() as c:
        gid = c.insert("INSERT INTO split_groups(user_id, name, created_at) VALUES (?,?,?)", (uid(), name, _now()))
        for i, n in enumerate(member_names):
            c.insert("INSERT INTO split_members(user_id, group_id, name, is_me, account_id) VALUES (?,?,?,?,?)",
                     (uid(), gid, n, int(i == 0), uid() if i == 0 else None))
    return gid


def add_split_member(gid, name):
    with conn() as c:
        owner = _group_owner(c, gid)
        return owner and c.insert("INSERT INTO split_members(user_id, group_id, name, is_me) VALUES (?,?,?,0)", (owner, gid, name))


def rename_split_member(gid, mid, name):
    with conn() as c:
        owner = _group_owner(c, gid)
        if not owner:
            return 0
        return c.execute("UPDATE split_members SET name=? WHERE id=? AND group_id=? AND user_id=?", (name, mid, gid, owner)).rowcount


def delete_split_group(gid):
    """Only the owner can delete. Removes the group and its records; personal expenses already logged stay."""
    with conn() as c:
        sids = [r["id"] for r in c.execute("SELECT id FROM split_expenses WHERE group_id=? AND user_id=?", (gid, uid())).fetchall()]
        for sid in sids:
            c.execute("DELETE FROM split_shares WHERE split_expense_id=? AND user_id=?", (sid, uid()))
        for t in ("split_expenses", "split_settlements", "split_members"):
            c.execute(f"DELETE FROM {t} WHERE group_id=? AND user_id=?", (gid, uid()))
        return c.execute("DELETE FROM split_groups WHERE id=? AND user_id=?", (gid, uid())).rowcount


def add_split_expense(gid, description, amount, category, on_date, paid_by, members):
    with conn() as c:
        owner = _group_owner(c, gid)
        return owner and _insert_split(c, owner, gid, description, amount, category, on_date, paid_by, members, uid())


def list_split_expenses(gid):
    with conn() as c:
        owner = _group_owner(c, gid)
        rows = _rows(c.execute("SELECT * FROM split_expenses WHERE group_id=? AND user_id=? ORDER BY date DESC, id DESC", (gid, owner)))
        shares = _rows(c.execute("SELECT s.split_expense_id, s.member_id, s.share FROM split_shares s JOIN split_expenses e "
                                 "ON e.id = s.split_expense_id WHERE e.group_id=? AND s.user_id=?", (gid, owner)))
    by = {}
    for s in shares:
        by.setdefault(s["split_expense_id"], {})[s["member_id"]] = s["share"]
    me = uid()
    for r in rows:
        r["shares"] = by.get(r["id"], {})
        r["can_delete"] = owner == me or r.get("added_by") == me
        for k in ("personal_expense_id", "user_id", "added_by"):   # account ids stay on the server
            r.pop(k, None)
    return rows


def delete_split_expense(gid, sid):
    """Delete a shared expense and the personal expenses it logged (in every linked account), if still there.
    The owner can delete any; other members only what they added."""
    with conn() as c:
        owner = _group_owner(c, gid)
        if not owner:
            return 0
        r = c.execute("SELECT personal_expense_id, added_by FROM split_expenses WHERE id=? AND group_id=? AND user_id=?",
                      (sid, gid, owner)).fetchone()
        if not r or not (owner == uid() or r["added_by"] == uid()):
            return 0
        if r["personal_expense_id"]:   # older records: the owner's share was stored on the expense itself
            c.execute("DELETE FROM expenses WHERE id=? AND user_id=? AND source='split'", (r["personal_expense_id"], owner))
        for s in c.execute("SELECT s.personal_expense_id, m.account_id FROM split_shares s LEFT JOIN split_members m ON m.id = s.member_id "
                           "WHERE s.split_expense_id=? AND s.personal_expense_id IS NOT NULL", (sid,)).fetchall():
            if s["account_id"]:
                c.execute("DELETE FROM expenses WHERE id=? AND user_id=? AND source='split'", (s["personal_expense_id"], s["account_id"]))
        c.execute("DELETE FROM split_shares WHERE split_expense_id=? AND user_id=?", (sid, owner))
        return c.execute("DELETE FROM split_expenses WHERE id=? AND user_id=?", (sid, owner)).rowcount


def list_split_settlements(gid):
    with conn() as c:
        owner = _group_owner(c, gid)
        rows = _rows(c.execute("SELECT * FROM split_settlements WHERE group_id=? AND user_id=? ORDER BY date DESC, id DESC", (gid, owner)))
    for r in rows:
        r.pop("user_id", None)
    return rows


def add_split_settlement(gid, from_member, to_member, amount, on_date):
    with conn() as c:
        owner = _group_owner(c, gid)
        return owner and c.insert("INSERT INTO split_settlements(user_id, group_id, from_member, to_member, amount, date, created_at) VALUES (?,?,?,?,?,?,?)",
                                  (owner, gid, from_member, to_member, float(amount), on_date, _now()))


def delete_split_settlement(gid, sid):
    """The owner, or the person who received the money, can take a repayment back."""
    with conn() as c:
        owner = _group_owner(c, gid)
        if not owner:
            return 0
        r = c.execute("SELECT m.account_id FROM split_settlements s LEFT JOIN split_members m ON m.id = s.to_member "
                      "WHERE s.id=? AND s.group_id=? AND s.user_id=?", (sid, gid, owner)).fetchone()
        if not r or not (owner == uid() or r["account_id"] == uid()):
            return 0
        return c.execute("DELETE FROM split_settlements WHERE id=? AND group_id=? AND user_id=?", (sid, gid, owner)).rowcount


def member_in_use(gid, mid):
    with conn() as c:
        o = _group_owner(c, gid)
        return bool(c.execute("SELECT 1 FROM split_expenses WHERE group_id=? AND user_id=? AND paid_by=? UNION "
                              "SELECT 1 FROM split_shares WHERE user_id=? AND member_id=? UNION "
                              "SELECT 1 FROM split_settlements WHERE group_id=? AND user_id=? AND (from_member=? OR to_member=?)",
                              (gid, o, mid, o, mid, gid, o, mid, mid)).fetchone())


def delete_split_member(gid, mid):
    """Owner only; never the owner's own row, and never someone who has joined (they leave themselves)."""
    with conn() as c:
        return c.execute("DELETE FROM split_members WHERE id=? AND group_id=? AND user_id=? AND is_me=0 AND account_id IS NULL",
                         (mid, gid, uid())).rowcount


def create_split_invite(gid, mid):
    """Owner only: a short code that links this person's place in the group to whoever enters it (valid 7 days)."""
    code = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(8))
    expires = (datetime.now(timezone.utc) + timedelta(days=INVITE_DAYS)).strftime("%Y-%m-%d %H:%M:%S")
    with conn() as c:
        n = c.execute("UPDATE split_members SET invite_code=?, invite_expires=? WHERE id=? AND group_id=? AND user_id=? AND account_id IS NULL",
                      (code, expires, mid, gid, uid())).rowcount
    return code if n else None


def cancel_split_invite(gid, mid):
    with conn() as c:
        return c.execute("UPDATE split_members SET invite_code=NULL, invite_expires=NULL WHERE id=? AND group_id=? AND user_id=?",
                         (mid, gid, uid())).rowcount


def join_split_group(code):
    """Link the signed-in account to the member the code was made for. Returns (group id, None) or (None, reason)."""
    code = re.sub(r"[^A-Z0-9]", "", str(code or "").upper())
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    with conn() as c:
        m = c.execute("SELECT id, group_id, user_id, invite_expires, account_id FROM split_members WHERE invite_code=?",
                      (code,)).fetchone() if len(code) == 8 else None
        if not m or m["account_id"] is not None:
            return None, "That code isn't valid. Ask for a new one."
        if m["invite_expires"] and m["invite_expires"] < now:
            return None, "That code has expired. Ask for a new one."
        if m["user_id"] == uid() or c.execute("SELECT 1 FROM split_members WHERE group_id=? AND account_id=?",
                                              (m["group_id"], uid())).fetchone():
            return None, "You're already in this group."
        c.execute("UPDATE split_members SET account_id=?, invite_code=NULL, invite_expires=NULL WHERE id=?", (uid(), m["id"]))
        return m["group_id"], None


def leave_split_group(gid):
    """A member who joined leaves: their name stays on past records; expenses already in their account stay."""
    with conn() as c:
        return c.execute("UPDATE split_members SET account_id=NULL WHERE group_id=? AND account_id=? AND user_id<>?",
                         (gid, uid(), uid())).rowcount
