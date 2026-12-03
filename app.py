"""AI-Powered Personal Finance & Budgeting Assistant — Flask app."""
import base64
import calendar
import csv
import functools
import hashlib
import hmac
import io
import json
import logging
import math
import os
import re
import secrets
import time
from datetime import date, datetime, timedelta, timezone

from flask import Flask, Response, g, jsonify, redirect, render_template, request, session
from werkzeug.security import check_password_hash, generate_password_hash

import ai
import analytics
import db
import mailer
import requests
import statement

try:  # optional: load .env locally
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

logging.basicConfig(level=logging.INFO)
app = Flask(__name__)
DESKTOP = os.getenv("FINNEX_DESKTOP") == "1"  # set by the Linux desktop app, which runs this server locally
DESKTOP_CONFIG = os.getenv("FINNEX_CONFIG", "")  # desktop only: JSON file holding the user's own Gemini key
_DESKTOP_TOKEN = os.environ.pop("FINNEX_TOKEN", "")  # per-launch secret; the desktop window sends it as a cookie
GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID", "").strip()  # optional: "Continue with Google" on the website
ASSET_V = str(int(time.time()))  # changes on every deploy/restart so browsers fetch fresh CSS and JS


@app.context_processor
def _asset_version():
    return {"asset_v": ASSET_V, "desktop": DESKTOP, "can_reset": not DESKTOP or mailer.configured(),
            "google_client_id": "" if DESKTOP else GOOGLE_CLIENT_ID}


def _secret_key():
    """SECRET_KEY from the environment; for local runs a random key is generated once and kept in data/."""
    key = os.getenv("SECRET_KEY")
    if key:
        return key
    path = os.path.join(os.path.dirname(db.DB_PATH) if not db.IS_PG else os.path.join(os.path.dirname(__file__), "data"), "secret.key")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if not os.path.exists(path):
        with open(path, "w") as f:
            f.write(secrets.token_hex(32))
    return open(path).read().strip()


app.config.update(SECRET_KEY=_secret_key(), SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                  SESSION_COOKIE_SECURE=os.getenv("COOKIE_SECURE") == "1", PERMANENT_SESSION_LIFETIME=timedelta(days=30),
                  MAX_CONTENT_LENGTH=statement.MAX_BYTES + 512 * 1024)
db.init_db()


def err(msg, code=400):
    return jsonify({"error": msg}), code


_hits = {}


def _limiter(env_name, default):
    """Small in-memory rate limiter, keyed by signed-in user (or client IP) and endpoint."""
    def deco(fn):
        @functools.wraps(fn)
        def wrapper(*a, **k):
            limit = int(os.getenv(env_name, default))
            who = f"u{g.user['id']}" if getattr(g, "user", None) else (
                request.headers.get("X-Forwarded-For", "").split(",")[0].strip() or request.remote_addr or "?")
            now, key = time.monotonic(), (who, request.endpoint)
            if len(_hits) > 5000:
                _hits.clear()
            recent = [t for t in _hits.get(key, []) if now - t < 60]
            if len(recent) >= limit:
                return err("Too many requests. Please slow down and try again in a minute.", 429)
            _hits[key] = recent + [now]
            return fn(*a, **k)
        return wrapper
    return deco


rate_limited = _limiter("RATE_LIMIT_PER_MIN", 40)   # AI endpoints
auth_limited = _limiter("AUTH_RATE_LIMIT_PER_MIN", 10)  # sign-in / sign-up / guest creation

_PUBLIC_PREFIXES = ("/static/", "/api/auth/")
_PUBLIC_PATHS = {"/login", "/reset", "/api/health", "/sw.js", "/manifest.webmanifest"}


@app.before_request
def _gate():
    """CSRF header for API writes, sign-in requirement, and per-request current user."""
    path = request.path
    if DESKTOP and _DESKTOP_TOKEN and not hmac.compare_digest(request.cookies.get("finnex_desktop", ""), _DESKTOP_TOKEN):
        return err("FinNex desktop: open this from the FinNex app.", 403)  # other local programs and websites can't use it
    db.begin_request()
    if request.method not in ("GET", "HEAD", "OPTIONS") and path.startswith("/api/"):
        if request.headers.get("X-BB") != "1":  # cross-site forms cannot set custom headers
            return err("Missing request header.", 403)
    g.user = None
    user_id = session.get("uid")
    if user_id:
        g.user = db.get_user(user_id)
        if not g.user or session.get("pv") != _pw_version(g.user):
            g.user = None
            session.clear()
    if g.user:
        db.set_user(g.user["id"])
        if request.method == "GET" and path in ("/", "/expenses", "/api/summary"):  # one query: only where bills matter
            db.apply_recurring()
        return None
    if path in _PUBLIC_PATHS or path.startswith(_PUBLIC_PREFIXES):
        return None
    if path.startswith("/api/"):
        return jsonify({"error": "Please sign in.", "auth_required": True}), 401
    return redirect("/login" + (f"?next={path}" if path != "/" else ""))


@app.teardown_request
def _forget_user(_exc):
    db.clear_user()
    db.end_request()


def _clean_expense(d, base=None):
    """Validate an expense payload. Returns (values, error_response). `base` supplies defaults when editing."""
    base = base or {}
    try:
        amount = float(d.get("amount", base.get("amount")))
    except (TypeError, ValueError):
        return None, err("Amount must be a number.")
    if not math.isfinite(amount) or amount <= 0 or amount > 10_000_000:
        return None, err("Amount must be between 0 and 1,00,00,000.")
    cat = d.get("category", base.get("category"))
    desc = str(d.get("description", base.get("description")) or "").strip()
    if not desc and cat in db.user_categories():
        desc = cat  # tap-to-add: amount + category is enough
    if not desc:
        return None, err("Description is required.")
    when = d.get("date") or base.get("date") or db.today().isoformat()
    if not _valid_date(when):
        return None, err("Date must be YYYY-MM-DD and not in the future.")
    return {"amount": amount, "description": desc, "category": cat, "date": when}, None


def _valid_date(s):
    try:
        return date.fromisoformat(s) <= db.today()
    except (TypeError, ValueError):
        return False


def _month_arg():
    m = request.args.get("month")
    return m if m is None or re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", m) else False


def _log_result(amount, description, category, when, source):
    """Insert an expense and return a payload including the budget status for its category."""
    eid = db.add_expense(amount, description, category, when, source)
    status = analytics.category_status(category)
    alert = None
    if status and status["status"] in ("warn", "over"):
        alert = (f"{category} is over budget ({status['pct']}% used)." if status["status"] == "over"
                 else f"Heads up: {category} is at {status['pct']}% of its budget.")
    return {"id": eid, "amount": amount, "description": description, "category": category,
            "date": when, "category_status": status, "alert": alert}


