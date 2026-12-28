# Schnellstart

Diese Seite bringt Tutti mit Docker Compose auf einem eigenen Server zum Laufen: nur die App und ihre Datenbank. Reverse-Proxy mit HTTPS und Anmeldeanbieter (OIDC) gibt es schon, Tutti hängt sich an beide an. Alles Weitere (Valkey, MCP-Server, mehrere Instanzen) lässt sich später dazuschalten, siehe [Aufbau und optionale Komponenten](komponenten.md).

## Voraussetzungen

- Ein Server (amd64 oder arm64) mit Docker und Docker Compose ab Version 2.24.
- Eine Adresse für Tutti, zum Beispiel `https://noten.example.org`, und ein Reverse-Proxy, der dafür ein Zertifikat hat (Caddy, Traefik, nginx o. Ä.).
- Ein Anmeldeanbieter: PocketID, Microsoft Entra ID, Authentik oder Authelia. Tutti speichert keine Passwörter.
- `openssl` für die Secrets.

## 1. Client beim Anbieter anlegen

Beim Anbieter einen Client `Tutti` anlegen, wie in [Anmeldung einrichten](anmeldung.md) für den jeweiligen Anbieter beschrieben:

- Redirect-URI `https://noten.example.org/auth/callback`, Abmelde-URL `https://noten.example.org/auth/logged-out`
- PKCE an, ein Client-Secret erzeugen
- eine Admin-Gruppe anlegen (bei Entra eine App-Rolle), zum Beispiel `tutti-admins`, und sich selbst hineinsetzen

Notieren: Aussteller (`OIDC_ISSUER`), Client-ID und Client-Secret.

## 2. Verzeichnis und Compose-Datei

```bash
mkdir -p /opt/tutti/data /opt/tutti/db
cd /opt/tutti
# Die App läuft als PUID:PGID aus der .env (Schritt 3) und muss in data/ schreiben dürfen,
# bei anderen Werten dort hier dieselben eintragen
chown 1000:1000 data
```

Daneben eine `compose.yaml` mit diesem Inhalt:

```yaml
# Tutti mit PostgreSQL. Reverse-Proxy und Anmeldeanbieter laufen schon.
services:
  db:
    # pgautoupgrade hebt die Datenbank beim Start auf einen neuen Major, die Variante (-alpine) bleibt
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
    # Für Updates eine feste Version eintragen, etwa TUTTI_VERSION=2026.12.2,
    # oder v1 für alle Updates ohne Bruch (Sicherung und Updates, „Updates“)
    image: ghcr.io/tutti-verein/tutti:${TUTTI_VERSION:-latest}
    restart: unless-stopped
    # Zeit zum Beenden laufender Importe, bevor Docker die App abbricht (Standard 10 s)
    stop_grace_period: 30s
    # Besitzer von ./data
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
      # Nur für den Reverse-Proxy auf demselben Server, nicht von außen erreichbar
      - "127.0.0.1:8000:8000"
    networks:
      - tutti

networks:
  tutti:
```

Die Migrationen laufen beim Start der App von selbst. Ohne Valkey hält die App Rate-Limits und Caches im eigenen Speicher, für eine Instanz genügt das.

## 3. Einstellungen und Secrets

Werte ohne Geheimnis kommen in die `.env`:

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

`OIDC_PROVIDER` ist `pocketid`, `entra`, `authentik`, `authelia` oder `generic`, die Form von `OIDC_ISSUER` je Anbieter steht in [Anmeldung einrichten](anmeldung.md). `BASE_URL` ist die öffentliche Adresse mit `https://`, sie steht auch in QR-Codes und Links.

Die Secrets kommen in eine eigene `.env.local`, die nur ihr Besitzer lesen darf:

```bash
(
  umask 077
  printf 'SECRET_KEY=%s\nPOSTGRES_PASSWORD=%s\n' "$(openssl rand -hex 32)" "$(openssl rand -hex 24)" > .env.local
  # Das Client-Secret aus Schritt 1 abfragen, ohne dass es in der Shell-History landet
  read -rs -p "Client-Secret: " secret && printf 'OIDC_CLIENT_SECRET=%s\n' "$secret" >> .env.local
)
```

