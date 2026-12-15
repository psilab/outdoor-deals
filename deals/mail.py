"""Sends the digest over SMTP. The password lives in the macOS Keychain, not in a file."""
from __future__ import annotations

import os
import smtplib
import ssl
import subprocess
from email.message import EmailMessage


class MailError(Exception):
    pass


def configured(cfg: dict) -> bool:
    return bool(cfg.get("to") and cfg.get("username"))


def _password(cfg: dict) -> str:
    from_env = os.environ.get("OUTDOOR_DEALS_SMTP_PASSWORD")
    if from_env:
        return from_env
    result = subprocess.run(
        [
            "/usr/bin/security", "find-generic-password",
            "-s", cfg["keychain_service"], "-a", cfg["username"], "-w",
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise MailError(
            "no SMTP password in the Keychain (service %r, account %r)"
            % (cfg["keychain_service"], cfg["username"])
        )
    return result.stdout.strip()


def send(cfg: dict, subject: str, text: str, html: str) -> None:
    if not configured(cfg):
        raise MailError("email is not configured in settings.json")
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = cfg.get("from") or cfg["username"]
    message["To"] = cfg["to"]
    message.set_content(text)
    message.add_alternative(html, subtype="html")

    password = _password(cfg)
    context = ssl.create_default_context()
    host, port = cfg["smtp_host"], int(cfg["smtp_port"])
    try:
        if port == 465:
            server = smtplib.SMTP_SSL(host, port, context=context, timeout=60)
        else:
            server = smtplib.SMTP(host, port, timeout=60)
            server.starttls(context=context)
        with server:
            server.login(cfg["username"], password)
            server.send_message(message)
    except (smtplib.SMTPException, OSError) as exc:
        raise MailError("%s: %s" % (type(exc).__name__, exc))