# ---------------- pages ----------------
TABS = [("home", "/", "Dashboard", "i-grid"), ("insights", "/insights", "Insights", "i-chart"),
        ("add", "/add", "Add", "i-plus"), ("expenses", "/expenses", "Expenses", "i-list"),
        ("split", "/split", "Split", "i-users"), ("assistant", "/assistant", "Assistant", "i-chat")]


def _avatar_letter():
    """Initials for the avatar: from the name ("Swetank Pandey" -> "SP"), else the email's first letter; empty = person icon."""
    u = g.user
    if u is None or u["is_guest"]:
        return ""
    parts = (u.get("name") or "").split()
    if parts:
        return (parts[0][0] + (parts[-1][0] if len(parts) > 1 else "")).upper()
    return u["email"][0].upper() if u["email"] else ""


def _avatar_photo():
    u = g.user
    return f"/api/me/photo?v={u['photo_at']}" if u and not u["is_guest"] and u.get("photo_at") else ""


def _who():
    """(full name, first name, short line) for the sidebar badge and greetings."""
    u = g.user
    if u is None or u["is_guest"]:
        return "Demo account", "", "Sample data"
    name = u.get("name") or ""
    return (name or u["email"] or "Your account"), (name.split()[0] if name else ""), (u["email"] if name else "Personal account")


def _page(name, template, title):
    full, first, sub = _who()
    return render_template(template, page=name, title=title, tabs=TABS, categories=db.user_categories(), category_meta=db.category_meta(),
                           avatar=_avatar_letter(), avatar_photo=_avatar_photo(), ai_live=ai.gemini_enabled(), user_name=full, first_name=first, user_sub=sub)


@app.get("/login")
def page_login():
    if g.user and not g.user["is_guest"]:
        return redirect("/")
    return render_template("auth.html", page="auth", title="Sign in", tabs=None, categories=db.user_categories(), category_meta=db.category_meta(),
                           ai_live=ai.gemini_enabled())


@app.get("/reset")
def page_reset():
    return render_template("reset.html", page="auth", title="Reset password", tabs=None, categories=db.user_categories(), category_meta=db.category_meta(),
                           ai_live=ai.gemini_enabled())


@app.get("/")
def index():
    return _page("home", "home.html", "Dashboard")


@app.get("/add")
def page_add():
    return _page("add", "add.html", "Add expense")


@app.get("/insights")
def page_insights():
    return _page("insights", "insights.html", "Insights")


@app.get("/expenses")
def page_expenses():
    return _page("expenses", "expenses.html", "Expenses")


@app.get("/assistant")
def page_assistant():
    return _page("assistant", "assistant.html", "Assistant")


@app.get("/split")
def page_split():
    return _page("split", "split.html", "Split bills")


@app.get("/account")
def page_account():
    return _page("account", "account.html", "Account")


@app.get("/budgets")
def page_budgets():
    return _page("budgets", "budgets.html", "Plan")


@app.get("/import")
def page_import():
    return _page("import", "import.html", "Import statement")


@app.get("/report")
def page_report():
    """Printable monthly report (the browser's Save as PDF turns it into a PDF)."""
    month = _month_arg() or analytics.month_key(db.today())
    y, m = map(int, month.split("-"))
    lo = date(y, m, 1)
    hi = min(date(y, m, calendar.monthrange(y, m)[1]), db.today())
    income = db.get_income()
    s = analytics.summary(month)
    ins = ai.insights_rules(s) if s["txn_count"] else {"insights": [], "tips": []}
    return render_template("report.html", page="report", title=f"Report {month}", tabs=None, categories=db.user_categories(),
                           category_meta=db.category_meta(), ai_live=ai.gemini_enabled(), s=s, month=month,
                           month_label=lo.strftime("%B %Y"), flags=analytics.spending_flags(lo, hi) if s["txn_count"] else [],
                           nw=analytics.needs_wants(lo, hi, income), health=analytics.health_score(income) if s["is_current"] else None,
                           insights=ins, generated=db.today().strftime("%-d %B %Y"), income=income,
                           top=s["categories"], goals=[_goal_view(x) for x in db.list_goals()],
                           prev_month=analytics.prev_month_key(lo),
                           next_month=None if s["is_current"] else analytics.month_key(lo + timedelta(days=32)))


# ---------------- accounts ----------------
_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,255}\.[^@\s]{2,}$")
_DUMMY_HASH = generate_password_hash("not-a-real-password")


def _public_user(u):
    return {"email": u["email"], "name": u.get("name") or "", "is_guest": bool(u["is_guest"]), "created_at": u["created_at"],
            "has_password": bool(u.get("password_hash")), "google": bool(u.get("google_sub")),
            "photo": f"/api/me/photo?v={u['photo_at']}" if u.get("photo_at") else None}


def _clean_name(raw):
    """A display name: 1-60 characters, single spaces, no control characters. Returns (name, error)."""
    name = re.sub(r"\s+", " ", str(raw or "")).strip()
    name = "".join(ch for ch in name if ch.isprintable())
    if not name:
        return None, "Enter your name."
    if len(name) > 60:
        return None, "Keep your name to 60 characters."
    return name, None


def _pw_version(user):
    """Changes whenever the password does, so a reset signs out every other device."""
    return "guest" if user["is_guest"] else hashlib.sha256((user["password_hash"] or "").encode()).hexdigest()[:16]


def _start_session(user_id):
    session.clear()
    session["uid"] = user_id
    session["pv"] = _pw_version(db.get_user(user_id))
    session.permanent = True


def _credentials():
    d = request.get_json(silent=True) or {}
    email = str(d.get("email") or "").strip().lower()
    password = str(d.get("password") or "")
    return email, password


@app.post("/api/auth/signup")
@auth_limited
def api_signup():
    email, password = _credentials()
    name, name_err = _clean_name((request.get_json(silent=True) or {}).get("name"))
    if name_err:
        return err(name_err)
    if not _EMAIL.match(email):
        return err("Enter a valid email address.")
    if not 8 <= len(password) <= 128:
        return err("Password must be 8 to 128 characters.")
    if db.get_user_by_email(email):
        return err("An account with this email already exists. Try signing in.", 409)
    pw = generate_password_hash(password)
    if g.user and g.user["is_guest"]:  # keep the guest's data: upgrade in place
        db.upgrade_guest(g.user["id"], email, pw, name)
        user_id = g.user["id"]
    else:
        user_id = db.create_user(email, pw, name=name)
    _start_session(user_id)
    return jsonify(_public_user(db.get_user(user_id))), 201


@app.post("/api/auth/login")
@auth_limited
def api_login():
    email, password = _credentials()
    u = db.get_user_by_email(email) if email else None
    ok = check_password_hash((u and u["password_hash"]) or _DUMMY_HASH, password)  # same work either way
    if not (u and u["password_hash"] and ok):
        if u and not u["password_hash"] and u.get("google_sub"):
            return err("This account signs in with Google. Use “Continue with Google”, or set a password from Account.", 401)
        return err("Incorrect email or password.", 401)
    old_guest = g.user if g.user and g.user["is_guest"] and g.user["id"] != u["id"] else None
    _start_session(u["id"])
    if old_guest:
        db.delete_user(old_guest["id"])
    return jsonify(_public_user(u))


