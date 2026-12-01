# SPDX-License-Identifier: AGPL-3.0-or-later
"""Writes the Dex configuration of the load test: python -m tutti.loadtest.dex <file>

Two clients: ``tutti`` for the web login (authorization code with PKCE) and ``tutti-app`` for
the API, which gets its tokens through the password grant so Locust needs no browser. All test
users of ``identities`` share one password. The file is JSON, which Dex reads as YAML.

The client secrets come from the environment (``LOADTEST_WEB_SECRET``, ``LOADTEST_APP_SECRET``),
never from the command line; ``loadtest/run.sh`` makes up fresh ones for every run.
"""

import argparse
import json
import os
from pathlib import Path

from tutti.loadtest.identities import DEX_CONNECTOR, PASSWORD_HASH, identities

# Client id of the web login and of the API tokens (OIDC_CLIENT_ID, OIDC_API_AUDIENCE)
WEB_CLIENT = "tutti"
APP_CLIENT = "tutti-app"


def dex_config(
    groups: int,
    members: int,
    issuer: str,
    base_url: str,
    web_secret: str,
    app_secret: str,
) -> dict:
    """Builds the Dex configuration for a run.

    :param groups: Number of groups.
    :param members: Members per group.
    :param issuer: Issuer URL, as the app and Locust reach Dex.
    :param base_url: Address of the app behind the load balancer, for the redirect URI.
    :param web_secret: Secret of the web client.
    :param app_secret: Secret of the API client.
    :return: The configuration as a dict.
    """
    return {
        "issuer": issuer,
        "storage": {"type": "memory"},
        "web": {"http": "0.0.0.0:5556"},
        "logger": {"level": "warn"},
        # The password grant needs a connector that checks the passwords
        "oauth2": {"skipApprovalScreen": True, "passwordConnector": DEX_CONNECTOR},
        "staticClients": [
            {
                "id": WEB_CLIENT,
                "name": "Tutti",
                "secret": web_secret,
                "redirectURIs": [f"{base_url.rstrip('/')}/auth/callback"],
            },
            {"id": APP_CLIENT, "name": "Tutti App", "secret": app_secret},
        ],
        "enablePasswordDB": True,
        "staticPasswords": [
            {
                "email": user.email,
                "username": user.name,
                "userID": user.user_id,
                "hash": PASSWORD_HASH,
            }
            for user in identities(groups, members)
        ],
    }


def main(argv: list[str] | None = None) -> int:
    """Writes the configuration file.

    :param argv: Command line, see ``--help``.
    :return: Exit code.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("file", type=Path, help="where to write the configuration")
    parser.add_argument("--groups", type=int, default=300)
    parser.add_argument("--members", type=int, default=40)
    parser.add_argument("--issuer", default="http://dex:5556/dex")
    parser.add_argument("--base-url", default="http://lb:8080")
    args = parser.parse_args(argv)
    config = dex_config(
        args.groups,
        args.members,
        args.issuer,
        args.base_url,
        os.environ["LOADTEST_WEB_SECRET"],
        os.environ["LOADTEST_APP_SECRET"],
    )
    args.file.write_text(json.dumps(config, indent=1))
    print(f"Dex: {len(config['staticPasswords'])} users in {args.file}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
