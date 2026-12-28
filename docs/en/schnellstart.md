# Quick start

This page gets Tutti running on your own server with Docker Compose: just the app and its database. A reverse proxy with HTTPS and a sign-in provider (OIDC) already exist, and Tutti attaches to both. Everything else (Valkey, MCP server, multiple instances) can be added later, see [Architecture and optional components](komponenten.md).

## Requirements

- A server (amd64 or arm64) with Docker and Docker Compose 2.24 or later.
- An address for Tutti, for example `https://noten.example.org`, and a reverse proxy that has a certificate for it (Caddy, Traefik, nginx, or similar).
- A sign-in provider: PocketID, Microsoft Entra ID, Authentik, or Authelia. Tutti does not store passwords.
- `openssl` for the secrets.

## 1. Create the client at the provider

Create a client `Tutti` at the provider, as described in [Setting up sign-in](anmeldung.md) for your provider:

- Redirect URI `https://noten.example.org/auth/callback`, logout URL `https://noten.example.org/auth/logged-out`
- PKCE on, generate a client secret
- create an admin group (an app role in Entra), for example `tutti-admins`, and add yourself to it

Write down: issuer (`OIDC_ISSUER`), client ID, and client secret.

## 2. Directory and Compose file

```bash
mkdir -p /opt/tutti/data /opt/tutti/db
cd /opt/tutti
# The app runs as PUID:PGID from the .env (step 3) and must be able to write to data/;
# if you use other values there, enter the same ones here
chown 1000:1000 data
```

Next to it, a `compose.yaml` with this content:

```yaml
# Tutti with PostgreSQL. The reverse proxy and the sign-in provider are already running.
services:
  db:
    # pgautoupgrade upgrades the database to a new major on start; the variant (-alpine) stays
    image: pgautoupgrade/pgautoupgrade:${POSTGRES_VERSION:-19-alpine}
    restart: unless-stopped
    environment:
      POSTGRES_DB: tutti
      POSTGRES_USER: tutti
      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD:?POSTGRES_PASSWORD fehlt}
    volumes:
      - ./db:/var/lib/postgresql
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U tutti -d tutti"]
      interval: 10s
      timeout: 5s
      retries: 5
    networks:
      - tutti

  tutti:
    # For updates, pin a fixed version, for example TUTTI_VERSION=2026.12.2,
    # or v1 for every update without a breaking change (Backup and updates, "Updates")
    image: ghcr.io/tutti-verein/tutti:${TUTTI_VERSION:-latest}
    restart: unless-stopped
    # Time for running imports to finish before Docker kills the app (default 10 s)
    stop_grace_period: 30s
    # Owner of ./data
    user: "${PUID:-1000}:${PGID:-1000}"
    depends_on:
      db:
        condition: service_healthy
    environment:
      TZ: ${TZ:-Europe/Berlin}
      BASE_URL: ${BASE_URL:?BASE_URL fehlt}
      DATABASE_URL: postgresql+psycopg://tutti:${POSTGRES_PASSWORD}@db:5432/tutti
      SECRET_KEY: ${SECRET_KEY:?SECRET_KEY fehlt}
      OIDC_PROVIDER: ${OIDC_PROVIDER:-pocketid}
      OIDC_ISSUER: ${OIDC_ISSUER:?OIDC_ISSUER fehlt}
      OIDC_CLIENT_ID: ${OIDC_CLIENT_ID:?OIDC_CLIENT_ID fehlt}
      OIDC_CLIENT_SECRET: ${OIDC_CLIENT_SECRET:?OIDC_CLIENT_SECRET fehlt}
      OIDC_ADMIN_GROUPS: ${OIDC_ADMIN_GROUPS:-tutti-admins}
      MAX_UPLOAD_MB: ${MAX_UPLOAD_MB:-100}
    volumes:
      - ./data:/data
    ports:
      # Only for the reverse proxy on the same server, not reachable from outside
      - "127.0.0.1:8000:8000"
    networks:
      - tutti

networks:
  tutti:
```

Migrations run by themselves when the app starts. Without Valkey, the app keeps rate limits and caches in its own memory, which is enough for a single instance.

## 3. Settings and secrets

Values that are not secret go into the `.env`:

```
BASE_URL=https://noten.example.org
TZ=Europe/Berlin
PUID=1000
PGID=1000
OIDC_PROVIDER=pocketid
OIDC_ISSUER=https://id.example.org
OIDC_CLIENT_ID=<client-id>
OIDC_ADMIN_GROUPS=tutti-admins
```

`OIDC_PROVIDER` is `pocketid`, `entra`, `authentik`, `authelia`, or `generic`. The form of `OIDC_ISSUER` for each provider is described in [Setting up sign-in](anmeldung.md). `BASE_URL` is the public address with `https://`, which also appears in QR codes and links.

