# Architecture and optional components

This page shows at a glance what Tutti needs to run and what can be added when needed. It is an overview with examples; the details are on the linked pages. In all examples, secrets belong in `.env.local`, never in the `.env`.

## Required

- **App** (the `tutti` service of [compose.yaml](../../compose.yaml)): the application itself, one container in the `tutti` image. See [Operation with Docker](betrieb.md).
- **PostgreSQL** (the `db` service, pgautoupgrade image): stores all data except the files. See [Operation with Docker](betrieb.md) and [Backup and updates](sicherung-und-updates.md).
- **OIDC provider** (PocketID, Authentik, Authelia, or Microsoft Entra ID): Tutti does not store passwords. See [Setting up sign-in](anmeldung.md).
- **Reverse proxy with HTTPS**: The Compose file does not publish a port; the proxy serves the app under `BASE_URL`. See [Operation with Docker](betrieb.md).

## Optional components

| Component | Purpose | Without it | Enable |
|---|---|---|---|
| Valkey | shared cache and rate limits | process memory, each instance counts for itself | already included in the Compose file, turn off by removing it |
| MCP server | AI assistants work with Tutti | nothing changes | `docker compose --profile mcp up -d` |
| Multiple instances | load balancing, resilience | one instance is enough for a club | profile `scale`, S3 storage |
| Metrics | Prometheus endpoint `/metrics` | `/metrics` responds `404` | `METRICS_ENABLED=true` |
| AI image recognition during import | suggestions for pages the text recognition cannot assign | such pages stay "uncertain" and are assigned by hand | `IMPORT_VISION_ENDPOINT` and `IMPORT_VISION_MODEL` |
| Gravatar fallback | profile picture when the provider supplies none | initials | `GRAVATAR_FALLBACK=true` |
| Calendar subscription | tasks, shifts, event days and meetings in the calendar through a secret link | on by default, can be switched off | `CALENDAR_FEEDS_ENABLED=false` switches it off |
| Email delivery (SMTP relay) | email through a relay of your choice, basis for notifications | no email, *Administration → General* explains the variables | `SMTP_HOST` and `SMTP_FROM_ADDRESS` |

## Valkey

**When:** with multiple instances, so that rate limits, sign-in provider keys, and permissions apply jointly. With one instance it is useful but not necessary.

**Without:** Each instance counts and stores for itself. Even with Valkey: if it fails, the app keeps working with the process's memory, and nothing important lives in it.

**Enable:** The `valkey` service is included in the example Compose file and needs nothing more: `VALKEY_URL` there is `valkey://valkey:6379/0`, the service sits only in the stack's internal network and has no password. A Valkey of your own outside the stack is entered like this:

```bash
# .env
VALKEY_URL=valkey://valkey.example.org:6379/0
# .env.local
VALKEY_PASSWORD=<passwort>
```

**Omit:** An empty value in the `.env` is not enough in the Compose file, because the default `valkey://valkey:6379/0` then applies. Remove the `valkey` service and the `VALKEY_URL` line under `environment` of `compose.yaml`, and `VALKEY_URL` stays empty in the container. Outside Compose, an empty variable is enough.

