# SPDX-License-Identifier: AGPL-3.0-or-later
"""Outgoing email over an external SMTP relay (#547).

Tutti runs no mail server of its own. Every installation names a relay of its choice (its own
Postfix, the mail provider of the club, a sending service) through the ``SMTP_*`` variables in
``tutti.config``. Without ``SMTP_HOST`` email is switched off: ``mail_enabled`` says so and
``send_mail`` raises ``MailNotConfiguredError`` instead of trying, so callers can hide or explain
the feature. Failures of the relay come back as ``MailError`` with a message for people; the
password never appears in it or in the log.

Sending is synchronous and short (``SMTP_TIMEOUT``). Today only the test email of the app admin
(``/admin/general``) and ``python -m tutti.mail`` use it.
"""

import logging
import smtplib
import ssl
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formataddr, getaddresses, make_msgid

from tutti.config import Settings
from tutti.i18n import N_, _

logger = logging.getLogger(__name__)

# Usual port of each kind of connection, used when SMTP_PORT is 0
DEFAULT_PORTS = {"starttls": 587, "ssl": 465, "none": 25}
SECURITY_LABELS = {
    "starttls": "STARTTLS",
    "ssl": "SSL/TLS",
    "none": N_("unverschlüsselt"),
}


class MailError(Exception):
    """Sending failed; the message is meant for people and holds no secret."""


class MailNotConfiguredError(MailError):
    """Email is switched off because SMTP_HOST is empty."""


@dataclass(frozen=True)
class MailStatus:
    """What the general page shows about the relay, without the password.

    :ivar enabled: Whether SMTP_HOST is set.
    :ivar host: Host of the relay.
    :ivar port: Port in use (the default of the security when SMTP_PORT is 0).
    :ivar security: Label of the kind of connection.
    :ivar login: Whether Tutti logs in at the relay.
    :ivar sender: Sender as it appears in the From header.
    :ivar verify_tls: Whether the certificate of the relay is checked.
    :ivar plain_login: Whether the password crosses the network unencrypted (login with
        SMTP_SECURITY=none), which the page warns about.
    """

    enabled: bool
    host: str
    port: int
    security: str
    login: bool
    sender: str
    verify_tls: bool
    plain_login: bool


def mail_enabled(settings: Settings) -> bool:
    """Tells whether this installation sends email.

    :param settings: Settings of the app.
    :return: ``True`` when SMTP_HOST is set.
    """
    return bool(settings.smtp_host.strip())


def smtp_port(settings: Settings) -> int:
    """Port of the relay: SMTP_PORT, or the usual port of SMTP_SECURITY when it is 0.

    :param settings: Settings of the app.
    :return: Port number.
    """
    return settings.smtp_port or DEFAULT_PORTS[settings.smtp_security]


def sender(settings: Settings) -> str:
    """Builds the From header from SMTP_FROM_NAME (or INSTANCE_NAME) and SMTP_FROM_ADDRESS.

    :param settings: Settings of the app.
    :return: Header value such as ``Tutti <noreply@example.org>``.
    """
    name = settings.smtp_from_name.strip() or settings.instance_name
    return formataddr((name, settings.smtp_from_address.strip()))


def mail_status(settings: Settings) -> MailStatus:
    """Summarises the relay settings for the general page of the app admin.

    :param settings: Settings of the app.
    :return: Status without the password.
    """
    enabled = mail_enabled(settings)
    return MailStatus(
        enabled=enabled,
        host=settings.smtp_host.strip(),
        port=smtp_port(settings),
        security=_(SECURITY_LABELS[settings.smtp_security]),
        login=bool(settings.smtp_user),
        sender=sender(settings) if enabled else "",
        verify_tls=settings.smtp_verify_tls,
        plain_login=bool(settings.smtp_user) and settings.smtp_security == "none",
    )


def tls_context(settings: Settings) -> ssl.SSLContext:
    """Builds the TLS context for STARTTLS and SSL, with or without certificate check.

    :param settings: Settings of the app.
    :return: Default context, or one that accepts any certificate when SMTP_VERIFY_TLS is off.
    """
    context = ssl.create_default_context()
    if not settings.smtp_verify_tls:
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
    return context


def build_message(settings: Settings, to: str, subject: str, text: str) -> EmailMessage:
    """Builds a plain text email from the configured sender.

    :param settings: Settings of the app.
    :param to: Address of the recipient.
    :param subject: Subject line.
    :param text: Body as plain text.
    :return: The message, ready to send.
    """
    message = EmailMessage()
    message["From"] = sender(settings)
    message["To"] = to
    message["Subject"] = subject
    domain = settings.smtp_from_address.rpartition("@")[2] or None
    message["Message-ID"] = make_msgid(domain=domain)
    message.set_content(text)
    return message


