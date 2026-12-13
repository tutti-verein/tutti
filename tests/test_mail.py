# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for outgoing email over an external SMTP relay (#547).

``smtplib`` is replaced by a recording fake, so the tests cover how Tutti talks to a relay in the
three kinds of connection (STARTTLS, SSL/TLS, unencrypted) with and without login, the checks at
start, the messages for failures, the test email of the app admin and the command line. A real
relay is not part of the suite; the PR names the manual check against one.
"""

import smtplib
import ssl
from email.message import EmailMessage

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError
from sqlalchemy.orm import Session

from tests.factories import make_user
from tests.helpers import log_in
from tutti import mail
from tutti.config import Settings
from tutti.mail import MailError, MailNotConfiguredError
from tutti.mail.__main__ import main as mail_cli

PASSWORD = "geheim-relay-passwort"


class FakeSMTP:
    """Records what Tutti does with a connection instead of talking to a relay.

    :cvar instances: Every connection opened during the test, newest last.
    :cvar fail_with: Error raised by the step named in ``fail_at``, if any.
    :cvar fail_at: Name of the method that raises ``fail_with``.
    """

    instances: list["FakeSMTP"] = []
    fail_with: Exception | None = None
    fail_at: str = ""
    implicit_tls = False

    def __init__(self, host: str, port: int, timeout: float, context: ssl.SSLContext | None = None):
        """Opens the fake connection.

        :param host: Host of the relay.
        :param port: Port of the relay.
        :param timeout: Timeout in seconds.
        :param context: TLS context of an SSL connection.
        """
        self.host, self.port, self.timeout, self.context = host, port, timeout, context
        self.steps: list[str] = []
        self.sent: list[EmailMessage] = []
        self.login_args: tuple[str, str] | None = None
        self.starttls_context: ssl.SSLContext | None = None
        self.closed = False
        # A refused connection raises in the constructor, as smtplib does: no object to close
        self.step("connect")
        FakeSMTP.instances.append(self)

    def step(self, name: str) -> None:
        """Notes a step and raises the configured error when it is the failing one.

        :param name: Name of the step.
        :raises Exception: ``fail_with`` when ``name`` equals ``fail_at``.
        """
        self.steps.append(name)
        if FakeSMTP.fail_at == name and FakeSMTP.fail_with is not None:
            raise FakeSMTP.fail_with

    def ehlo(self) -> None:
        """Greets the relay."""
        self.step("ehlo")

    def starttls(self, context: ssl.SSLContext) -> None:
        """Switches to TLS.

        :param context: TLS context.
        """
        self.starttls_context = context
        self.step("starttls")

    def login(self, user: str, password: str) -> None:
        """Logs in.

        :param user: User name.
        :param password: Password.
        """
        self.login_args = (user, password)
        self.step("login")

    def send_message(self, message: EmailMessage) -> None:
        """Takes the message.

        :param message: The email.
        """
        self.sent.append(message)
        self.step("send")

    def quit(self) -> None:
        """Ends the session."""
        self.closed = True
        self.steps.append("quit")

    def close(self) -> None:
        """Drops the connection."""
        self.closed = True


class FakeSMTPSSL(FakeSMTP):
    """Fake of ``smtplib.SMTP_SSL``: the connection is encrypted from the start."""

    implicit_tls = True


@pytest.fixture(autouse=True)
def fake_smtp(monkeypatch: pytest.MonkeyPatch) -> type[FakeSMTP]:
    """Replaces both smtplib connection classes by the recording fake.

    :param monkeypatch: Pytest monkeypatch.
    :return: The fake class, whose ``instances`` lists the connections.
    """
    FakeSMTP.instances = []
    FakeSMTP.fail_with = None
    FakeSMTP.fail_at = ""
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSMTPSSL)
    return FakeSMTP


def relay(settings: Settings, **changes: object) -> Settings:
    """Copies the test settings with a configured relay.

    :param settings: Settings of the test.
    :param changes: SMTP_* values that differ from the default relay.
    :return: The changed settings.
    """
    values: dict[str, object] = {
        "smtp_host": "relay.example.org",
        "smtp_from_address": "noreply@example.org",
    }
    values.update(changes)
    return settings.model_copy(update=values)


def test_starttls_with_login_is_the_default(settings: Settings) -> None:
    """Port 587, STARTTLS before the login, the password reaches only ``login``."""
    custom = relay(settings, smtp_user="tutti", smtp_password=SecretStr(PASSWORD))

    mail.send_mail(custom, "vorstand@example.org", "Betreff", "Hallo")

    connection = FakeSMTP.instances[-1]
    assert not connection.implicit_tls
    assert (connection.host, connection.port, connection.timeout) == ("relay.example.org", 587, 10)
    assert connection.steps == ["connect", "ehlo", "starttls", "ehlo", "login", "send", "quit"]
    assert connection.login_args == ("tutti", PASSWORD)
    assert connection.starttls_context is not None
    assert connection.starttls_context.verify_mode == ssl.CERT_REQUIRED
    message = connection.sent[0]
    assert message["To"] == "vorstand@example.org"
    assert message["Subject"] == "Betreff"
    assert message["From"] == "Tutti <noreply@example.org>"
    assert message["Message-ID"].endswith("@example.org>")


def test_ssl_with_login_uses_implicit_tls(settings: Settings) -> None:
    """SMTP_SECURITY=ssl opens SMTP_SSL on 465 and sends no STARTTLS."""
    custom = relay(
        settings, smtp_security="ssl", smtp_user="tutti", smtp_password=SecretStr(PASSWORD)
    )

    mail.send_mail(custom, "vorstand@example.org", "Betreff", "Hallo")

    connection = FakeSMTP.instances[-1]
    assert connection.implicit_tls
    assert connection.port == 465
    assert connection.context is not None
    assert "starttls" not in connection.steps
    assert "login" in connection.steps


def test_unauthenticated_relay_without_encryption(settings: Settings) -> None:
    """An internal relay: port 25, neither TLS nor login, own port and sender name honoured."""
    custom = relay(settings, smtp_security="none", smtp_from_name="Stadtkapelle Beispielstadt")

    mail.send_mail(custom, "vorstand@example.org", "Betreff", "Hallo")

    connection = FakeSMTP.instances[-1]
    assert connection.port == 25
    assert connection.steps == ["connect", "ehlo", "send", "quit"]
    assert connection.login_args is None
    assert connection.sent[0]["From"] == "Stadtkapelle Beispielstadt <noreply@example.org>"

    mail.send_mail(relay(custom, smtp_port=2525), "vorstand@example.org", "Betreff", "Hallo")
    assert FakeSMTP.instances[-1].port == 2525


def test_self_signed_certificates_need_the_switch(settings: Settings) -> None:
    """SMTP_VERIFY_TLS=false turns the certificate check off, otherwise it stays on."""
    mail.send_mail(relay(settings, smtp_verify_tls=False), "a@example.org", "Betreff", "Hallo")

    context = FakeSMTP.instances[-1].starttls_context
    assert context is not None
    assert context.verify_mode == ssl.CERT_NONE
    assert not context.check_hostname


def test_without_host_email_is_off(settings: Settings) -> None:
    """Without SMTP_HOST nothing is opened and the caller learns why."""
    assert not mail.mail_enabled(settings)
    assert not mail.mail_status(settings).enabled

    with pytest.raises(MailNotConfiguredError):
        mail.send_mail(settings, "a@example.org", "Betreff", "Hallo")
    assert FakeSMTP.instances == []


@pytest.mark.parametrize(
    "address",
    [
        "",
        "kein-at",
        "a@example.org\r\nBcc: b@example.org",
        "a@example.org, b@example.org",
        "Max <a@example.org>",
    ],
)
def test_invalid_recipients_are_refused(settings: Settings, address: str) -> None:
    """Empty addresses and header injection never reach the relay."""
    with pytest.raises(MailError, match="ungültig"):
        mail.send_mail(relay(settings), address, "Betreff", "Hallo")
    assert FakeSMTP.instances == []


@pytest.mark.parametrize(
    ("step", "error", "hint"),
    [
        ("login", smtplib.SMTPAuthenticationError(535, b"bad credentials"), "SMTP_USER"),
        ("starttls", smtplib.SMTPNotSupportedError(), "STARTTLS"),
        ("login", smtplib.SMTPNotSupportedError(), "keine Anmeldung"),
        ("send", smtplib.SMTPNotSupportedError(), "Erweiterung"),
        ("starttls", ssl.SSLCertVerificationError("self-signed"), "SMTP_VERIFY_TLS"),
        ("connect", ConnectionRefusedError(), "nicht erreichbar"),
        ("connect", TimeoutError(), "SMTP_TIMEOUT"),
        ("send", smtplib.SMTPRecipientsRefused({}), "Empfängeradresse"),
        ("send", smtplib.SMTPSenderRefused(553, b"no", "x@example.org"), "SMTP_FROM_ADDRESS"),
    ],
)
def test_failures_explain_without_the_password(
    settings: Settings,
    caplog: pytest.LogCaptureFixture,
    step: str,
    error: Exception,
    hint: str,
) -> None:
    """Each failure says what to check; neither message nor log holds the password."""
    FakeSMTP.fail_at, FakeSMTP.fail_with = step, error
    custom = relay(settings, smtp_user="tutti", smtp_password=SecretStr(PASSWORD))

    with pytest.raises(MailError) as raised:
        mail.send_mail(custom, "a@example.org", "Betreff", "Hallo")

    assert hint in str(raised.value)
    assert PASSWORD not in str(raised.value)
    assert PASSWORD not in caplog.text
    assert all(connection.closed for connection in FakeSMTP.instances)


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"smtp_host": "relay.example.org"}, "SMTP_FROM_ADDRESS"),
        (
            {
                "smtp_host": "relay.example.org",
                "smtp_from_address": "a@example.org",
                "smtp_user": "u",
            },
            "gemeinsam",
        ),
        (
            {
                "smtp_host": "relay.example.org",
                "smtp_from_address": "a@example.org",
                "smtp_password": PASSWORD,
            },
            "gemeinsam",
        ),
        ({"smtp_security": "tls"}, "smtp_security"),
    ],
)
def test_half_configured_relays_stop_the_start(
    settings: Settings, changes: dict[str, object], message: str
) -> None:
    """A relay without sender or with only half of the login fails at start, not at first use."""
    values = settings.model_dump() | changes
    with pytest.raises(ValidationError, match=message):
        Settings(_env_file=None, **values)


def test_status_shows_no_password(settings: Settings) -> None:
    """The status of the general page names relay, port, security and login, never the password."""
    status = mail.mail_status(
        relay(settings, smtp_security="ssl", smtp_user="tutti", smtp_password=SecretStr(PASSWORD))
    )

    assert status.enabled
    assert (status.host, status.port, status.security, status.login) == (
        "relay.example.org",
        465,
        "SSL/TLS",
        True,
    )
    assert PASSWORD not in repr(status)


def as_admin(client: TestClient, settings: Settings, db: Session):
    """Logs the client in as an app admin.

    :param client: Test client.
    :param settings: Settings of the app under test.
    :param db: Database session of the test.
    :return: The admin user.
    """
    user = make_user(db, is_admin=True)
    log_in(client, user, settings)
    return user


def test_general_page_without_relay(client: TestClient, settings: Settings, db_session: Session):
    """Without SMTP_HOST the page explains which variables switch email on and offers no test."""
    as_admin(client, settings, db_session)

    page = client.get("/admin/general").text

    assert "Der E-Mail-Versand ist nicht eingerichtet" in page
    assert "/admin/general/test-mail" not in page


def test_admin_sends_a_test_mail(
    app: FastAPI, client: TestClient, settings: Settings, db_session: Session
) -> None:
    """The general page shows the relay and sends the test email to the admin's address."""
    app.state.settings = relay(settings, smtp_user="tutti", smtp_password=SecretStr(PASSWORD))
    admin = as_admin(client, settings, db_session)

    page = client.get("/admin/general").text
    assert "relay.example.org:587" in page
    assert "STARTTLS" in page
    assert PASSWORD not in page
    assert f'value="{admin.email}"' in page

    response = client.post("/admin/general/test-mail", data={"address": ""}, follow_redirects=False)

    assert response.status_code == 303
    assert FakeSMTP.instances[-1].sent[0]["To"] == admin.email
    assert "Test-E-Mail an" in client.get("/admin/general").text


