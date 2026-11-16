"""Outgoing email for password resets.

Configure SMTP with SMTP_HOST (+ SMTP_PORT, SMTP_USER, SMTP_PASSWORD, SMTP_FROM, SMTP_SSL=1 for port 465).
Without SMTP_HOST nothing is sent: the message is written to the server log, which is enough for local use.
Sending runs in a background thread so the response time does not reveal whether an email has an account.
"""
import logging
import os
import smtplib
import threading
from email.message import EmailMessage

log = logging.getLogger("mailer")


def deliver(to, subject, body):
    host = os.getenv("SMTP_HOST")
    if not host:
        log.warning("SMTP not configured; email to %s not sent. Subject: %s\n%s", to, subject, body)
        return False
    msg = EmailMessage()
    msg["From"] = os.getenv("SMTP_FROM") or os.getenv("SMTP_USER") or "BudgetBuddy <no-reply@localhost>"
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