RESET_MINUTES = 30
_hash_token = lambda t: hashlib.sha256(t.encode()).hexdigest()  # only the hash is stored


@app.post("/api/auth/forgot")
@auth_limited
def api_forgot():
    """Always answers the same way, so it cannot be used to find out which emails have accounts."""
    email, _ = _credentials()
    u = db.get_user_by_email(email) if _EMAIL.match(email) else None
    if u and not u["is_guest"]:
        token = secrets.token_urlsafe(32)
        expires = (datetime.now(timezone.utc) + timedelta(minutes=RESET_MINUTES)).strftime("%Y-%m-%d %H:%M:%S")
        db.save_reset(u["id"], _hash_token(token), expires)
        base = (os.getenv("PUBLIC_URL") or request.url_root).rstrip("/")
        mailer.send(email, "Reset your FinNex password",
                    f"Someone asked to reset the password for this FinNex account.\n\n"
                    f"Open this link within {RESET_MINUTES} minutes to choose a new one:\n{base}/reset?token={token}\n\n"
                    "If this was not you, ignore this email: your password stays the same.")
    return jsonify({"ok": True, "message": "If that email has an account, we've sent a reset link."})


@app.post("/api/auth/reset")
@auth_limited
def api_reset_password():
    d = request.get_json(silent=True) or {}
    password = str(d.get("password") or "")
    if not 8 <= len(password) <= 128:
        return err("Password must be 8 to 128 characters.")
    row = db.find_reset(_hash_token(str(d.get("token") or "")))
    if not row or row["expires_at"] < datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"):
        return err("This reset link is invalid or has expired. Request a new one.", 400)
    db.set_password(row["user_id"], generate_password_hash(password))  # also burns the link
    session.clear()
    return jsonify({"ok": True})


def _verify_google(credential):
    """Check a Google Sign-In ID token with Google. Returns its claims, or None if it isn't valid for this app."""
    try:
        r = requests.get("https://oauth2.googleapis.com/tokeninfo", params={"id_token": credential}, timeout=8)
        t = r.json() if r.ok else None
    except (requests.RequestException, ValueError):
        return None
    if not t or t.get("aud") != GOOGLE_CLIENT_ID or t.get("iss") not in ("accounts.google.com", "https://accounts.google.com"):
        return None
    if str(t.get("email_verified")).lower() != "true" or not t.get("email") or not t.get("sub"):
        return None
    if int(t.get("exp", 0)) < time.time():
        return None
    return t


@app.post("/api/auth/google")
@auth_limited
def api_google():
    """Sign in (or sign up) with Google. An existing account with the same verified email is linked, which also
    recovers an account whose password was forgotten."""
    if not GOOGLE_CLIENT_ID or DESKTOP:
        return err("Google sign-in isn't set up here.", 404)
    claims = _verify_google(str((request.get_json(silent=True) or {}).get("credential") or ""))
    if not claims:
        return err("Google sign-in didn't work. Try again.", 401)
    email = claims["email"].strip().lower()
    u = db.get_user_by_google(claims["sub"]) or db.get_user_by_email(email)
    created = False
    if u:
        if not u.get("google_sub"):
            db.link_google(u["id"], claims["sub"])
        user_id = u["id"]
        if g.user and g.user["is_guest"] and g.user["id"] != user_id:
            db.delete_user(g.user["id"])
    else:
        name, _ = _clean_name(claims.get("name") or email.split("@")[0])
        if g.user and g.user["is_guest"]:  # keep the demo data, as with email sign-up
            db.upgrade_guest(g.user["id"], email, None, name)
            user_id = g.user["id"]
        else:
            user_id = db.create_user(email, None, name=name)
        db.link_google(user_id, claims["sub"])
        created = True
    _start_session(user_id)
    return jsonify({**_public_user(db.get_user(user_id)), "created": created}), 201 if created else 200


@app.post("/api/auth/guest")
@auth_limited
def api_guest():
    """Try the app with sample data, no sign-up. Guest accounts are purged after 7 days."""
    if g.user:
        return jsonify(_public_user(g.user))
    db.purge_old_guests()
    user_id = db.create_user(is_guest=True)
    _start_session(user_id)
    return jsonify(_public_user(db.get_user(user_id))), 201


@app.post("/api/auth/logout")
def api_logout():
    if g.user and g.user["is_guest"]:
        db.delete_user(g.user["id"])  # nothing else can reach a guest account once the session is gone
    session.clear()
    return jsonify({"ok": True})


@app.get("/api/me")
def api_me():
    return jsonify({**_public_user(g.user), "expense_count": db.count_expenses(), "custom_category_count": len(db.list_custom_categories())})


@app.put("/api/me/name")
def api_set_name():
    if g.user["is_guest"]:
        return err("Create an account to set your name.", 403)
    name, e = _clean_name((request.get_json(silent=True) or {}).get("name"))
    if e:
        return err(e)
    db.set_name(g.user["id"], name)
    return jsonify(_public_user(db.get_user(g.user["id"])))


@app.post("/api/me/password")
@auth_limited
def api_change_password():
    if g.user["is_guest"]:
        return err("Create an account first to set a password.", 403)
    d = request.get_json(silent=True) or {}
    current, new = str(d.get("current") or ""), str(d.get("new") or "")
    if g.user["password_hash"] and not check_password_hash(g.user["password_hash"], current):  # Google-only accounts set their first one
        return err("Your current password is incorrect.", 403)
    if not 8 <= len(new) <= 128:
        return err("New password must be 8 to 128 characters.")
    db.set_password(g.user["id"], generate_password_hash(new))
    _start_session(g.user["id"])  # other devices are signed out, this one stays in
    return jsonify({"ok": True})


@app.delete("/api/me")
def api_delete_me():
    if not g.user["is_guest"]:
        d = request.get_json(silent=True) or {}
        if g.user["password_hash"]:
            if not check_password_hash(g.user["password_hash"], str(d.get("password") or "")):
                return err("Password is incorrect.", 403)
        elif str(d.get("confirm") or "").strip().lower() != (g.user["email"] or ""):   # Google-only: type the email
            return err("Type your email address to confirm.", 403)
    db.delete_user(g.user["id"])
    session.clear()
    return jsonify({"deleted": True})


# ---------------- profile photo ----------------
_PHOTO_TYPES = {"image/jpeg": b"\xff\xd8\xff", "image/png": b"\x89PNG", "image/webp": b"RIFF"}
PHOTO_MAX = 200 * 1024