def connect(settings: Settings) -> smtplib.SMTP:
    """Opens the connection to the relay, encrypted as SMTP_SECURITY says, and logs in.

    :param settings: Settings of the app.
    :return: Open connection; the caller closes it.
    :raises MailError: when the relay offers no STARTTLS or no login, with the step named.
    :raises smtplib.SMTPException: or ``OSError`` when the relay cannot be reached or refuses.
    """
    host, port, timeout = settings.smtp_host.strip(), smtp_port(settings), settings.smtp_timeout
    if settings.smtp_security == "ssl":
        client: smtplib.SMTP = smtplib.SMTP_SSL(
            host, port, timeout=timeout, context=tls_context(settings)
        )
    else:
        client = smtplib.SMTP(host, port, timeout=timeout)
    try:
        client.ehlo()
        if settings.smtp_security == "starttls":
            try:
                client.starttls(context=tls_context(settings))
            except smtplib.SMTPNotSupportedError as error:
                raise MailError(
                    _("Der Relay bietet kein STARTTLS an. SMTP_SECURITY auf ssl oder none stellen.")
                ) from error
            client.ehlo()
        if settings.smtp_user:
            try:
                client.login(settings.smtp_user, settings.smtp_password.get_secret_value())
            except smtplib.SMTPNotSupportedError as error:
                raise MailError(
                    _(
                        "Der Relay bietet keine Anmeldung an. SMTP_USER und SMTP_PASSWORD leer "
                        "lassen oder SMTP_SECURITY prüfen (manche Relays erlauben die Anmeldung "
                        "nur verschlüsselt)."
                    )
                ) from error
    except BaseException:
        client.close()
        raise
    return client


def explain(error: Exception) -> str:
    """Turns an error of smtplib or the network into a sentence without secrets.

    :param error: The error that stopped sending.
    :return: Message for the admin in the language of the request.
    """
    if isinstance(error, smtplib.SMTPAuthenticationError):
        return _("Der Relay hat die Anmeldung abgelehnt. SMTP_USER und SMTP_PASSWORD prüfen.")
    if isinstance(error, smtplib.SMTPNotSupportedError):
        return _(
            "Der Relay unterstützt eine nötige Erweiterung nicht (etwa Umlaute in der Adresse)."
        )
    if isinstance(error, smtplib.SMTPRecipientsRefused):
        return _("Der Relay hat die Empfängeradresse abgelehnt.")
    if isinstance(error, smtplib.SMTPSenderRefused):
        return _("Der Relay hat den Absender abgelehnt. SMTP_FROM_ADDRESS prüfen.")
    if isinstance(error, ssl.SSLCertVerificationError):
        return _(
            "Das Zertifikat des Relays ist nicht gültig. Für ein selbst signiertes Zertifikat "
            "SMTP_VERIFY_TLS=false setzen."
        )
    if isinstance(error, ssl.SSLError):
        return _(
            "Die verschlüsselte Verbindung ist gescheitert. SMTP_SECURITY und SMTP_PORT prüfen."
        )
    if isinstance(error, TimeoutError):
        return _("Der Relay hat nicht rechtzeitig geantwortet (SMTP_TIMEOUT).")
    if isinstance(error, smtplib.SMTPResponseException):
        return _("Der Relay hat mit {code} abgelehnt.").format(code=error.smtp_code)
    if isinstance(error, OSError):
        return _("Der Relay ist nicht erreichbar. SMTP_HOST und SMTP_PORT prüfen.")
    return _("Die E-Mail konnte nicht verschickt werden.")


def single_address(value: str) -> bool:
    """Tells whether a value is exactly one address, without line breaks or a list.

    :param value: Recipient as entered.
    :return: ``True`` for one plain address such as ``kassier@example.org``.
    """
    if any(char in value for char in "\r\n"):
        return False
    addresses = getaddresses([value])
    return len(addresses) == 1 and addresses[0][1] == value.strip() and "@" in addresses[0][1]


def send_mail(settings: Settings, to: str, subject: str, text: str) -> None:
    """Sends a plain text email over the configured relay.

    :param settings: Settings of the app.
    :param to: Address of the recipient.
    :param subject: Subject line.
    :param text: Body as plain text.
    :raises MailNotConfiguredError: when SMTP_HOST is empty.
    :raises MailError: when the relay cannot be reached or refuses the email; the message says
        what to check and holds no secret.
    """
    if not mail_enabled(settings):
        raise MailNotConfiguredError(
            _("Der E-Mail-Versand ist nicht eingerichtet (SMTP_HOST fehlt).")
        )
    if not single_address(to):
        raise MailError(_("Die Empfängeradresse ist ungültig."))
    message = build_message(settings, to, subject, text)
    try:
        client = connect(settings)
        try:
            client.send_message(message)
        finally:
            try:
                client.quit()
            except (smtplib.SMTPException, OSError):
                client.close()
    except (smtplib.SMTPException, OSError) as error:
        # The type and code are enough to find the cause; smtplib never puts the password in them
        logger.warning(
            "Sending email over %s:%s failed: %s",
            settings.smtp_host,
            smtp_port(settings),
            type(error).__name__,
        )
        raise MailError(explain(error)) from error
    logger.info("Sent email over %s:%s", settings.smtp_host, smtp_port(settings))


def send_test_mail(settings: Settings, to: str) -> None:
    """Sends the test email that checks the relay settings.

    :param settings: Settings of the app.
    :param to: Address of the recipient.
    :raises MailNotConfiguredError: when SMTP_HOST is empty.
    :raises MailError: when sending fails.
    """
    status = mail_status(settings)
    login = _("mit Anmeldung") if status.login else _("ohne Anmeldung")
    text = (
        _("Diese Test-E-Mail hat {name} ({url}) verschickt.").format(
            name=settings.instance_name, url=settings.base_url
        )
        + "\n\n"
        + _("Relay: {host}:{port} ({security}, {login})").format(
            host=status.host, port=status.port, security=status.security, login=login
        )
        + "\n"
        + _("Absender: {sender}").format(sender=status.sender)
        + "\n\n"
        + _("Wenn du sie liest, ist der E-Mail-Versand richtig eingerichtet.")
        + "\n"
    )
    subject = _("{name}: Test-E-Mail").format(name=settings.instance_name)
    send_mail(settings, to, subject, text)
