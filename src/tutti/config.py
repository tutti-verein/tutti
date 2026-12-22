# SPDX-License-Identifier: AGPL-3.0-or-later
"""Configuration of the app, read from the environment or a local .env file.

Every value that depends on the installation comes from here; the defaults are neutral, the
required values have none. `create_app` takes a `Settings` object, so tests build their own.
"""

from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from tutti.auth.providers import (
    GRAPH_PHOTO_SCOPE,
    ProviderName,
    check_api,
    check_api_issuer,
    check_issuer,
    check_scopes,
    preset_for,
)
from tutti.mcp_setup import ASSISTANTS_BY_KEY


class Settings(BaseSettings):
    """All settings of the app; field names map to environment variables in upper case."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    base_url: str = "http://localhost:8000"
    database_url: str
    secret_key: SecretStr
    # Former SECRET_KEY during a rotation: sessions signed with it stay valid and are re-signed
    # with SECRET_KEY on the next response. Remove it once the sessions have moved over.
    secret_key_previous: SecretStr = SecretStr("")
    # Key for all sensitive data stored encrypted (today the IBANs of the member records, #719;
    # one key for every module). Fernet key, generate with `python -m tutti.data_crypto new`.
    # Empty: Tutti runs, only the encrypted data (e.g. bank data) stay locked. For a rotation the
    # former key goes to DATA_ENCRYPTION_KEY_PREVIOUS and `python -m tutti.data_crypto rekey`
    # encrypts everything with the new one.
    data_encryption_key: SecretStr = SecretStr("")
    data_encryption_key_previous: SecretStr = SecretStr("")
    data_dir: Path
    # Where uploaded files live: "local" (default) below DATA_DIR, or "s3" in an S3-compatible
    # bucket that several instances share. DATA_DIR then only holds staging and caches.
    storage_backend: Literal["local", "s3"] = "local"
    s3_bucket: str = ""
    # Key prefix inside the bucket, e.g. "tutti" to share a bucket with other data
    s3_prefix: str = ""
    # Address of a self-hosted store (MinIO, Garage); empty uses AWS
    s3_endpoint_url: str = ""
    s3_region: str = ""
    # Path-style addresses (endpoint/bucket/key), needed by most self-hosted stores
    s3_path_style: bool = True
    # Empty keys fall back to the AWS_* variables or the role of the machine. The secret belongs
    # in .env.local.
    s3_access_key_id: str = ""
    s3_secret_access_key: SecretStr = SecretStr("")

    # Provider of this installation: pocketid (default), authentik, authelia, entra or generic.
    # The preset fills OIDC_SCOPES and OIDC_GROUPS_CLAIM when they are empty and checks the issuer
    # at start.
    oidc_provider: ProviderName = "pocketid"
    oidc_issuer: str
    oidc_client_id: str
    oidc_client_secret: SecretStr
    # Scopes of the web login, separated by spaces or commas; empty takes the preset
    oidc_scopes: Annotated[list[str], NoDecode] = []
    # Claim with the groups or roles of the user, e.g. "roles" for app roles; empty takes the
    # preset. A missing claim counts as no group.
    oidc_groups_claim: str = ""
    oidc_admin_groups: Annotated[list[str], NoDecode] = []
    # Comma-separated groups of which a user needs at least one to log in at all; empty lets in
    # everybody the provider lets through. OIDC_ADMIN_GROUPS always count, so no admin is locked
    # out. Checked before the user is created.
    oidc_required_groups: Annotated[list[str], NoDecode] = []
    # Without an "email" claim, take the address from "preferred_username", else "upn", when it
    # looks like an address (#612). Off by default: only right when the login name (UPN) is the
    # real mail address, as often with Entra ID.
    oidc_email_from_username: bool = False
    # Audience (``aud``) the access tokens of the native app must carry to use /api/v1. Empty
    # switches the API off, its routes then answer 404.
    oidc_api_audience: str = ""
    # Client id of the native app at the IdP, published by GET /api/v1/server so the app can log
    # in to any installation. Empty publishes OIDC_API_AUDIENCE, which PocketID sets to the id.
    oidc_api_client_id: str = ""
    # Issuer of the native app's access tokens, when it differs from OIDC_ISSUER: Authentik names
    # one issuer per application, and the native app is an application of its own. Empty takes
    # OIDC_ISSUER.
    oidc_api_issuer: str = ""
    # Scopes the native app asks for, published by GET /api/v1/server; empty takes OIDC_SCOPES.
    # Entra needs the scope of the exposed API here, e.g. api://<client-id>/access_as_user.
    oidc_api_scopes: Annotated[list[str], NoDecode] = []
    # MCP server (#457): audience (``aud``) of the access tokens it accepts. Different from
    # OIDC_API_AUDIENCE, so a token of the native app does not work there and the other way
    # round. Only the MCP container needs it; without it the MCP server does not start.
    mcp_oidc_audience: str = ""
    # Issuer of these tokens when it differs from OIDC_ISSUER (Authentik: an application of its
    # own), with the same checks as OIDC_API_ISSUER. Empty takes OIDC_ISSUER.
    mcp_oidc_issuer: str = ""
    # Scopes an assistant asks for, published as scopes_supported of the MCP server; empty takes
    # OIDC_SCOPES. Entra needs the scope of the exposed API, e.g. api://<client-id>/mcp
    mcp_oidc_scopes: Annotated[list[str], NoDecode] = []
    # Public address of the MCP endpoint, named as resource in its metadata; empty takes
    # BASE_URL with /mcp. Behind a gateway that hands the metadata on, the gateway's address
    mcp_public_url: str = ""
    # Client id of the public OAuth client members enter in their assistant (#456; PocketID: the
    # client "Tutti MCP", Entra ID: its application id). Read by the app: set, the profile page
    # shows how to connect an assistant, and GET /api/v1/server names it. No secret.
    mcp_oidc_client_id: str = ""
    # Address of Tutti's MCP server in an MCP gateway (e.g. LiteLLM) that members connect their
    # assistant to instead of the server itself (#456). Set, the profile page shows it instead of
    # MCP_PUBLIC_URL and no client id, the gateway holds the client
    mcp_gateway_url: str = ""
    # Assistants whose callback addresses are registered at the provider, comma-separated keys of
    # mcp_setup.ASSISTANTS (e.g. "claude"); the profile page names them with their icon
    mcp_assistants: Annotated[list[str], NoDecode] = []
    # Name of the installation the native app shows in its server list
    instance_name: str = "Tutti"
    # Language of the interface and API texts when neither the user menu nor the browser names a
    # supported one (#559): de (default) or en
    default_language: Literal["de", "en"] = "de"
    # Fetch the profile picture (claim "picture") of the IdP at login and serve it itself. Off keeps
    # the initials and deletes stored pictures at the next login.
    oidc_fetch_picture: bool = True
    # Only with OIDC_PROVIDER=entra and OIDC_FETCH_PICTURE (#611): the web login asks for the
    # delegated Graph permission User.Read as well, and the server fetches the photo of the member
    # from Microsoft Graph with the access token of that login. The permission needs admin consent
    # before the update: without it Entra shows a consent page, or fails the login when user consent
    # is blocked in the tenant. An OIDC_SCOPES set by the operator wins and is used as given.
    oidc_graph_photo: bool = True
    # Members may upload their own profile picture on the profile page and over the API (#611).
    # Off: uploading answers 404 and the page has no controls, pictures already uploaded stay and
    # can still be removed. For clubs that want only the pictures of the identity provider.
    profile_picture_upload: bool = True
    # Without a usable picture from the IdP (none, or a claim on another host like the Graph
    # photo of Entra, #610), fetch the Gravatar of the email address on the server side. Off by
    # default: Gravatar learns the hash of the address at every login.
    gravatar_fallback: bool = False

    # Outgoing email over an external SMTP relay (#547), see tutti.mail. Empty SMTP_HOST switches
    # email off. SMTP_PORT 0 takes the usual port of SMTP_SECURITY (587, 465 or 25).
    smtp_host: str = ""
    smtp_port: int = Field(default=0, ge=0, le=65535)
    # starttls (default), ssl (implicit TLS, "SMTPS") or none (internal relay without encryption)
    smtp_security: Literal["starttls", "ssl", "none"] = "starttls"
    # Both empty sends without logging in, e.g. to a relay in the internal network. The password
    # belongs in .env.local.
    smtp_user: str = ""
    smtp_password: SecretStr = SecretStr("")
    # Sender of every email; required as soon as SMTP_HOST is set
    smtp_from_address: str = ""
    # Display name of the sender; empty takes INSTANCE_NAME
    smtp_from_name: str = ""
    smtp_timeout: int = Field(default=10, ge=1, le=300)
    # False accepts any certificate of the relay (self-signed in a home lab). Only on a trusted
    # network: the connection is then encrypted but not authenticated.
    smtp_verify_tls: bool = True

    # Accent of the interface from the fixed palette (tutti.palette), e.g. petrol or blue.
    # Unknown keys fall back to petrol.
    accent: str = "petrol"

    max_upload_mb: int = 100
    # Personal calendar subscription with a secret link (#604): false hides the page and answers
    # 404 on the feed and its API, the links stay stored and work again when switched back on
    calendar_feeds_enabled: bool = True
    # Counters of the quotas (storage, members, groups, import pages) always run, the limits of
    # the quota profiles only apply with this switch (see tutti.quotas)
    quotas_enabled: bool = False
    # Prometheus metrics at /metrics, for the internal network only (see docs/metriken-und-logs.md)
    metrics_enabled: bool = False
    # When set, /metrics needs "Authorization: Bearer <token>"
    metrics_token: SecretStr = SecretStr("")
    # "json" writes the logs of the app as one JSON object per line with the request id
    log_format: str = "text"
    # False drops the client address from the access log of uvicorn ("-" instead), e.g. for a
    # demo that must not store personal data; rate limits still see the address
    access_log_client_ips: bool = True
    # Optional Valkey (valkey:// or redis:// URL) that several instances share for rate limits and
    # caches. Empty, or while Valkey is down, everything stays in the memory of the process.
    valkey_url: str = ""
    # Password of Valkey, kept out of the URL so the URL can stay in .env; belongs in .env.local
    valkey_password: SecretStr = SecretStr("")
    # Put in front of every key, keeps several installations on one Valkey apart
    valkey_prefix: str = "tutti:"
    # Rate limits for login, uploads and the API (see tutti.ratelimit)
    rate_limits_enabled: bool = True
    # Overrides of single limits, e.g. "login=10/60,api=1200/60" (hits per seconds)
    rate_limits: str = ""
    # Recompute the quota counters at start and every night; switch off in tests
    quota_reconcile: bool = True
    # The import assistant processes its jobs on a thread of the app process. Switch it off to run
    # the worker as a process of its own (python -m tutti.worker, same image) or in tests.
    import_worker: bool = True
    # Jobs one worker process (or the web process with IMPORT_WORKER) runs at once
    import_worker_threads: int = 1
    # Seconds the worker waits when the queue is empty
    import_poll_seconds: float = 2.0
    # Seconds a stopping worker (SIGTERM, app shutdown) lets the jobs in progress finish; it takes
    # no new one meanwhile. Below the 30 s grace period Kubernetes gives by default; the Compose
    # services allow 30 s too (stop_grace_period). Raise both together for long imports
    import_stop_timeout_seconds: float = 25.0
    # Jobs one group may have running at once across all workers; 0 (default) means no limit.
    # The queue serves the groups in turn either way.
    import_max_running_per_group: int = 0
    # Days after which a finished or failed import nobody confirmed is deleted with its PDF by the
    # nightly run; 0 keeps such imports until someone deletes them by hand
    import_retention_days: int = Field(default=30, ge=0)
    # Optional vision fallback of the import assistant: an OpenAI-compatible chat endpoint (base
    # URL, e.g. https://host/v1) that judges header crops of pages the text recognition could not
    # assign. Empty (the default) keeps everything on the server. The key belongs in .env.local.
    import_vision_endpoint: str = ""
    import_vision_model: str = ""
    import_vision_api_key: SecretStr = SecretStr("")
    import_vision_timeout_seconds: float = 30.0
    # Source code link (AGPL) in the "Was ist neu" dialog and on the general page of the app
    # administration, also the base of the changelog links. The published image sets it from
    # its build argument SOURCE; without a value the links are left out.
    source_url: str = ""
    # Store pages of the native app, shown on the profile page and the setup page /app. Only
    # https addresses, a wrong value stops the start; empty leaves the link out
    app_store_url: str = ""
    play_store_url: str = ""
    # Demo installation for the review of the native apps and for trying Tutti out (tutti.demo):
    # anybody can sign in as one of the demo users without the IdP, on the web at /demo and in the
    # app with POST /api/v1/demo/token. Everything is deleted and seeded again every day. Never
    # switch it on for an installation with real data.
    demo_mode: bool = False
    # Hour of the day (time zone of the container, TZ) at which the demo data is reset
    demo_reset_hour: int = Field(default=3, ge=0, le=23)
    # Largest upload in the demo, below MAX_UPLOAD_MB, so the demo cannot fill the server
    demo_max_upload_mb: int = Field(default=5, ge=1)
    # Storage of one account in the demo, also without QUOTAS_ENABLED
    demo_storage_mb: int = Field(default=100, ge=1)

    @field_validator("app_store_url", "play_store_url")
    @classmethod
    def check_store_url(cls, value: str) -> str:
        """Accepts only https addresses for the store links, they land in a public page.

        :param value: Address from the environment.
        :return: The address without surrounding spaces, or empty.
        :raises ValueError: for any other scheme, such as ``http:`` or ``javascript:``.
        """
        value = value.strip()
        if value and not value.startswith("https://"):
            raise ValueError("Store-Links müssen mit https:// beginnen")
        return value

    @model_validator(mode="after")
    def check_smtp(self) -> "Settings":
        """Stops the start when the SMTP relay is only half configured (#547).

        A relay without sender address, or a user without password (and the other way round),
        would only fail at the first email; the start is the place to notice it.

        :return: The settings, unchanged.
        :raises ValueError: when SMTP_HOST is set without SMTP_FROM_ADDRESS, or exactly one of
            SMTP_USER and SMTP_PASSWORD is set.
        """
        if not self.smtp_host.strip():
            return self
        if "@" not in self.smtp_from_address:
            raise ValueError(
                "SMTP_HOST ist gesetzt, SMTP_FROM_ADDRESS fehlt oder ist keine Adresse"
            )
        if bool(self.smtp_user.strip()) != bool(self.smtp_password.get_secret_value()):
            raise ValueError(
                "SMTP_USER und SMTP_PASSWORD nur gemeinsam setzen (oder beide leer lassen)"
            )
        return self

    @field_validator(
        "oidc_admin_groups",
        "oidc_required_groups",
        mode="before",
    )
    @classmethod
    def split_lists(cls, value: str | list[str]) -> list[str]:
        """Reads OIDC_ADMIN_GROUPS and OIDC_REQUIRED_GROUPS as comma-separated lists.

        :param value: raw value from the environment, or a list when built in code
        :return: entries without surrounding spaces and without empty entries
        """
        if isinstance(value, list):
            return value
        return [group.strip() for group in value.split(",") if group.strip()]

    @field_validator("oidc_scopes", "oidc_api_scopes", "mcp_oidc_scopes", mode="before")
    @classmethod
    def split_scopes(cls, value: str | list[str]) -> list[str]:
        """Reads a list of scopes separated by spaces or commas, as OAuth writes them.

        :param value: raw value from the environment, or a list when built in code
        :return: scopes in their order, without empty entries
        """
        if isinstance(value, list):
            return value
        return value.replace(",", " ").split()

    @field_validator("mcp_assistants", mode="before")
    @classmethod
    def split_assistants(cls, value: str | list[str]) -> list[str]:
        """Reads MCP_ASSISTANTS as a comma-separated list of known assistant keys.

        :param value: raw value from the environment, or a list when built in code
        :return: keys in lower case, in their order, without empty entries and duplicates
        :raises ValueError: for a key ``mcp_setup.ASSISTANTS`` does not know, so a typo fails
            the start instead of silently hiding an assistant
        """
        entries = value if isinstance(value, list) else value.split(",")
        keys = list(dict.fromkeys(entry.strip().lower() for entry in entries if entry.strip()))
        unknown = [key for key in keys if key not in ASSISTANTS_BY_KEY]
        if unknown:
            raise ValueError(
                f"MCP_ASSISTANTS kennt {', '.join(unknown)} nicht, "
                f"möglich sind {', '.join(ASSISTANTS_BY_KEY)}"
            )
        return keys

    @model_validator(mode="after")
    def apply_demo_upload_limit(self) -> "Settings":
        """Lowers the upload limit in the demo, so every upload route uses the smaller one.

        :return: the settings, with ``max_upload_mb`` at most ``demo_max_upload_mb`` in the demo
        """
        if self.demo_mode:
            self.max_upload_mb = min(self.max_upload_mb, self.demo_max_upload_mb)
        return self

    @model_validator(mode="after")
    def apply_provider(self) -> "Settings":
        """Fills the provider defaults and refuses a setup that would open or break the login.

        :return: the settings with scopes, groups claim and API scopes filled in
        :raises ValueError: when the issuer or the API setup does not fit the provider
        """
        check_issuer(self.oidc_provider, self.oidc_issuer)
        check_api_issuer(self.oidc_provider, self.oidc_issuer, self.oidc_api_issuer)
        check_scopes(self.oidc_provider, self.oidc_scopes)
        check_api(self.oidc_provider, self.oidc_api_audience, self.oidc_api_scopes)
        preset = preset_for(self.oidc_provider)
        scopes_defaulted = not self.oidc_scopes
        if scopes_defaulted:
            self.oidc_scopes = list(preset.scopes)
        self.oidc_groups_claim = self.oidc_groups_claim.strip() or preset.groups_claim
        if not self.oidc_api_scopes:
            self.oidc_api_scopes = list(self.oidc_scopes)
        if scopes_defaulted and self.graph_photo_enabled:
            # Only the web login needs it, so after the copy for the API scopes (#611)
            self.oidc_scopes.append(GRAPH_PHOTO_SCOPE)
        return self

    @property
    def graph_photo_enabled(self) -> bool:
        """Tells whether the Entra photo is fetched from Microsoft Graph at login (#611).

        :return: True with ``OIDC_PROVIDER=entra``, ``OIDC_GRAPH_PHOTO`` and ``OIDC_FETCH_PICTURE``
        """
        return self.oidc_provider == "entra" and self.oidc_graph_photo and self.oidc_fetch_picture

    @property
    def api_userinfo(self) -> bool:
        """Tells whether the userinfo endpoint may complete the claims of an API token.

        :return: False for providers whose userinfo endpoint refuses tokens of other APIs
        """
        return preset_for(self.oidc_provider).api_userinfo

    @property
    def subject_claim(self) -> str:
        """Names the claim that identifies a user, the same in web login and API tokens.

        :return: "oid" for Entra, whose "sub" differs per application, otherwise "sub"
        """
        return preset_for(self.oidc_provider).subject_claim

    @property
    def api_issuer(self) -> str:
        """Names the issuer of the access tokens the native app sends.

        :return: OIDC_API_ISSUER, or OIDC_ISSUER when it is empty
        """
        return self.oidc_api_issuer or self.oidc_issuer

    @property
    def uses_https(self) -> bool:
        """Tells whether the app is served over HTTPS, so cookies can be marked Secure.

        :return: True if BASE_URL starts with https://
        """
        return self.base_url.startswith("https://")


@lru_cache
def get_settings() -> Settings:
    """Reads the settings once and reuses them.

    :return: the settings of this process
    :raises pydantic.ValidationError: if a required value is missing or invalid
    """
    return Settings()