More: [Configuration](konfiguration.md), [Multiple instances](betrieb.md#multiple-instances), [Valkey updates](sicherung-und-updates.md#valkey).

## MCP server

**When:** when an AI assistant should search sheet music and setlists, record loans, or research and enter details of a score set (tool `update_score_set`, prompt `research_score_set`).

**Without:** Nothing changes. The server needs no `OIDC_CLIENT_SECRET`; it only verifies the members' access tokens. Everyone signs in at the provider and acts with their own permissions, and the log shows the member.

**Enable:**

```bash
# Create a separate client for the MCP server at the provider (public, PKCE), then in the .env:
#   MCP_OIDC_AUDIENCE=<aud of its tokens, e.g. the server address with PocketID with API>
#   MCP_OIDC_CLIENT_ID=<client ID of "Tutti MCP", turns on the section in the profile>
docker compose --profile mcp up -d
```

Behind it belongs a reverse proxy with TLS that forwards `/mcp` and `/.well-known/oauth-protected-resource/mcp` to the container (with Entra ID [two more paths](mcp.md#setting-up)). In the [Helm chart](../../deploy/helm/README.md#mcp-server-für-ki-assistenten), `mcp.enabled` turns it on, including the paths in the Ingress. More: [MCP server](mcp.md).

## Multiple instances

**When:** for operation behind a load balancer or when no instance should be tied to one server. Not needed for a club on its own server.

**Without:** One instance runs migrations and the import worker itself and stores files under `/data`.

**Enable:** The files then live in an S3 bucket, the migrations run once before the rollout, and the import, reminders, mails and the sync of the card index run in workers of their own. A Valkey is recommended.

```bash
# .env
STORAGE_BACKEND=s3
S3_BUCKET=tutti
S3_ENDPOINT_URL=https://s3.example.org
S3_ACCESS_KEY_ID=<zugangs-id>
MIGRATE_ON_START=false
IMPORT_WORKER=false
# .env.local
S3_SECRET_ACCESS_KEY=<geheimer-schluessel>
```

```bash
docker compose --profile scale run --rm migrate
docker compose --profile scale up -d --scale tutti=3 --scale worker=2
```

More: [Multiple instances](betrieb.md#multiple-instances).

## Metrics

**When:** when Prometheus should monitor the app (requests, database pool, import queue).

**Without:** `/metrics` responds `404`.

**Enable:** The path does not belong on the internet; the reverse proxy answers it from outside with `404`.

```bash
# .env
METRICS_ENABLED=true
# .env.local, optional
METRICS_TOKEN=<token>
```

More: [Metrics and logs](metriken-und-logs.md).

## AI image recognition during import

**When:** when the import assistant should additionally show a model the pages it cannot assign by text layer and Tesseract.

**Without:** Such pages stay "uncertain" and are assigned by hand in the review screen. With image recognition, the result is only a suggestion, which the review screen still marks as uncertain.

**Privacy:** The upper page area of these pages leaves the server and goes to the configured endpoint. Preferably an endpoint that you operate yourself; Tutti does not bring a provider.

**Enable:** An OpenAI-compatible chat endpoint:

```bash
# .env
IMPORT_VISION_ENDPOINT=https://llm.example.org/v1
IMPORT_VISION_MODEL=<modellname>
# .env.local
IMPORT_VISION_API_KEY=<schluessel>
```

More: [Privacy with the image fallback](profilbilder.md#data-protection-for-the-image-fallback), [Configuration](konfiguration.md).

## Email delivery (SMTP relay)

**When:** when Tutti should send email. The committee sends agendas, minutes and reminders with it, treasurer and member hear about expense claims (#699), and donors get their donation receipt (#700).

**Without:** Tutti sends no email, the state of an expense claim is only on the pages, the treasurer downloads donation receipts. The "Email" section under *Administration → General* then explains the variables. Tutti does not bring a mail server.

**Enable:** A relay of your choice (own mail server, mail provider, or delivery service):

```bash
# .env
SMTP_HOST=smtp.example.org
SMTP_USER=tutti@example.org
SMTP_FROM_ADDRESS=tutti@example.org
# .env.local
SMTP_PASSWORD=<passwort>
```

Afterward, send a test email under *Administration → General* or call `docker compose exec tutti python -m tutti.mail test <adresse>`.

More: [Email delivery](konfiguration.md#email-delivery).

## Gravatar fallback

**When:** when the sign-in provider supplies no profile pictures (Microsoft Entra ID never does).

**Without:** Members without a picture from the provider show their initials.

**Privacy:** Gravatar learns the hash of the email address and the server's address on every login; this belongs in the privacy policy.

**Enable:**

```bash
# .env
GRAVATAR_FALLBACK=true
```

More: [Profile pictures from Gravatar](profilbilder.md#profile-pictures-from-gravatar).

## Calendar subscription

**When:** when members want to see their tasks, shifts, event days and committee meetings in their phone's calendar.

**Without:** The section in the profile and the page *My profile → Calendar subscription* disappear, the feed `/calendar/<token>.ics` and the API `/api/v1/me/calendar` answer `404`. Saved links stay and work again once the feature is switched on.

**Note:** The token appears in the reverse proxy's access log, see [Calendar subscription](betrieb.md#calendar-subscription).

**Switch off:**

```bash
# .env
CALENDAR_FEEDS_ENABLED=false
```