The secrets go into a separate `.env.local` that only its owner may read:

```bash
(
  umask 077
  printf 'SECRET_KEY=%s\nPOSTGRES_PASSWORD=%s\n' "$(openssl rand -hex 32)" "$(openssl rand -hex 24)" > .env.local
  # Ask for the client secret from step 1 without it ending up in the shell history
  read -rs -p "Client secret: " secret && printf 'OIDC_CLIENT_SECRET=%s\n' "$secret" >> .env.local
)
```

The originals of the secrets also belong in a password manager. How to change them later is described in [Rotate secrets](betrieb.md#rotate-secrets).

## 4. Start

```bash
# Otherwise Compose reads only the .env; set this again in every new shell
export COMPOSE_ENV_FILES=.env,.env.local
docker compose up -d
docker compose logs -f tutti
```

With identical names, the second file wins. Without `COMPOSE_ENV_FILES`, every `docker compose` command aborts because the secrets are missing. If you prefer not to set the variable, pass `--env-file .env --env-file .env.local` with every command. After a few seconds the log reports that the server is running on port `8000`, and `docker compose ps` shows the app as `healthy`. If a required value is missing, `docker compose` aborts with the name of the variable; if a value does not match the provider, the app's log names the variable.

## 5. Reverse proxy

The proxy serves `https://noten.example.org` and forwards all paths to `127.0.0.1:8000`. The following applies:

- It sets `X-Forwarded-Proto`, otherwise the app considers the connection unencrypted, and it replaces `X-Forwarded-For` with the client's address. If it only appends, a client can claim a foreign address and bypass the per-address limits. Caddy and Traefik do both on their own.
- It lets uploads through up to `MAX_UPLOAD_MB` (default 100 MB), with nginx via `client_max_body_size`. The import of an account needs more, see [Backup and updates](sicherung-und-updates.md).
- No additional login in front: Tutti signs users in itself through the provider, and public setlist links under `/s/…` as well as the apps' API must be reachable without it.

Caddy:

```
noten.example.org {
    reverse_proxy 127.0.0.1:8000
}
```

nginx (in the `server` block for `noten.example.org` with TLS):

```
client_max_body_size 100m;
location / {
    proxy_pass http://127.0.0.1:8000;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_set_header X-Forwarded-For $remote_addr;
}
```

If the proxy itself runs in Docker, `ports:` is dropped. Instead, the `tutti` service additionally joins the proxy's network (included as `external: true`), and the proxy reaches it as `tutti:8000`. The database stays only in the `tutti` network. `FORWARDED_ALLOW_IPS` (default `*`) trusts the forwarding headers of any sender. With `ports:` on `127.0.0.1`, only programs on the server can reach the port, which is sufficient. In the proxy's network, all other containers in it can reach it as well. In that case, give the network a fixed subnet, give the proxy a fixed address in it, and enter that address as `FORWARDED_ALLOW_IPS` under `environment:` of the `tutti` service ([Configuration](konfiguration.md)).

## 6. Check and first sign-in

```bash
curl -s https://noten.example.org/health
```

responds with `{"status": "ok"}`. Then open `https://noten.example.org` in a browser and sign in with an account from the admin group. As app admin, create the first group under *Administration*, for example "Stadtkapelle Beispielstadt". Whoever creates it becomes its Music librarian. Other people sign in through the provider, and after their first sign-in the Board or an app admin adds them under *Administration → Members* (see [Roles and permissions](rollen-und-rechte.md)).

## What next

- **Back up:** the database with `pg_dump` and the `data/` directory, see [Backup and updates](sicherung-und-updates.md).
- **Pin Postgres:** If `POSTGRES_VERSION` is not in `.env`, a release with a new default raises the Postgres major unnoticed on the next `docker compose up`. Therefore enter `POSTGRES_VERSION=19-alpine` (the version that is running) in `.env` and do major updates only as described in [Backup and updates](sicherung-und-updates.md#postgres).
- **Updates:** set `TUTTI_VERSION` to the new release, then with `COMPOSE_ENV_FILES` set run `docker compose pull` and `docker compose up -d`. The changes of each release are on the release's page.
- **Apps for iOS and Android:** need `OIDC_API_AUDIENCE` and a client for the app, see [Signing in to the API](api-anmelden.md).
- **AI assistants:** the optional [MCP server](mcp.md).
- **More than one instance, Valkey, metrics:** [Architecture and optional components](komponenten.md) and [Operation with Docker](betrieb.md). The [compose.yaml](../../compose.yaml) in the repository shows all services and variables.
