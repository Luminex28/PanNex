"""Helpers shared by the route modules: error replies, rate limits, input checks."""
import functools
import logging
import math
import os
import re
import time
from datetime import date

from flask import g, jsonify, request

import db

DESKTOP = os.getenv("PANNEX_DESKTOP") == "1"  # set by the Linux desktop app, which runs this server locally


def err(msg, code=400):
    return jsonify({"error": msg}), code


log = logging.getLogger("web")


def _limiter(env_name, default):
    """Rate limit per signed-in user (or client IP) and endpoint, per clock minute, counted in the database
    so every copy of the app shares one count (see db.count_hit)."""
    def deco(fn):
        @functools.wraps(fn)
        def wrapper(*a, **k):
            limit = int(os.getenv(env_name, default))
            who = f"u{g.user['id']}" if getattr(g, "user", None) else (
                request.headers.get("X-Forwarded-For", "").split(",")[0].strip() or request.remote_addr or "?")
            try:
                n = db.count_hit(f"{who}|{request.endpoint}", int(time.time() // 60))
            except Exception:   # never lock everyone out because the counter failed
                log.exception("rate limit check failed")
                n = 0
            if n > limit:
                return err("Too many requests. Please slow down and try again in a minute.", 429)
            return fn(*a, **k)
        return wrapper
    return deco


def reset_rate_limits():
    db.clear_rate_hits()


rate_limited = _limiter("RATE_LIMIT_PER_MIN", 40)   # AI endpoints
auth_limited = _limiter("AUTH_RATE_LIMIT_PER_MIN", 10)  # sign-in / sign-up / guest creation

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
