"""The email alert: what it says, and that a long outage does not flood the inbox."""
import ssl

import pytest

import alert

SETTINGS = {
    "SMTP_HOST": "smtp.example.com",
    "SMTP_PORT": "587",
    "SMTP_USER": "user@example.com",
    "SMTP_PASSWORD": "app-password",
    "ALERT_FROM": "server@example.com",
    "ALERT_TO": "student@example.com",
}
HOUR = 60 * 60


class FakeSMTP:
    """Records what would have been sent instead of sending it."""

    sent = []

    def __init__(self, host, port, timeout):
        self.address = (host, port)
        self.secure = self.logged_in = False

    def starttls(self, context=None):
        # Without a checking context, smtplib encrypts but never checks who it is
        # talking to, so anyone in the middle could read the password.
        assert context is not None, "no SSL context: the server's certificate is not checked"
        assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname
        self.secure = True

    def login(self, user, password):
        assert self.secure, "logged in before the connection was encrypted"
        self.logged_in = (user, password)

    def send_message(self, message):
        FakeSMTP.sent.append((self.address, self.logged_in, message))

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture
def mail(monkeypatch, tmp_path):
    for name, value in SETTINGS.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(alert, "BASE", tmp_path)
    monkeypatch.setattr(alert.smtplib, "SMTP", FakeSMTP)
    FakeSMTP.sent = []
    return FakeSMTP.sent


def test_email_names_the_failed_service_and_shows_the_collector_log(mail, tmp_path):
    lines = [f"line {n}" for n in range(1, 31)]
    (tmp_path / "collect.log").write_text("\n".join(lines) + "\n")
    assert alert.send("ed-check.service", now=1_000_000) is True
    [(address, login, message)] = mail
    assert address == ("smtp.example.com", 587)
    assert login == ("user@example.com", "app-password")
    assert message["To"] == "student@example.com"
    assert "ed-check.service failed" in message["Subject"]
    body = message.get_content()
    assert "line 30" in body and "line 11" in body  # the last 20 lines
    assert "line 10\n" not in body
    assert "journalctl -u ed-check.service" in body


def test_works_before_the_collector_has_written_a_log(mail):
    assert alert.send("ed-check.service", now=1_000_000) is True
    assert "no collect.log yet" in mail[0][2].get_content()


def test_at_most_one_email_per_service_every_six_hours(mail):
    assert alert.send("ed-check.service", now=1_000_000) is True
    assert alert.send("ed-check.service", now=1_000_000 + 6 * HOUR - 1) is False
    assert alert.send("ed-backup.service", now=1_000_000 + HOUR) is True  # a different problem still gets through
    assert alert.send("ed-check.service", now=1_000_000 + 6 * HOUR + 1) is True
    assert len(mail) == 3


def test_an_unreadable_stamp_does_not_silence_alerts(mail, tmp_path):
    (tmp_path / "last-alert-ed-check.service").write_text("")  # e.g. left empty by a full disk
    assert alert.send("ed-check.service", now=1_000_000) is True


def test_a_failed_send_is_not_counted_as_sent(mail, monkeypatch):
    def refuse(*args, **kwargs):
        raise OSError("mail server unreachable")

    monkeypatch.setattr(alert.smtplib, "SMTP", refuse)
    with pytest.raises(OSError):
        alert.send("ed-check.service", now=1_000_000)
    monkeypatch.setattr(alert.smtplib, "SMTP", FakeSMTP)
    assert alert.send("ed-check.service", now=1_000_000 + 60) is True  # tried again, not silenced


def test_missing_settings_fail_loudly(mail, monkeypatch):
    monkeypatch.delenv("ALERT_TO")
    with pytest.raises(KeyError, match="ALERT_TO"):
        alert.send("ed-check.service", now=1_000_000)