def test_failed_test_mail_is_shown(
    app: FastAPI, client: TestClient, settings: Settings, db_session: Session
) -> None:
    """A refused login comes back as a message on the page instead of an error page."""
    app.state.settings = relay(settings, smtp_user="tutti", smtp_password=SecretStr(PASSWORD))
    as_admin(client, settings, db_session)
    FakeSMTP.fail_at = "login"
    FakeSMTP.fail_with = smtplib.SMTPAuthenticationError(535, b"bad credentials")

    client.post(
        "/admin/general/test-mail",
        data={"address": "kassier@example.org"},
        follow_redirects=False,
    )

    page = client.get("/admin/general").text
    assert "hat die Anmeldung abgelehnt" in page
    assert PASSWORD not in page


def test_only_app_admins_send_test_mails(
    app: FastAPI, client: TestClient, settings: Settings, db_session: Session
) -> None:
    """A logged-in user without app admin rights is turned away."""
    app.state.settings = relay(settings)
    log_in(client, make_user(db_session), settings)

    response = client.post("/admin/general/test-mail", data={"address": "a@example.org"})

    assert response.status_code == 403
    assert FakeSMTP.instances == []


def test_command_line(
    monkeypatch: pytest.MonkeyPatch, settings: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    """``python -m tutti.mail test`` exits with 2 without relay, 0 when sent and 1 on failure."""
    current = {"settings": settings}
    monkeypatch.setattr("tutti.mail.__main__.get_settings", lambda: current["settings"])

    assert mail_cli(["test", "a@example.org"]) == 2
    assert "nicht eingerichtet" in capsys.readouterr().err

    current["settings"] = relay(settings)
    assert mail_cli(["test", "a@example.org"]) == 0
    assert "verschickt" in capsys.readouterr().out
    assert FakeSMTP.instances[-1].sent[0]["Subject"] == "Tutti: Test-E-Mail"

    FakeSMTP.fail_at, FakeSMTP.fail_with = "connect", ConnectionRefusedError()
    assert mail_cli(["test", "a@example.org"]) == 1
    assert "nicht erreichbar" in capsys.readouterr().err


def test_test_mail_needs_the_csrf_token(
    app: FastAPI, client: TestClient, settings: Settings, db_session: Session
) -> None:
    """Without the CSRF token the form is refused and nothing is sent."""
    app.state.settings = relay(settings)
    as_admin(client, settings, db_session)
    del client.headers["X-CSRF-Token"]

    response = client.post("/admin/general/test-mail", data={"address": "a@example.org"})

    assert response.status_code == 403
    assert FakeSMTP.instances == []


def test_page_warns_about_an_unencrypted_login(
    app: FastAPI, client: TestClient, settings: Settings, db_session: Session
) -> None:
    """A login with SMTP_SECURITY=none sends the password in clear text; the page says so."""
    app.state.settings = relay(
        settings, smtp_security="none", smtp_user="tutti", smtp_password=SecretStr(PASSWORD)
    )
    as_admin(client, settings, db_session)

    assert "Das Passwort geht unverschlüsselt über das Netz" in client.get("/admin/general").text


def test_attachments_are_added_to_the_message(settings: Settings) -> None:
    """A file passed to ``send_mail`` arrives as an attachment with its name and type (#599)."""
    custom = relay(settings)

    mail.send_mail(
        custom,
        "vorstand@example.org",
        "Betreff",
        "Hallo",
        [mail.MailAttachment("protokoll.pdf", b"%PDF-1.4 test", "application/pdf")],
    )

    (message,) = FakeSMTP.instances[-1].sent
    (attachment,) = list(message.iter_attachments())
    assert attachment.get_filename() == "protokoll.pdf"
    assert attachment.get_content_type() == "application/pdf"
    assert attachment.get_content() == b"%PDF-1.4 test"
    assert message.get_body().get_content().strip() == "Hallo"


def test_control_characters_in_the_subject_become_spaces(settings: Settings) -> None:
    """A line break in the subject must not start another header (#599)."""
    message = mail.build_message(
        relay(settings), "a@example.org", "Titel\r\nBcc: x@example.org\x00\tEnde", "Text"
    )

    assert message["Subject"] == "Titel Bcc: x@example.org Ende"
    assert message["Bcc"] is None
    assert mail.build_message(relay(settings), "a@example.org", "Gruss", "T")["Subject"] == "Gruss"
