"""Helpers shared by the route modules: error replies, rate limits, input checks."""
import functools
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
