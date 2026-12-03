"""Outgoing email for password resets.

Three ways to send, first one configured wins:
  BREVO_API_KEY  - Brevo's HTTPS API (free 300 emails/day; the sender just needs to be a verified address, e.g. your Gmail)
  RESEND_API_KEY - Resend's HTTPS API (needs a verified domain to email other people)
  SMTP_HOST      - plain SMTP (+ SMTP_PORT, SMTP_USER, SMTP_PASSWORD, SMTP_SSL=1 for port 465)
The HTTPS APIs matter on hosts like Render's free plan, which block outgoing SMTP ports.
MAIL_FROM (or SMTP_FROM) is the sender, e.g. "FinNex <you@gmail.com>".
With none set nothing is sent: the message is written to the server log, which is enough for local use.
Sending runs in a background thread so the response time does not reveal whether an email has an account.
"""
import logging
import os
import smtplib
import threading
from email.message import EmailMessage
from email.utils import parseaddr

import requests

log = logging.getLogger("mailer")


def configured():
    return any(os.getenv(k) for k in ("BREVO_API_KEY", "RESEND_API_KEY", "SMTP_HOST"))


def _sender():
    return os.getenv("MAIL_FROM") or os.getenv("SMTP_FROM") or os.getenv("SMTP_USER") or "FinNex <no-reply@localhost>"


def _via_api(to, subject, body):
    """Send through Brevo or Resend over HTTPS. Returns True/False, or None when neither is configured."""
    name, addr = parseaddr(_sender())
    if os.getenv("BREVO_API_KEY"):
        url, headers = "https://api.brevo.com/v3/smtp/email", {"api-key": os.getenv("BREVO_API_KEY")}
        payload = {"sender": {"name": name or "FinNex", "email": addr}, "to": [{"email": to}], "subject": subject, "textContent": body}
    elif os.getenv("RESEND_API_KEY"):
        url, headers = "https://api.resend.com/emails", {"Authorization": "Bearer " + os.getenv("RESEND_API_KEY")}
        payload = {"from": _sender(), "to": [to], "subject": subject, "text": body}
    else:
        return None
    try:
        r = requests.post(url, json=payload, headers=headers, timeout=15)
        if r.ok:
            return True
        log.error("Email API refused the message to %s: %s %s", to, r.status_code, r.text[:300])
    except requests.RequestException as exc:
        log.error("Could not reach the email API for %s: %s", to, exc)
    return False


def deliver(to, subject, body):
    sent = _via_api(to, subject, body)
    if sent is not None:
        return sent
    host = os.getenv("SMTP_HOST")
    if not host:
        log.warning("SMTP not configured; email to %s not sent. Subject: %s\n%s", to, subject, body)
        return False
    msg = EmailMessage()
    msg["From"] = _sender()
    msg["To"], msg["Subject"] = to, subject
    msg.set_content(body)
    port = int(os.getenv("SMTP_PORT", "587"))
    try:
        if os.getenv("SMTP_SSL") == "1":
            server = smtplib.SMTP_SSL(host, port, timeout=15)
        else:
            server = smtplib.SMTP(host, port, timeout=15)
            server.starttls()
        with server:
            if os.getenv("SMTP_USER"):
                server.login(os.getenv("SMTP_USER"), os.getenv("SMTP_PASSWORD", ""))
            server.send_message(msg)
        return True
    except Exception as exc:
        log.error("Could not send email to %s: %s", to, exc)
        return False


def send(to, subject, body):
    """Fire and forget (synchronous when MAIL_SYNC=1, used by tests)."""
    if os.getenv("MAIL_SYNC") == "1":
        return deliver(to, subject, body)
    threading.Thread(target=deliver, args=(to, subject, body), daemon=True).start()