@app.put("/api/me/photo")
def api_set_photo():
    """{"photo": "data:image/jpeg;base64,..."}: the page crops and shrinks it to 256 px before sending."""
    if g.user["is_guest"]:
        return err("Create an account to add a photo.", 403)
    m = re.fullmatch(r"data:(image/(?:jpeg|png|webp));base64,([A-Za-z0-9+/=]+)", str((request.get_json(silent=True) or {}).get("photo") or ""))
    if not m:
        return err("Choose a JPG, PNG or WebP image.")
    try:
        raw = base64.b64decode(m.group(2), validate=True)
    except ValueError:
        return err("That image couldn't be read.")
    if not raw.startswith(_PHOTO_TYPES[m.group(1)]) or (m.group(1) == "image/webp" and raw[8:12] != b"WEBP"):
        return err("That file isn't the image it says it is.")
    if len(raw) > PHOTO_MAX:
        return err("That photo is too large. Try a smaller one.", 413)
    db.set_photo(g.user["id"], m.group(1), base64.b64encode(raw).decode())
    return jsonify(_public_user(db.get_user(g.user["id"])))


@app.delete("/api/me/photo")
def api_delete_photo():
    db.set_photo(g.user["id"], None, None)
    return jsonify(_public_user(db.get_user(g.user["id"])))


def _photo_response(user_id):
    p = db.get_photo(user_id) if user_id else None
    if not p:
        return err("No photo.", 404)
    resp = Response(base64.b64decode(p["data"]), mimetype=p["mime"])
    resp.headers["Cache-Control"] = "private, max-age=31536000, immutable"   # the URL changes with each new photo
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


@app.get("/api/me/photo")
def api_my_photo():
    return _photo_response(g.user["id"])


@app.get("/api/split/groups/<int:gid>/members/<int:mid>/photo")
def api_member_photo(gid, mid):
    """Photos are visible only to people who share a household (split group) with that person."""
    return _photo_response(db.split_member_account(gid, mid))


@app.get("/sw.js")
def service_worker():
    """Served from the site root so its scope covers every page."""
    resp = app.send_static_file("sw.js")
    resp.headers["Service-Worker-Allowed"] = "/"
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@app.get("/manifest.webmanifest")
def manifest():
    return app.send_static_file("manifest.webmanifest")


@app.get("/api/health")
def health():
    return jsonify({"ok": True, "gemini": ai.gemini_enabled(), "model": ai.GEMINI_MODEL, "database": "postgresql" if db.IS_PG else "sqlite"})


# ---------------- expenses ----------------
@app.get("/api/summary")
def api_summary():
    month = _month_arg()
    if month is False:
        return err("month must look like 2026-11.")
    return jsonify(analytics.summary(month))


@app.get("/api/expenses")
def api_expenses():
    month = _month_arg()
    if month is False:
        return err("month must look like 2026-11.")
    try:
        limit = max(1, min(int(request.args.get("limit", 50)), 200))
    except ValueError:
        return err("limit must be a whole number.")
    return jsonify(db.list_expenses(month, limit))


@app.post("/api/expenses")
def api_add_expense():
    v, e = _clean_expense(request.get_json(silent=True) or {})
    if e:
        return e
    category = v["category"] if v["category"] in db.user_categories() else ai.categorize(v["description"])[0]
    return jsonify(_log_result(v["amount"], v["description"], category, v["date"], "manual")), 201


@app.put("/api/expenses/<int:eid>")
def api_edit_expense(eid):
    old = db.get_expense(eid)
    if not old:
        return err("Expense not found.", 404)
    d = request.get_json(silent=True) or {}
    v, e = _clean_expense(d, old)
    if e:
        return e
    if v["category"] not in db.user_categories():
        v["category"] = old["category"]
    db.update_expense(eid, v["amount"], v["description"], v["category"], v["date"])
    return jsonify(db.get_expense(eid))


@app.delete("/api/expenses/<int:eid>")
def api_delete_expense(eid):
    return jsonify({"deleted": db.delete_expense(eid)})