Die Originale der Secrets gehören zusätzlich in einen Passwortmanager. Wie man sie später wechselt, steht in [Secrets rotieren](betrieb.md#secrets-rotieren).

## 4. Starten

```bash
# Compose liest sonst nur die .env, in jeder neuen Shell wieder setzen
export COMPOSE_ENV_FILES=.env,.env.local
docker compose up -d
docker compose logs -f tutti
```

Bei gleichen Namen gewinnt die zweite Datei. Ohne `COMPOSE_ENV_FILES` bricht jeder `docker compose`-Befehl ab, weil die Secrets fehlen. Wer die Variable nicht setzen mag, gibt bei jedem Befehl `--env-file .env --env-file .env.local` an. Nach wenigen Sekunden meldet das Log, dass der Server auf Port `8000` läuft, und `docker compose ps` zeigt die App als `healthy`. Fehlt eine Pflichtangabe, bricht `docker compose` mit dem Namen der Variable ab, passt ein Wert nicht zum Anbieter, nennt das Log der App die Variable.

## 5. Reverse-Proxy

Der Proxy liefert `https://noten.example.org` aus und gibt alle Pfade an `127.0.0.1:8000` weiter. Dabei gilt:

- Er setzt `X-Forwarded-Proto`, sonst hält die App die Verbindung für unverschlüsselt, und ersetzt `X-Forwarded-For` durch die Adresse des Clients. Hängt er nur an, kann ein Client eine fremde Adresse vorgeben und die Grenzen je Adresse umgehen. Caddy und Traefik tun beides von selbst.
- Er lässt Uploads bis `MAX_UPLOAD_MB` durch (Standard 100 MB), bei nginx über `client_max_body_size`. Der Import eines Kontos braucht mehr, siehe [Sicherung und Updates](sicherung-und-updates.md).
- Kein zusätzlicher Login davor: Tutti meldet selbst über den Anbieter an, und öffentliche Setlist-Links unter `/s/…` sowie die API der Apps müssen ohne ihn erreichbar sein.

Caddy:

```
noten.example.org {
    reverse_proxy 127.0.0.1:8000
}
```

nginx (im `server`-Block für `noten.example.org` mit TLS):

```
client_max_body_size 100m;
location / {
    proxy_pass http://127.0.0.1:8000;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_set_header X-Forwarded-For $remote_addr;
}
```

Läuft der Proxy selbst in Docker, entfällt `ports:`. Stattdessen hängt der Dienst `tutti` zusätzlich im Netz des Proxys (als `external: true` eingebunden), und der Proxy erreicht ihn als `tutti:8000`. Die Datenbank bleibt nur im Netz `tutti`. `FORWARDED_ALLOW_IPS` (Standard `*`) vertraut den Weiterleitungs-Headern jedes Absenders. Mit `ports:` auf `127.0.0.1` erreichen nur Programme auf dem Server den Port, das genügt. Im Netz des Proxys erreichen ihn auch alle anderen Container darin. Dann dem Netz ein festes Subnetz geben, dem Proxy darin eine feste Adresse, und diese beim Dienst `tutti` unter `environment:` als `FORWARDED_ALLOW_IPS` eintragen ([Konfiguration](konfiguration.md)).

## 6. Prüfen und erste Anmeldung

```bash
curl -s https://noten.example.org/health
```

antwortet mit `{"status": "ok"}`. Dann `https://noten.example.org` im Browser öffnen und mit einem Konto aus der Admin-Gruppe anmelden. Als App-Admin unter *Verwaltung* die erste Gruppe anlegen, etwa „Stadtkapelle Beispielstadt“. Wer sie anlegt, wird ihr Notenwart. Weitere Personen meldet der Anbieter an, nach ihrer ersten Anmeldung nimmt der Vorstand oder App-Admin sie unter *Verwaltung → Mitglieder* auf (siehe [Rollen und Rechte](rollen-und-rechte.md)).

## Wie es weitergeht

- **Sichern:** Datenbank mit `pg_dump` und das Verzeichnis `data/`, siehe [Sicherung und Updates](sicherung-und-updates.md).
- **Postgres pinnen:** Steht `POSTGRES_VERSION` nicht in der `.env`, hebt ein Release mit neuem Standard das Postgres-Major beim nächsten `docker compose up` unbemerkt. Deshalb `POSTGRES_VERSION=19-alpine` (die Version, die läuft) in die `.env` eintragen und Major-Updates nur nach [Sicherung und Updates](sicherung-und-updates.md#postgres).
- **Updates:** `TUTTI_VERSION` auf das neue Release setzen, dann mit gesetztem `COMPOSE_ENV_FILES` `docker compose pull` und `docker compose up -d`. Die Änderungen jedes Releases stehen auf der Seite des Releases.
- **Apps für iOS und Android:** brauchen `OIDC_API_AUDIENCE` und einen Client für die App, siehe [API anmelden](api-anmelden.md).
- **KI-Assistenten:** der optionale [MCP-Server](mcp.md).
- **Mehr als eine Instanz, Valkey, Metriken:** [Aufbau und optionale Komponenten](komponenten.md) und [Betrieb mit Docker](betrieb.md). Die [compose.yaml](../compose.yaml) im Repository zeigt alle Dienste und Variablen.
