"""AI-Powered Personal Finance & Budgeting Assistant — Flask app."""
import calendar
import csv
import hmac
import io
import json
import logging
import math
import os
import re
import secrets
import time
from datetime import date, timedelta

from flask import Flask, Response, g, jsonify, redirect, render_template, request, session

try:  # optional: load .env locally (before the modules below read their settings)
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

# Local modules come after .env is loaded, because they read their settings when imported.
import accounts  # noqa: E402  (sign-in, reset, Google, profile photos)
import ai  # noqa: E402
import analytics  # noqa: E402
import db  # noqa: E402
import mailer  # noqa: E402
import split_routes  # noqa: E402  (split bills and households)
from money import inr  # noqa: E402
from site_config import DOCS, SAMPLE, SITE  # noqa: E402
import statement  # noqa: E402
from accounts import GOOGLE_CLIENT_ID, _pw_version  # noqa: E402
from web import DESKTOP, _clean_expense, _month_arg, err, rate_limited, reset_rate_limits  # noqa: E402,F401  (reset_rate_limits: used by tests)


logging.basicConfig(level=logging.INFO)
app = Flask(__name__)
DESKTOP_CONFIG = os.getenv("PANNEX_CONFIG", "")  # desktop only: JSON file holding the user's own Gemini key
_DESKTOP_TOKEN = os.environ.pop("PANNEX_TOKEN", "")  # per-launch secret; the desktop window sends it as a cookie
ASSET_V = str(int(time.time()))  # changes on every deploy/restart so browsers fetch fresh CSS and JS


@app.context_processor
def _asset_version():
    return {"asset_v": ASSET_V, "desktop": DESKTOP, "can_reset": not DESKTOP or mailer.configured(),
            "google_client_id": "" if DESKTOP else GOOGLE_CLIENT_ID,
            "upload_mb": statement.MAX_MB, "site": SITE}


def _secret_key():
    """SECRET_KEY from the environment; for local runs a random key is generated once and kept in data/."""
    key = os.getenv("SECRET_KEY")
    if key:
        return key
    if os.getenv("VERCEL"):
        raise RuntimeError("Set SECRET_KEY in the Vercel project's environment variables.")
    path = os.path.join(os.path.dirname(db.DB_PATH) if not db.IS_PG else os.path.join(os.path.dirname(__file__), "data"), "secret.key")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if not os.path.exists(path):
        with open(path, "w") as f:
            f.write(secrets.token_hex(32))
    return open(path).read().strip()


app.config.update(SECRET_KEY=_secret_key(), SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                  SESSION_COOKIE_SECURE=os.getenv("COOKIE_SECURE") == "1", PERMANENT_SESSION_LIFETIME=timedelta(days=30),
                  MAX_CONTENT_LENGTH=statement.MAX_BYTES + 256 * 1024)
db.init_db()
app.register_blueprint(accounts.bp)
app.register_blueprint(split_routes.bp)


@app.after_request
def _security_headers(resp):
    """No framing (clickjacking), no MIME sniffing, and no full URLs (reset links carry a token) leaking to other sites."""
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Content-Security-Policy", "frame-ancestors 'none'")
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    return resp


_PUBLIC_PREFIXES = ("/static/", "/api/auth/", "/docs/")
_PUBLIC_PATHS = {"/", "/download", "/demo", "/docs", "/privacy", "/terms",   # the public website (site_config.py)
                 "/app/login", "/app/reset", "/api/health", "/sw.js", "/manifest.webmanifest"}
# The app's pages used to sit at the site root; old bookmarks, invite and reset links still work.
_OLD_PAGES = {"/login", "/reset", "/welcome", "/add", "/insights", "/expenses", "/assistant", "/split",
              "/account", "/budgets", "/import", "/report"}