@app.get("/api/export.csv")
def api_export_csv():
    month = _month_arg()
    if month is False:
        return err("month must look like 2026-11.")
    safe = lambda x: ("'" + x) if isinstance(x, str) and x[:1] in "=+-@\t\r" else x  # spreadsheet formula injection
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["date", "amount", "category", "description", "source"])
    for r in reversed(db.list_expenses(month, 100000)):
        w.writerow([r["date"], r["amount"], r["category"], safe(r["description"]), r["source"]])
    return Response(buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="finnex-{month or "all"}.csv"'})


@app.post("/api/quick-add")
@rate_limited
def api_quick_add():
    """Natural-language logging: 'spent 250 on lunch yesterday', 'coffee 80 and lunch 200', 'save 10000 by march'."""
    text = str((request.get_json(silent=True) or {}).get("text", "")).strip()
    if not text:
        return err("Type or say an expense, e.g. 'spent 250 on lunch'.")
    goal = ai.parse_goal(text)
    if goal:
        gid = db.add_goal(goal["name"], goal["target"], goal["deadline"])
        return jsonify({"kind": "goal", "goal": _goal_view(next(g for g in db.list_goals() if g["id"] == gid))}), 201
    items, engine = ai.parse_expenses(text)
    if not items:
        return err("I couldn't find an amount in that. Try: 'spent 250 on lunch'.")
    results = [_log_result(i["amount"], i["description"], i["category"], i["date"], "quick-add") for i in items]
    return jsonify({**results[0], "kind": "expense", "engine": engine, "items": results, "count": len(results)}), 201


# ---------------- recurring bills ----------------
@app.get("/api/recurring")
def api_recurring():
    return jsonify(db.list_recurring())


@app.post("/api/recurring")
def api_add_recurring():
    d = request.get_json(silent=True) or {}
    v, e = _clean_expense({**d, "date": None})
    if e:
        return e
    if v["category"] not in db.user_categories():
        v["category"] = ai.categorize(v["description"])[0]
    try:
        day = int(d.get("day"))
    except (TypeError, ValueError):
        return err("Day of month must be 1 to 31.")
    if not 1 <= day <= 31:
        return err("Day of month must be 1 to 31.")
    rid = db.add_recurring(v["description"], v["amount"], v["category"], day)
    db.apply_recurring()
    return jsonify(next(r for r in db.list_recurring() if r["id"] == rid)), 201


@app.put("/api/recurring/<int:rid>")
def api_toggle_recurring(rid):
    db.set_recurring_active(rid, bool((request.get_json(silent=True) or {}).get("active")))
    return jsonify({"ok": True})


@app.delete("/api/recurring/<int:rid>")
def api_delete_recurring(rid):
    return jsonify({"deleted": db.delete_recurring(rid)})


# ---------------- savings goals ----------------
def _goal_view(g):
    remaining = max(g["target"] - g["saved"], 0)
    out = {**g, "remaining": round(remaining), "pct": min(100, round(g["saved"] / g["target"] * 100)),
           "done": g["saved"] >= g["target"], "monthly_needed": None, "days_left": None}
    if g["deadline"] and remaining:
        days = (date.fromisoformat(g["deadline"]) - db.today()).days
        out["days_left"] = days
        out["monthly_needed"] = round(remaining / max(days / 30.4, 1)) if days > 0 else round(remaining)
    return out


@app.get("/api/goals")
def api_goals():
    return jsonify([_goal_view(g) for g in db.list_goals()])


@app.post("/api/goals")
def api_add_goal():
    d = request.get_json(silent=True) or {}
    name = str(d.get("name") or "").strip()
    try:
        target, saved = float(d.get("target")), float(d.get("saved") or 0)
    except (TypeError, ValueError):
        return err("Target must be a number.")
    if not name:
        return err("Give the goal a name.")
    if not (math.isfinite(target) and 0 < target <= 100_000_000 and math.isfinite(saved) and 0 <= saved <= target):
        return err("Target must be a positive amount and savings so far cannot exceed it.")
    deadline = d.get("deadline") or None
    if deadline:
        try:
            if date.fromisoformat(deadline) <= db.today():
                return err("Deadline must be in the future.")
        except ValueError:
            return err("Deadline must be YYYY-MM-DD.")
    gid = db.add_goal(name, target, deadline, saved)
    return jsonify(_goal_view(next(g for g in db.list_goals() if g["id"] == gid))), 201


@app.post("/api/goals/<int:gid>/contribute")
def api_goal_contribute(gid):
    try:
        amount = float((request.get_json(silent=True) or {}).get("amount"))
    except (TypeError, ValueError):
        return err("Amount must be a number.")
    if not math.isfinite(amount) or amount == 0 or abs(amount) > 10_000_000:
        return err("Enter a non-zero amount.")
    if not db.contribute_goal(gid, amount):
        return err("Goal not found.", 404)
    return jsonify(_goal_view(next(g for g in db.list_goals() if g["id"] == gid)))


@app.delete("/api/goals/<int:gid>")
def api_delete_goal(gid):
    return jsonify({"deleted": db.delete_goal(gid)})


# ---------------- custom categories ----------------
_CAT_NAME = re.compile(r"^[\w &/'’.,()+-]{1,30}$")


@app.get("/api/categories")
def api_categories():
    return jsonify({"builtin": db.CATEGORIES, "custom": db.list_custom_categories(), "icons": db.ICONS, "colors": db.COLORS,
                    "max": db.MAX_CUSTOM_CATEGORIES})


@app.post("/api/categories")
def api_add_category():
    d = request.get_json(silent=True) or {}
    name = re.sub(r"\s+", " ", str(d.get("name") or "").strip())
    icon, color = d.get("icon"), d.get("color")
    if not _CAT_NAME.match(name):
        return err("Name must be 1 to 30 characters: letters, numbers, spaces and & / ' . , ( ) + -")
    if icon not in db.ICONS or color not in db.COLORS:
        return err("Pick an icon and a colour from the lists.")
    existing = db.user_categories()
    if name.casefold() in {c.casefold() for c in existing}:
        return err("You already have a category with that name.", 409)
    if len(existing) - len(db.CATEGORIES) >= db.MAX_CUSTOM_CATEGORIES:
        return err(f"You can add up to {db.MAX_CUSTOM_CATEGORIES} custom categories.")
    try:
        budget = float(d.get("budget") or 0)
    except (TypeError, ValueError):
        return err("Budget must be a number.")
    if not math.isfinite(budget) or not 0 <= budget <= 10_000_000:
        return err("Budget must be between 0 and 1,00,00,000.")
    kind = d.get("kind") if d.get("kind") in ("need", "want") else analytics.need_or_want(name, "", {})
    db.add_category(name, icon, color, budget)
    st = db.get_settings()
    db.update_settings(kinds={**st["kinds"], name: kind},
                       fixed=sorted(set(st["fixed"]) | {name}) if d.get("fixed") else st["fixed"])
    return jsonify({"name": name, "icon": icon, "color": color, "budget": budget, "kind": kind, "fixed": bool(d.get("fixed"))}), 201


@app.put("/api/categories/<path:name>")
def api_edit_category(name):
    d = request.get_json(silent=True) or {}
    if d.get("icon") not in db.ICONS or d.get("color") not in db.COLORS:
        return err("Pick an icon and a colour from the lists.")
    if not db.update_category(name, d["icon"], d["color"]):
        return err("Custom category not found.", 404)
    return jsonify({"ok": True})


@app.delete("/api/categories/<path:name>")
def api_delete_category(name):
    if not db.delete_category(name):
        return err("Custom category not found.", 404)
    return jsonify({"deleted": name, "moved_to": "Other"})


# ---------------- split bills ----------------
def _split_name(raw, what="Name", limit=40):
    name = "".join(ch for ch in re.sub(r"\s+", " ", str(raw or "")).strip() if ch.isprintable())
    if not name:
        return None, f"{what} is required."
    if len(name) > limit:
        return None, f"{what} must be at most {limit} characters."
    return name, None


def _settle_up(net):
    """Fewest payments that clear every balance: largest debtor pays largest creditor, repeat. net: {member_id: paise}."""
    debt = sorted([[-v, m] for m, v in net.items() if v < 0], reverse=True)
    cred = sorted([[v, m] for m, v in net.items() if v > 0], reverse=True)
    out, i, j = [], 0, 0
    while i < len(debt) and j < len(cred):
        pay = min(debt[i][0], cred[j][0])
        out.append({"from": debt[i][1], "to": cred[j][1], "amount": pay / 100})
        debt[i][0] -= pay
        cred[j][0] -= pay
        i += debt[i][0] == 0
        j += cred[j][0] == 0
    return out


def _split_view(group):
    """Everything the Split page shows for one group: records, who paid what, each person's share and balance."""
    gid = group["id"]
    expenses, settlements = db.list_split_expenses(gid), db.list_split_settlements(gid)
    members = {m["id"]: {**m, "paid": 0, "share": 0, "sent": 0, "received": 0} for m in group["members"]}
    for e in expenses:
        if e["paid_by"] in members:
            members[e["paid_by"]]["paid"] += round(e["amount"] * 100)
        for mid, share in e["shares"].items():
            if mid in members:
                members[mid]["share"] += round(share * 100)
        e["shares"] = {str(k): v for k, v in e["shares"].items()}
    for s in settlements:
        if s["from_member"] in members:
            members[s["from_member"]]["sent"] += round(s["amount"] * 100)
        if s["to_member"] in members:
            members[s["to_member"]]["received"] += round(s["amount"] * 100)
    net = {mid: m["paid"] - m["share"] + m["sent"] - m["received"] for mid, m in members.items()}
    for mid, m in members.items():
        m.update(paid=m["paid"] / 100, share=m["share"] / 100, sent=m["sent"] / 100, received=m["received"] / 100, balance=net[mid] / 100)
    return {**group, "members": list(members.values()), "expenses": expenses, "settlements": settlements,
            "settle_up": _settle_up(net), "total": round(sum(e["amount"] for e in expenses), 2)}


def _split_group_or_404(gid):
    group = db.get_split_group(gid)
    return (group, None) if group else (None, err("Group not found.", 404))


@app.get("/api/split")
def api_split_groups():
    return jsonify(db.list_split_groups())


@app.post("/api/split/groups")
def api_split_add_group():
    """{"name": "Flat 302", "people": 4, "names": ["You", "Rahul", ...]}: names are optional and padded with Person 2, 3..."""
    d = request.get_json(silent=True) or {}
    name, e = _split_name(d.get("name") or "Our home", "Group name")
    if e:
        return err(e)
    try:
        people = int(d.get("people"))
    except (TypeError, ValueError):
        return err("Number of people must be a whole number.")
    if not 2 <= people <= db.MAX_SPLIT_MEMBERS:
        return err(f"A group needs 2 to {db.MAX_SPLIT_MEMBERS} people.")
    raw = d.get("names") if isinstance(d.get("names"), list) else []
    names = []
    for i in range(people):
        given = str(raw[i]).strip() if i < len(raw) and raw[i] is not None else ""
        n, e = _split_name(given or ("You" if i == 0 else f"Person {i + 1}"))
        if e:
            return err(e)
        names.append(n)
    if len({n.casefold() for n in names}) != len(names):
        return err("Give each person a different name.")
    gid = db.add_split_group(name, names)
    return jsonify(_split_view(db.get_split_group(gid))), 201


@app.get("/api/split/groups/<int:gid>")
def api_split_group(gid):
    group, e = _split_group_or_404(gid)
    return e or jsonify(_split_view(group))


@app.delete("/api/split/groups/<int:gid>")
def api_split_delete_group(gid):
    group, e = _split_group_or_404(gid)
    if e:
        return e
    if not group["i_own"]:
        return err("Only the person who set up this group can delete it. You can leave it instead.", 403)
    return jsonify({"deleted": db.delete_split_group(gid)})


# ---- households: invite people to join with their own account ----
@app.post("/api/split/groups/<int:gid>/members/<int:mid>/invite")
def api_split_invite(gid, mid):
    """Owner only: a code for one person's place in the group. Whoever enters it is linked to that name."""
    group, e = _split_group_or_404(gid)
    if e:
        return e
    if not group["i_own"]:
        return err("Only the person who set up this group can invite people.", 403)
    m = next((m for m in group["members"] if m["id"] == mid), None)
    if not m:
        return err("Person not found.", 404)
    if m["joined"]:
        return err(f"{m['name']} has already joined.", 409)
    code = db.create_split_invite(gid, mid)
    return jsonify({"code": code, "days": db.INVITE_DAYS, "link": request.host_url.rstrip("/") + "/split?join=" + code,
                    "group": _split_view(db.get_split_group(gid))}), 201


@app.delete("/api/split/groups/<int:gid>/members/<int:mid>/invite")
def api_split_cancel_invite(gid, mid):
    group, e = _split_group_or_404(gid)
    if e:
        return e
    if not group["i_own"]:
        return err("Only the person who set up this group can manage invites.", 403)
    db.cancel_split_invite(gid, mid)
    return jsonify(_split_view(db.get_split_group(gid)))


@app.post("/api/split/join")
@rate_limited
def api_split_join():
    if g.user and g.user["is_guest"]:
        return err("Create a free account first, so the group can reach you on any device. Your demo data comes with you.", 403)
    gid, reason = db.join_split_group((request.get_json(silent=True) or {}).get("code"))
    if reason:
        return err(reason, 404 if "valid" in reason or "expired" in reason else 409)
    return jsonify(_split_view(db.get_split_group(gid))), 201


@app.post("/api/split/groups/<int:gid>/leave")
def api_split_leave(gid):
    group, e = _split_group_or_404(gid)
    if e:
        return e
    if group["i_own"]:
        return err("You set up this group, so you can't leave it. You can delete it instead.", 400)
    db.leave_split_group(gid)
    return jsonify({"left": True})


@app.post("/api/split/groups/<int:gid>/members")
def api_split_add_member(gid):
    group, e = _split_group_or_404(gid)
    if e:
        return e
    if not group["i_own"]:
        return err("Only the person who set up this group can add people.", 403)
    name, e = _split_name((request.get_json(silent=True) or {}).get("name"))
    if e:
        return err(e)
    if len(group["members"]) >= db.MAX_SPLIT_MEMBERS:
        return err(f"A group can have up to {db.MAX_SPLIT_MEMBERS} people.")
    if name.casefold() in {m["name"].casefold() for m in group["members"]}:
        return err("Someone in this group already has that name.", 409)
    db.add_split_member(gid, name)
    return jsonify(_split_view(db.get_split_group(gid))), 201


@app.put("/api/split/groups/<int:gid>/members/<int:mid>")
def api_split_rename_member(gid, mid):
    group, e = _split_group_or_404(gid)
    if e:
        return e
    if not group["i_own"] and not any(m["id"] == mid and m["is_me"] for m in group["members"]):
        return err("You can only rename yourself.", 403)
    name, e = _split_name((request.get_json(silent=True) or {}).get("name"))
    if e:
        return err(e)
    if name.casefold() in {m["name"].casefold() for m in group["members"] if m["id"] != mid}:
        return err("Someone in this group already has that name.", 409)
    if not db.rename_split_member(gid, mid, name):
        return err("Person not found.", 404)
    return jsonify(_split_view(db.get_split_group(gid)))


@app.delete("/api/split/groups/<int:gid>/members/<int:mid>")
def api_split_delete_member(gid, mid):
    group, e = _split_group_or_404(gid)
    if e:
        return e
    if not group["i_own"]:
        return err("Only the person who set up this group can remove people.", 403)
    if len(group["members"]) <= 2:
        return err("A group needs at least 2 people.")
    if db.member_in_use(gid, mid):
        return err("This person is part of recorded expenses or payments. Delete those first.", 409)
    if not db.delete_split_member(gid, mid):
        return err("You can't remove yourself, or someone who has joined with their own account (they can leave).", 400)
    return jsonify(_split_view(db.get_split_group(gid)))


@app.post("/api/split/groups/<int:gid>/expenses")
def api_split_add_expense(gid):
    """{"description", "amount", "category", "date", "paid_by": member id, "members": [member ids taking part]}."""
    group, e = _split_group_or_404(gid)
    if e:
        return e
    d = request.get_json(silent=True) or {}
    v, e = _clean_expense({**d, "category": d.get("category") or "Other"})
    if e:
        return e
    if not d.get("category") or v["category"] not in db.user_categories():   # "Auto": pick it from the description
        v["category"] = ai.categorize_rules(v["description"]) if v["description"] else "Other"
    ids = {m["id"] for m in group["members"]}
    try:
        paid_by = int(d.get("paid_by"))
        members = sorted({int(x) for x in (d.get("members") or [])})
    except (TypeError, ValueError):
        return err("Pick who paid and who is sharing.")
    if paid_by not in ids:
        return err("Pick who paid from the group.")
    if not members or not set(members) <= ids:
        return err("Pick at least one person sharing this expense.")
    db.add_split_expense(gid, v["description"], v["amount"], v["category"], v["date"], paid_by, members)
    return jsonify(_split_view(db.get_split_group(gid))), 201


@app.delete("/api/split/groups/<int:gid>/expenses/<int:sid>")
def api_split_delete_expense(gid, sid):
    if not db.delete_split_expense(gid, sid):
        return err("Expense not found, or added by someone else (only they or the group's owner can delete it).", 404)
    group, e = _split_group_or_404(gid)
    return e or jsonify(_split_view(group))


@app.post("/api/split/groups/<int:gid>/settlements")
def api_split_settle(gid):
    """Record a repayment: {"from": member id, "to": member id, "amount", "date"}."""
    group, e = _split_group_or_404(gid)
    if e:
        return e
    d = request.get_json(silent=True) or {}
    ids = {m["id"] for m in group["members"]}
    try:
        frm, to, amount = int(d.get("from")), int(d.get("to")), float(d.get("amount"))
    except (TypeError, ValueError):
        return err("Pick who paid whom and enter an amount.")
    if frm not in ids or to not in ids or frm == to:
        return err("Pick two different people from the group.")
    if not group["i_own"] and not any(m["id"] == to and m["is_me"] for m in group["members"]):
        receiver = next(m["name"] for m in group["members"] if m["id"] == to)
        return err(f"Only {receiver} (who gets the money) or the group's owner can mark this as paid.", 403)
    if not math.isfinite(amount) or not 0 < amount <= 10_000_000:
        return err("Amount must be between 0 and 1,00,00,000.")
    when = d.get("date") or db.today().isoformat()
    if not _valid_date(when):
        return err("Date must be YYYY-MM-DD and not in the future.")
    db.add_split_settlement(gid, frm, to, round(amount, 2), when)
    return jsonify(_split_view(group)), 201


@app.delete("/api/split/groups/<int:gid>/settlements/<int:sid>")
def api_split_delete_settlement(gid, sid):
    if not db.delete_split_settlement(gid, sid):
        return err("Payment not found, or you can't remove it (only the group's owner or the person paid can).", 404)
    group, e = _split_group_or_404(gid)
    return e or jsonify(_split_view(group))


# ---------------- budgets ----------------
@app.get("/api/budgets")
def api_budgets():
    return jsonify(db.get_budgets())


@app.put("/api/budgets")
def api_set_budgets():
    d = request.get_json(silent=True) or {}
    clean = {}
    for cat, val in d.items():
        try:
            v = float(val)
        except (TypeError, ValueError):
            return err(f"Budget for {cat} must be a number.")
        if cat not in db.user_categories() or not math.isfinite(v) or v < 0:
            return err(f"Invalid budget entry: {cat}.")
        clean[cat] = v
    db.set_budgets(clean)
    return jsonify(db.get_budgets())


# ---------------- statement import ----------------
@app.post("/api/statement/parse")
@rate_limited
def api_statement_parse():
    """Read an uploaded CSV / PDF / screenshot (or the built-in sample) and return rows for review. Nothing is saved yet."""
    try:
        if request.args.get("sample") == "1":
            result = statement.parse_statement(statement.sample_csv().encode(), "sample_upi_statement.csv", "text/csv")
        else:
            f = request.files.get("file")
            if not f:
                return err("Choose a file to upload.")
            result = statement.parse_statement(f.read(), f.filename or "", f.mimetype or "")
    except statement.StatementError as e:
        return err(str(e))
    return jsonify(result)


@app.get("/api/statement/sample.csv")
def api_statement_sample():
    return Response(statement.sample_csv(), mimetype="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="sample_upi_statement.csv"'})


@app.post("/api/statement/import")
def api_statement_import():
    rows = (request.get_json(silent=True) or {}).get("rows")
    if not isinstance(rows, list) or not rows:
        return err("Nothing selected to import.")
    if len(rows) > statement.MAX_ROWS:
        return err(f"Import at most {statement.MAX_ROWS} rows at a time.")
    clean = []
    for n, r in enumerate(rows, 1):
        if not isinstance(r, dict):
            return err(f"Row {n} is not valid.")
        v, e = _clean_expense(r)
        if e:
            return err(f"Row {n}: {e[0].get_json()['error']}")
        if v["category"] not in db.user_categories():
            v["category"] = ai.categorize_rules(v["description"])
        clean.append(v)
    n = db.add_expenses_bulk(clean, "statement")
    months = sorted({v["date"][:7] for v in clean})
    return jsonify({"imported": n, "total": round(sum(v["amount"] for v in clean)), "months": months}), 201


# ---------------- unusual spending, needs/wants, health ----------------
@app.get("/api/flags")
def api_flags():
    return jsonify({"flags": analytics.spending_flags(), "needs_wants": analytics.needs_wants(income=db.get_income())})


@app.get("/api/health-score")
def api_health_score():
    return jsonify(analytics.health_score(db.get_income()))


@app.get("/api/savings")
def api_savings():
    return jsonify(analytics.savings(db.get_income()))


@app.get("/api/income")
def api_get_income():
    return jsonify({"income": db.get_income()})


@app.put("/api/income")
def api_set_income():
    raw = (request.get_json(silent=True) or {}).get("income")
    try:
        v = float(raw or 0)
    except (TypeError, ValueError):
        return err("Income must be a number.")
    if not math.isfinite(v) or not 0 <= v <= 100_000_000:
        return err("Income must be between 0 and 10,00,00,000.")
    db.set_income(v or None)
    return jsonify({"income": db.get_income()})


# ---------------- plan: income, spending cap, need/want, fixed costs, savings shares ----------------
def _plan_view():
    st, cats, budgets = db.get_settings(), db.user_categories(), db.get_budgets()
    kinds = {c: analytics.need_or_want(c, "", st["kinds"]) for c in cats}
    limits = round(sum(budgets.get(c, 0) for c in cats))
    # with no cap chosen yet, the limits themselves are the cap (as everywhere else in the app)
    return {"income": db.get_income(), "cap": st["cap"] or limits or None, "cap_set": bool(st["cap"]), "limits_total": limits,
            "kinds": kinds, "fixed": [c for c in st["fixed"] if c in cats],
            "alloc": st["alloc"], "categories": cats}


@app.get("/api/plan")
def api_plan():
    return jsonify(_plan_view())


@app.put("/api/plan")
def api_set_plan():
    d = request.get_json(silent=True) or {}
    cats, changes = db.user_categories(), {}
    st = db.get_settings()
    if "cap" in d:
        try:
            cap = float(d["cap"] or 0)
        except (TypeError, ValueError):
            return err("Spending cap must be a number.")
        if not math.isfinite(cap) or not 0 <= cap <= 100_000_000:
            return err("Spending cap must be between 0 and 10,00,00,000.")
        changes["cap"] = cap or None
    if "kinds" in d:
        k = d["kinds"]
        if not isinstance(k, dict) or any(c not in cats or v not in ("need", "want") for c, v in k.items()):
            return err("Each category must be a need or a want.")
        changes["kinds"] = {**st["kinds"], **k}
    if "fixed" in d:
        f = d["fixed"]
        if not isinstance(f, list) or any(c not in cats for c in f):
            return err("Unknown category in fixed costs.")
        changes["fixed"] = sorted(set(f))
    if "alloc" in d:
        a, ids = d["alloc"], {str(g["id"]) for g in db.list_goals()}
        if not isinstance(a, dict):
            return err("Savings shares must be a list of goals and amounts.")
        clean = {}
        for gid, v in a.items():
            if v is None:
                continue  # back to automatic
            try:
                v = float(v)
            except (TypeError, ValueError):
                return err("Each share must be a number.")
            if str(gid) not in ids or not math.isfinite(v) or not 0 <= v <= 100_000_000:
                return err("Invalid savings share.")
            clean[str(gid)] = v
        changes["alloc"] = {**{k: v for k, v in st["alloc"].items() if k in ids and k not in a}, **clean}
    db.update_settings(**changes)
    return jsonify(_plan_view())


@app.post("/api/savings/move")
def api_savings_move():
    """Put this month's planned savings into the goals, as shared on the Plan page. Once a month."""
    v = analytics.savings(db.get_income())
    al = v["allocation"]
    if al["moved_this_month"]:
        return err("This month's savings are already in your goals.", 409)
    moved = [g for g in al["goals"] if g["amount"] > 0]
    if not moved:
        return err("Nothing to move: set a spending cap below your income, and add a goal.")
    for g in moved:
        db.contribute_goal(g["goal_id"], g["amount"])
    db.update_settings(alloc_done=al["month"])
    return jsonify({"moved": moved, "total": sum(g["amount"] for g in moved)})


@app.post("/api/budget/split")
def api_budget_split():
    """Onboarding: divide a monthly income into category budgets (50/30/20). {"income": n, "save": bool}."""
    d = request.get_json(silent=True) or {}
    try:
        income = float(d.get("income") or 0)
    except (TypeError, ValueError):
        return err("Income must be a number.")
    if not math.isfinite(income) or not 1000 <= income <= 100_000_000:
        return err("Enter a monthly income of at least ₹1,000.")
    split = ai.split_income(income)
    if d.get("save"):
        db.set_income(income)
        db.set_budgets({r["category"]: r["limit"] for r in split["categories"]})
        db.update_settings(cap=split["needs"] + split["wants"])  # the limits add up to the cap; the rest is savings
    return jsonify({**split, "saved": bool(d.get("save"))})


@app.get("/api/budget/suggest")
@rate_limited
def api_budget_suggest():
    plan, engine = ai.suggest_budget(db.get_income())
    if not plan:
        return err("Log at least a week of spending first, so there is a pattern to plan from.")
    return jsonify({**plan, "engine": engine})


@app.get("/api/goals/<int:gid>/plan")
@rate_limited
def api_goal_plan(gid):
    goal = next((x for x in db.list_goals() if x["id"] == gid), None)
    if not goal:
        return err("Goal not found.", 404)
    plan, engine = ai.savings_plan(goal, db.get_income())
    return jsonify({**plan, "engine": engine})


# ---------------- AI ----------------
@app.get("/api/insights")
@rate_limited
def api_insights():
    result, engine = ai.insights(refresh=request.args.get("refresh") == "1")
    return jsonify({**result, "engine": engine})


@app.get("/api/weekly")
@rate_limited
def api_weekly():
    text, engine = ai.weekly_summary(refresh=request.args.get("refresh") == "1")
    return jsonify({**analytics.weekly(), "text": text, "engine": engine})


@app.get("/api/what-if")
def api_what_if():
    cat = request.args.get("category")
    try:
        pct = float(request.args.get("pct", 10))
    except ValueError:
        return err("pct must be a number.")
    if cat not in db.user_categories() or not 0 <= pct <= 100:
        return err("Pick a category and a percentage between 0 and 100.")
    return jsonify(analytics.what_if(cat, pct))


@app.post("/api/chat")
@rate_limited
def api_chat():
    d = request.get_json(silent=True) or {}
    q = str(d.get("question", "")).strip()
    if not q:
        return err("Ask me something about your budget.")
    answer, engine, kind = ai.chat(q[:500], mode="learn" if d.get("mode") == "learn" else "auto")
    return jsonify({"answer": answer, "engine": engine, "kind": kind})


@app.post("/api/transcribe")
@rate_limited
def api_transcribe():
    """Recorded voice note (raw audio body) to text with Gemini. Used where the browser has no speech recognition."""
    audio = request.get_data(cache=False)
    if len(audio) > 4 * 1024 * 1024:
        return err("That recording is too long. Keep it under a minute.")
    if not ai.gemini_enabled():
        return err("Voice input needs a Gemini API key." + (" Add one on the Account page." if DESKTOP else ""), 503)
    text = ai.transcribe(audio, request.content_type or "")
    if not text:
        return err("Couldn't hear that. Try again or type it.", 422)
    return jsonify({"text": text})


@app.get("/api/desktop/settings")
def api_desktop_settings():
    if not DESKTOP:
        return err("Not available.", 404)
    key = os.getenv("GEMINI_API_KEY", "")
    return jsonify({"gemini_key_set": bool(key), "gemini_key_hint": ("…" + key[-4:]) if len(key) > 8 else ""})


@app.put("/api/desktop/settings")
def api_desktop_settings_save():
    """Desktop app: save (or clear) the user's own Gemini key in the local config file and use it right away."""
    if not DESKTOP:
        return err("Not available.", 404)
    key = str((request.get_json(silent=True) or {}).get("gemini_key", "")).strip()
    if key and not re.fullmatch(r"[A-Za-z0-9_.\-]{20,200}", key):
        return err("That doesn't look like a Gemini API key.")
    cfg = {}
    if DESKTOP_CONFIG and os.path.exists(DESKTOP_CONFIG):
        try:
            cfg = json.load(open(DESKTOP_CONFIG))
        except (OSError, ValueError):
            cfg = {}
    cfg["GEMINI_API_KEY"] = key
    if DESKTOP_CONFIG:
        os.makedirs(os.path.dirname(DESKTOP_CONFIG), exist_ok=True)
        fd = os.open(DESKTOP_CONFIG, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(cfg, f)
    if key:
        os.environ["GEMINI_API_KEY"] = key
    else:
        os.environ.pop("GEMINI_API_KEY", None)
    return api_desktop_settings()


@app.post("/api/reset-demo")
def api_reset():
    """Reload the sample dataset for a demo account."""
    if not g.user["is_guest"]:
        return err("Only demo accounts can reload sample data.", 403)
    db.reset_demo()
    return jsonify({"ok": True})


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", 5000)), debug=os.getenv("FLASK_DEBUG") == "1")
