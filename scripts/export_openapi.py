# SPDX-License-Identifier: AGPL-3.0-or-later
"""Writes the OpenAPI schema of the API to docs/api/openapi-v1.json.

Run it with ``make api-schema`` after changing a route or a response model of the API; a test fails
until the committed file matches the code. The app is built with throw-away settings, no database
or identity provider is contacted.
"""

from tutti.api.schema import SCHEMA_FILE, build_schema, render_schema
from tutti.config import Settings
from tutti.main import create_app


def main() -> None:
    """Builds the app with dummy settings and writes the schema file.

    :return: Nothing; prints the path of the file.
    """
    settings = Settings(
        _env_file=None,
        database_url="postgresql+psycopg://unused/unused",
        secret_key="schema-export",
        data_dir="/tmp/tutti-schema",
        oidc_issuer="http://idp.invalid",
        oidc_client_id="schema",
        oidc_client_secret="schema",
        oidc_api_audience="schema",
    )
    SCHEMA_FILE.parent.mkdir(parents=True, exist_ok=True)
    SCHEMA_FILE.write_text(render_schema(build_schema(create_app(settings))), encoding="utf-8")
    print(f"Wrote {SCHEMA_FILE}")


if __name__ == "__main__":
    main()