@app.before_request
def _gate():
    """CSRF header for API writes, sign-in requirement, and per-request current user."""
    path = request.path
    if DESKTOP and _DESKTOP_TOKEN and not hmac.compare_digest(request.cookies.get("pannex_desktop", ""), _DESKTOP_TOKEN):
        return err("PanNex desktop: open this from the PanNex app.", 403)  # other local programs and websites can't use it
    db.begin_request()
    if request.method == "GET" and path == "/app/":
        return redirect("/app", 301)
    if request.method == "GET" and path in _OLD_PAGES:
        qs = request.query_string.decode()
        return redirect("/app" + path + ("?" + qs if qs else ""), 301)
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
        if request.method == "GET" and path in ("/app", "/app/expenses", "/api/summary"):  # one query: only where bills matter
            db.apply_recurring()
        return None
    if path in _PUBLIC_PATHS or path.startswith(_PUBLIC_PREFIXES):
        return None
    if path.startswith("/api/"):
        return jsonify({"error": "Please sign in.", "auth_required": True}), 401
    return redirect("/app/login" + (f"?next={path}" if path != "/app" else ""))


@app.teardown_request
def _forget_user(_exc):
    db.clear_user()
    db.end_request()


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
TABS = [("home", "/app", "Dashboard", "i-grid"), ("insights", "/app/insights", "Insights", "i-chart"),
        ("add", "/app/add", "Add", "i-plus"), ("expenses", "/app/expenses", "Expenses", "i-list"),
        ("split", "/app/split", "Split", "i-users"), ("assistant", "/app/assistant", "Assistant", "i-chat")]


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


def _needs_welcome():
    """A brand-new account that has not been through the welcome flow yet (shown once, right after sign-up)."""
    return bool(g.user) and not g.user["is_guest"] and g.user.get("onboarded") == 0


def _page(name, template, title, tabs=True, **extra):
    full, first, sub = _who()
    return render_template(template, **extra, page=name, title=title, tabs=TABS if tabs else None, categories=db.user_categories(), category_meta=db.category_meta(),
                           avatar=_avatar_letter(), avatar_photo=_avatar_photo(), ai_live=ai.gemini_enabled(), user_name=full, first_name=first, user_sub=sub,
                           is_guest=bool(g.user and g.user["is_guest"]))


@app.get("/app/login")
def page_login():
    if g.user and not g.user["is_guest"]:
        return redirect("/app")
    return render_template("auth.html", page="auth", title="Sign in", tabs=None, categories=db.user_categories(), category_meta=db.category_meta(),
                           ai_live=ai.gemini_enabled())


@app.get("/app/reset")
def page_reset():
    return render_template("reset.html", page="auth", title="Reset password", tabs=None, categories=db.user_categories(), category_meta=db.category_meta(),
                           ai_live=ai.gemini_enabled())


@app.get("/")
def landing():
    """The public front page: what PanNex is, and where to download it. The desktop app goes straight to the app."""
    return _site("home.html", "Money, made clear", sample=SAMPLE)


# ---------------- public website (front page, downloads, docs) ----------------
app.add_template_filter(lambda n: "₹" + inr(n), "inr")

def _site(template, title, **extra):
    """A page of the public website. The desktop app has no website: it opens the app instead."""
    if DESKTOP:
        return redirect("/app")
    return render_template("site/" + template, page_title=title, docs=DOCS, **extra)


@app.get("/download")
def site_download():
    return _site("download.html", "Download")


@app.get("/privacy")
def site_privacy():
    return _site("privacy.html", "Privacy")


@app.get("/terms")
def site_terms():
    return _site("terms.html", "Terms of use")


@app.get("/demo")
def site_demo():
    """Explore the app with sample data. A demo account is a separate account of its own, deleted after 7 days.
    The account is made by a POST from the page (never by this GET), so link previews and prefetchers can't make one."""
    if g.user and g.user["is_guest"]:
        return redirect("/app")
    return _site("demo.html", "Live demo", signed_in=bool(g.user))


_DOC_INDEX = []


