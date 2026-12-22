"""Email an alert that a service failed. On the server, systemd runs this
through deploy/ed-alert@.service whenever ed-check or ed-backup fails.

    python alert.py ed-check.service

Sends at most one email per service every 6 hours, so a long outage does not
flood the inbox. Mail settings come from the environment; see
deploy/ed-forecaster.env.example.
"""
import os
import smtplib
import socket
import ssl
import sys
import time
from email.message import EmailMessage
from pathlib import Path

BASE = Path(__file__).resolve().parent / "data"
QUIET_SECONDS = 6 * 60 * 60


def send(unit, now=None):
    """Email that `unit` failed. Returns False if one was sent in the last 6 hours."""
    now = time.time() if now is None else now
    stamp = BASE / f"last-alert-{unit}"  # holds the time of the last email for this unit
    try:
        last = float(stamp.read_text())
    except (OSError, ValueError):  # no stamp yet, or one a full disk left empty
        last = 0
    if now - last < QUIET_SECONDS:
        return False

    log = BASE / "collect.log"
    tail = "\n".join(log.read_text().splitlines()[-20:]) if log.exists() else "(no collect.log yet)"
    message = EmailMessage()
    message["Subject"] = f"ED forecaster: {unit} failed on {socket.gethostname()}"
    message["From"] = os.environ["ALERT_FROM"]
    message["To"] = os.environ["ALERT_TO"]
    message.set_content(
        f"{unit} failed. The last lines of the collector's log:\n\n{tail}\n\n"
        f"For more, on the server run: journalctl -u {unit} -n 50\n"
    )
    port = int(os.environ.get("SMTP_PORT", "587"))
    with smtplib.SMTP(os.environ["SMTP_HOST"], port, timeout=30) as smtp:
        # Encrypt before sending the password, and check the server's certificate:
        # smtplib's default context would encrypt without checking who answers.
        smtp.starttls(context=ssl.create_default_context())
        smtp.login(os.environ["SMTP_USER"], os.environ["SMTP_PASSWORD"])
        smtp.send_message(message)
    BASE.mkdir(exist_ok=True)  # data/ does not exist until the first collection
    stamp.write_text(str(now))  # only once it has really been sent
    return True


if __name__ == "__main__":
    unit = sys.argv[1]
    print("sent" if send(unit) else f"not sent: already emailed about {unit} in the last 6 hours")
