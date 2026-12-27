"""Accounts: sign-up, sign-in, password reset, Continue with Google, the account page's API and profile photos."""
import base64
import hashlib
import os
import re
import secrets
import time
from datetime import datetime, timedelta, timezone

import requests
from flask import Blueprint, Response, g, jsonify, request, session
from werkzeug.security import check_password_hash, generate_password_hash

import db
import mailer
from web import DESKTOP, auth_limited, err

bp = Blueprint("accounts", __name__)
GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID", "").strip()  # optional: "Continue with Google" on the website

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


@bp.post("/api/auth/signup")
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


@bp.post("/api/auth/login")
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


@bp.post("/api/auth/forgot")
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
        mailer.send(email, "Reset your PanNex password",
                    f"Someone asked to reset the password for this PanNex account.\n\n"
                    f"Open this link within {RESET_MINUTES} minutes to choose a new one:\n{base}/app/reset?token={token}\n\n"
                    "If this was not you, ignore this email: your password stays the same.")
    return jsonify({"ok": True, "message": "If that email has an account, we've sent a reset link."})


@bp.post("/api/auth/reset")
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
    db.mark_email_verified(row["user_id"])   # the link arrived in their inbox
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


@bp.post("/api/auth/google")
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
    created = wiped = False
    if u:
        if not u.get("google_sub"):
            # Sign-up never proves the email, so someone could have registered this address first with their own
            # password. Unless the email was already proven (a reset link was used), that password is dropped, which
            # also signs out every other device; the real owner can set a new one from Account.
            wiped = bool(u["password_hash"]) and not u.get("email_verified")
            db.link_google(u["id"], claims["sub"], wipe_password=wiped)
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
    return jsonify({**_public_user(db.get_user(user_id)), "created": created, "password_cleared": wiped}), 201 if created else 200


@bp.post("/api/auth/guest")
@auth_limited
def api_guest():
    """Try the app with sample data, no sign-up. Guest accounts are purged after 7 days."""
    if g.user:
        return jsonify(_public_user(g.user))
    db.purge_old_guests()
    user_id = db.create_user(is_guest=True)
    _start_session(user_id)
    return jsonify(_public_user(db.get_user(user_id))), 201


@bp.post("/api/auth/logout")
def api_logout():
    if g.user and g.user["is_guest"]:
        db.delete_user(g.user["id"])  # nothing else can reach a guest account once the session is gone
    session.clear()
    return jsonify({"ok": True})


@bp.get("/api/me")
def api_me():
    return jsonify({**_public_user(g.user), "expense_count": db.count_expenses(), "custom_category_count": len(db.list_custom_categories())})


@bp.post("/api/me/onboarded")
def api_onboarded():
    """The welcome flow is finished or skipped (then the Dashboard tour is next), or {"step": "tour"}: the tour is done too.
    Either way it never comes back."""
    step = (request.get_json(silent=True) or {}).get("step")
    current = g.user.get("onboarded")
    if step == "tour" or current in (None, 1):
        db.mark_onboarded(g.user["id"], 1)
    else:
        db.mark_onboarded(g.user["id"], 2)
    return jsonify({"ok": True})


@bp.put("/api/me/name")
def api_set_name():
    if g.user["is_guest"]:
        return err("Create an account to set your name.", 403)
    name, e = _clean_name((request.get_json(silent=True) or {}).get("name"))
    if e:
        return err(e)
    db.set_name(g.user["id"], name)
    return jsonify(_public_user(db.get_user(g.user["id"])))


@bp.post("/api/me/password")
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


@bp.delete("/api/me")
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


@bp.put("/api/me/photo")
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


@bp.delete("/api/me/photo")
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


@bp.get("/api/me/photo")
def api_my_photo():
    return _photo_response(g.user["id"])


@bp.get("/api/split/groups/<int:gid>/members/<int:mid>/photo")
def api_member_photo(gid, mid):
    """Photos are visible only to people who share a household (split group) with that person."""
    return _photo_response(db.split_member_account(gid, mid))