def _doc_index():
    """Search entries for the docs: each page, and each of its h2/h3 headings (read once from the templates)."""
    if not _DOC_INDEX:
        for d in DOCS:
            url = "/docs" + ("/" + d["slug"] if d["slug"] else "")
            _DOC_INDEX.append({"title": d["title"], "page": "Page", "url": url, "text": d["search"], "kind": "page"})
            path = os.path.join(app.root_path, "templates", "site", "docs", (d["slug"] or "index") + ".html")
            src = open(path, encoding="utf-8").read()
            for m in re.finditer(r'<h([23]) id="([^"]+)">(.*?)</h\1>(?=(.{0,400}))', src, re.S):
                text = re.sub(r"<[^>]+>|\{[{%].*?[%}]\}", " ", m.group(4))
                _DOC_INDEX.append({"title": re.sub(r"<[^>]+>", "", m.group(3)), "page": d["title"], "url": f"{url}#{m.group(2)}",
                                   "text": " ".join(text.split())[:240], "kind": "section"})
    return _DOC_INDEX


@app.get("/docs")
@app.get("/docs/<slug>")
def site_docs(slug=""):
    doc = next((d for d in DOCS if d["slug"] == slug), None)
    if doc is None:
        return _site("docs/missing.html", "Page not found", doc=None, doc_index=_doc_index()), 404
    return _site(f"docs/{slug or 'index'}.html", doc["title"], doc=doc, doc_index=_doc_index())


@app.get("/app")
def index():
    if _needs_welcome():
        return redirect("/app/welcome")
    show_tour = bool(g.user) and not g.user["is_guest"] and g.user.get("onboarded") == 2   # once, after the welcome flow
    return _page("home", "home.html", "Dashboard", show_tour=show_tour)


@app.get("/app/welcome")
def page_welcome():
    if not _needs_welcome():
        return redirect("/app")
    return _page("welcome", "welcome.html", "Welcome", tabs=False)


@app.get("/app/add")
def page_add():
    return _page("add", "add.html", "Add expense")


@app.get("/app/insights")
def page_insights():
    return _page("insights", "insights.html", "Insights")


@app.get("/app/expenses")
def page_expenses():
    return _page("expenses", "expenses.html", "Expenses")


@app.get("/app/assistant")
def page_assistant():
    return _page("assistant", "assistant.html", "Assistant")


@app.get("/app/split")
def page_split():
    return _page("split", "split.html", "Split bills")


@app.get("/app/account")
def page_account():
    return _page("account", "account.html", "Account")


@app.get("/app/budgets")
def page_budgets():
    return _page("budgets", "budgets.html", "Plan")


@app.get("/app/import")
def page_import():
    return _page("import", "import.html", "Import statement")


@app.get("/app/report")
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
                    headers={"Content-Disposition": f'attachment; filename="pannex-{month or "all"}.csv"'})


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
    shares = {}
    for key in ("needs_pct", "wants_pct"):           # the user dragged the plan: whole percentages
        if d.get(key) is not None:
            try:
                shares[key] = int(d[key])
            except (TypeError, ValueError):
                return err("Percentages must be whole numbers.")
            if not 0 <= shares[key] <= 100:
                return err("Percentages must be between 0 and 100.")
    if shares.get("needs_pct", 50) + shares.get("wants_pct", 30) > 100:
        return err("Needs and wants can't be more than 100% of your income.")
    limits = None
    if d.get("limits") is not None:                   # category limits the user typed
        if not isinstance(d["limits"], dict):
            return err("Limits must be a list of categories and amounts.")
        known, limits = set(db.user_categories()), {}
        for cat, amt in d["limits"].items():
            if cat not in known:
                return err(f"Unknown category: {cat}")
            try:
                v = float(amt)
            except (TypeError, ValueError):
                return err("Limits must be amounts in rupees.")
            if not math.isfinite(v) or not 0 <= v <= income:
                return err(f"The limit for {cat} must be between ₹0 and your income.")
            limits[cat] = round(v)
    split = ai.split_income(income, shares.get("needs_pct", 50) / 100 if "needs_pct" in shares else None,
                            shares.get("wants_pct", 30) / 100 if "wants_pct" in shares else None, limits)
    if split["needs"] + split["wants"] > income:
        return err("Those limits add up to more than your income.")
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
