# SPDX-License-Identifier: AGPL-3.0-or-later
"""Command line of the email relay: ``python -m tutti.mail test <address>`` (#547).

Lets an operator check the ``SMTP_*`` settings from the container without logging in, e.g.
``docker compose exec tutti python -m tutti.mail test admin@example.org``. The exit code says
whether it worked: 0 sent, 1 sending failed, 2 email is not configured or the call was wrong.
"""

import argparse
import sys

from tutti.config import get_settings
from tutti.mail import MailError, MailNotConfiguredError, mail_status, send_test_mail


def main(argv: list[str] | None = None) -> int:
    """Runs the command named on the command line.

    :param argv: Arguments without the program name; ``None`` reads ``sys.argv``.
    :return: Exit code (0 sent, 1 failed, 2 not configured).
    """
    parser = argparse.ArgumentParser(
        prog="python -m tutti.mail", description="E-Mail-Versand von Tutti prüfen"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    test = commands.add_parser("test", help="Test-E-Mail an eine Adresse schicken")
    test.add_argument("address", help="Empfängeradresse")
    arguments = parser.parse_args(argv)

    settings = get_settings()
    status = mail_status(settings)
    try:
        send_test_mail(settings, arguments.address)
    except MailNotConfiguredError as error:
        print(error, file=sys.stderr)
        return 2
    except MailError as error:
        print(f"Fehlgeschlagen: {error}", file=sys.stderr)
        return 1
    print(f"Test-E-Mail an {arguments.address} über {status.host}:{status.port} verschickt.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
