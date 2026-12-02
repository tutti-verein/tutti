# Anmeldung einrichten

Eine Instanz gehört zu einem Verein und meldet an genau einem Anbieter an. Der Anbieter steht in `OIDC_PROVIDER`, die Einrichtung läuft nur über Umgebungsvariablen, in der App ist nichts zu ändern. Wer sich anmelden darf, bestimmt zuerst der Anbieter (Zuweisung oder erlaubte Gruppen am Client). Zusätzlich lässt `OIDC_REQUIRED_GROUPS` nur Mitglieder bestimmter Gruppen oder Rollen hinein. Alle Anbieter nutzen Authorization Code mit PKCE, Tutti speichert keine Passwörter. Der Anbieter legt nur fest, wer sich anmelden darf und wer App-Admin ist: eine Gruppe, etwa `tutti-admins`, deren Name in `OIDC_ADMIN_GROUPS` steht (bei Entra eine App-Rolle mit diesem Wert). Mitglieder und Rollen vergibt die App, siehe [Rollen und Rechte](rollen-und-rechte.md). Redirect-URI ist immer `<BASE_URL>/auth/callback`, Abmelde-URL `<BASE_URL>/auth/logged-out`. Das Client-Secret steht in `.env.local`, nie in der `.env`.

## PocketID

1. Unter *Administration → OIDC Clients* mit *Add OIDC Client* einen Client `Tutti` anlegen.
2. Als Callback-URL `<BASE_URL>/auth/callback` eintragen, also zum Beispiel `https://noten.example.org/auth/callback`. Als Logout-Callback-URL `<BASE_URL>/auth/logged-out` eintragen, sonst lehnt PocketID die Rückleitung nach dem Abmelden ab.
3. Auf dem Tab *General* die Option *PKCE* aktivieren und speichern.
4. Client-ID und Secret als `OIDC_CLIENT_ID` und `OIDC_CLIENT_SECRET` eintragen. `OIDC_ISSUER` ist die Adresse der PocketID-Instanz, zum Beispiel `https://id.example.org`.
5. Unter *Administration → User Groups* die Admin-Gruppe anlegen, zum Beispiel `tutti-admins`, die App-Admins hineinsetzen und ihren technischen Namen (nicht den Anzeigenamen) in `OIDC_ADMIN_GROUPS` eintragen. Weitere Gruppen braucht Tutti nicht.
6. Empfohlen: Am Client unter *Allowed User Groups* die Gruppen auswählen, die sich anmelden dürfen. Mitglieder nimmt der Vorstand oder App-Admin in der App auf. Wer sich anmelden darf, bestimmt allein der Anbieter, der Client darf deshalb nur Gruppen zulassen, die in Tutti landen sollen.

Die Admin-Rolle hängt nur am `groups`-Claim des signierten Tokens, nie an der E-Mail-Adresse. Die Anwendung fragt den Scope `groups` selbst an. Fehlt der Claim, gilt das als „in keiner Gruppe“: Wer App-Admin war, ist es dann nach dem nächsten Login nicht mehr.

Abmelden beendet auch die Sitzung bei PocketID (RP-initiated Logout über den `end_session_endpoint` aus der Discovery), danach führt PocketID zurück auf „Du bist abgemeldet“. Bietet der IdP keinen solchen Endpunkt, endet nur die Sitzung in Tutti, die nächste Anmeldung fragt mit `prompt=login` trotzdem neu nach.

`.env` für PocketID (das Secret in `.env.local`):

```
OIDC_PROVIDER=pocketid
OIDC_ISSUER=https://id.example.org
OIDC_CLIENT_ID=<client-id>
OIDC_ADMIN_GROUPS=tutti-admins
```

## Microsoft Entra ID

1. Im Entra-Admin-Center unter *App-Registrierungen → Neue Registrierung* `Tutti` anlegen, Kontotyp *Nur Konten in diesem Organisationsverzeichnis*. Plattform *Web* mit der Redirect-URI `<BASE_URL>/auth/callback`, zum Beispiel `https://noten.example.org/auth/callback`. Unter *Authentifizierung* `<BASE_URL>/auth/logged-out` als zweite Redirect-URI der Plattform *Web* eintragen. Entra prüft die Rückleitung nach dem Abmelden gegen die Redirect-URIs. Die Front-Channel-Abmelde-URL bleibt leer.
2. Unter *Zertifikate & Geheimnisse* ein Client-Secret mit Ablaufdatum anlegen und den **Wert** (nicht die ID) als `OIDC_CLIENT_SECRET` eintragen.
3. Unter *App-Rollen* für Benutzer und Gruppen die Rolle `tutti-admins` anlegen. Weitere Rollen braucht Tutti nicht. Maßgeblich ist der *Wert* der Rolle. Tutti liest ihn aus dem Claim `roles`, denn der Claim `groups` von Entra enthält nur Objekt-IDs.
4. Unter *Unternehmensanwendungen → Tutti → Eigenschaften* *Zuweisung erforderlich* auf *Ja* stellen und unter *Benutzer und Gruppen* Personen oder Gruppen zuweisen, App-Admins mit der Rolle `tutti-admins`, alle anderen ohne Rolle. Wer keine Zuweisung hat, kann sich nicht anmelden. Ganze Gruppen statt einzelner Personen zuzuweisen setzt Entra ID P1 oder höher voraus.
5. Optional, für die E-Mail-Adresse: Unter *Token-Konfiguration* den optionalen Claim `email` für das ID-Token hinzufügen. Fehlt er, fragt Tutti den Userinfo-Endpunkt, und die Anmeldung geht auch ohne E-Mail-Adresse weiter.
6. `OIDC_ISSUER` ist der v2.0-Aussteller genau eines Tenants, mit der Tenant-ID (GUID) und ohne Schrägstrich am Ende. Sonst bricht der Start ab. `OIDC_ADMIN_GROUPS` ist der Wert der Admin-Rolle. Tutti erkennt Benutzer bei Entra an `oid` (Objekt-ID), nicht an `sub`, denn `sub` ist für jede Anwendung ein anderer Wert. Web-Login und native App würden sonst zwei Benutzer anlegen. `OIDC_SCOPES` darf keinen Scope der eigenen API enthalten, der gehört in `OIDC_API_SCOPES`.

```
OIDC_PROVIDER=entra
OIDC_ISSUER=https://login.microsoftonline.com/<tenant-id>/v2.0
OIDC_CLIENT_ID=<anwendungs-id>
OIDC_ADMIN_GROUPS=tutti-admins
# optional: nur diese Rollen dürfen hinein (dafür eine zweite App-Rolle anlegen), die Admin-Rolle zählt immer mit
OIDC_REQUIRED_GROUPS=tutti-admins,tutti-nutzer
```

## Authentik

1. Unter *Anwendungen → Provider* einen Provider *OAuth2/OpenID* anlegen. Client-Typ *vertraulich*, Redirect-URI `<BASE_URL>/auth/callback` (Modus *strikt*), zum Beispiel `https://noten.example.org/auth/callback`. Unter *Signierschlüssel* einen Schlüssel auswählen: Ohne Schlüssel signiert Authentik mit HS256 und dem Client-Secret und veröffentlicht keine JWKS, dann funktioniert die API nicht. Scopes `openid`, `profile` und `email`. Den Issuer-Modus bei *pro Provider* (Standard) lassen, nicht auf *global* stellen, weil Tutti die Discovery-URL aus dem Aussteller ableitet.
2. Unter *Anwendungen* eine Anwendung mit diesem Provider und einem Slug anlegen, zum Beispiel `tutti`.
3. Client-ID und Client-Secret des Providers als `OIDC_CLIENT_ID` und `OIDC_CLIENT_SECRET` eintragen. `OIDC_ISSUER` ist der Aussteller der Anwendung `https://<host>/application/o/<slug>/` **mit** Schrägstrich am Ende, sonst bricht der Start ab.
4. Unter *Verzeichnis → Gruppen* die Gruppe `tutti-admins` anlegen, die App-Admins zuordnen und den Namen in `OIDC_ADMIN_GROUPS` eintragen. Authentik hat keinen Scope `groups`: Die Gruppennamen kommen über das Standard-Mapping von `profile` im Claim `groups`, deshalb fragt Tutti bei Authentik nur `openid profile email` an.
5. Wer sich anmelden darf, wird über *Bindings* (Gruppen oder Richtlinien) an der Anwendung beschränkt.

Abmelden: Authentik hat einen `end_session_endpoint` (`/application/o/<slug>/end-session/`), Tutti nutzt ihn. Die Rückleitung auf `<BASE_URL>/auth/logged-out` gegebenenfalls als weitere Redirect-URI des Providers eintragen (nicht abschließend geprüft).

```
OIDC_PROVIDER=authentik
OIDC_ISSUER=https://auth.example.org/application/o/tutti/
OIDC_CLIENT_ID=<client-id>
OIDC_ADMIN_GROUPS=tutti-admins
```

## Authelia

Der OIDC-Teil von Authelia ist laut deren Dokumentation noch Beta. Mit Authelia geht nur der Web-Zugang, die nativen Apps nicht (Redirect-URI `tutti://oauth`, siehe [API anmelden](api-anmelden.md)). Profilseite und `/app` bieten die App-Einrichtung deshalb nicht an, sondern verweisen auf den Browser.

1. In der Authelia-Konfiguration unter `identity_providers.oidc.clients` einen Client eintragen. Das `client_secret` steht dort als Digest (pbkdf2, erzeugt mit `authelia crypto hash generate pbkdf2`), Tutti bekommt das Klartext-Secret als `OIDC_CLIENT_SECRET` in `.env.local`.

```yaml
identity_providers:
  oidc:
    clients:
      - client_id: tutti
        client_name: Tutti
        client_secret: '$pbkdf2-sha512$…'
        public: false
        redirect_uris:
          - https://noten.example.org/auth/callback
        scopes: [openid, profile, email, groups]
        authorization_policy: two_factor
        require_pkce: true
        pkce_challenge_method: S256
        token_endpoint_auth_method: client_secret_basic
```

2. Wer sich anmelden darf, bestimmt die `authorization_policy` des Clients: `two_factor` oder eine eigene Policy, die nur bestimmte Gruppen zulässt.
3. Die Gruppe `tutti-admins` in der Benutzerdatenbank von Authelia anlegen, die App-Admins zuordnen und den Namen in `OIDC_ADMIN_GROUPS` eintragen.
4. `OIDC_ISSUER` ist die Wurzel der Authelia-Adresse, zum Beispiel `https://auth.example.org`. Authelia legt E-Mail und Gruppen standardmäßig nicht ins ID-Token, Tutti holt sie beim Login vom Userinfo-Endpunkt, dafür ist nichts einzustellen.

Abmelden: Authelia hat keinen `end_session_endpoint` (RP-initiated Logout wird nicht unterstützt). Beim Abmelden endet deshalb nur die Sitzung in Tutti, die nächste Anmeldung fragt mit `prompt=login` neu. Die Sitzung bei Authelia bleibt bestehen.

```
OIDC_PROVIDER=authelia
OIDC_ISSUER=https://auth.example.org
OIDC_CLIENT_ID=tutti
OIDC_ADMIN_GROUPS=tutti-admins
```

## MCP-Server

Der optionale [MCP-Server](mcp.md) für KI-Assistenten braucht beim Anbieter einen eigenen öffentlichen Client mit eigener Audience (`MCP_OIDC_AUDIENCE`), bei PocketID dazu eine API mit der Adresse des Servers, bei Entra eine eigene App-Registrierung. Die Schritte je Anbieter stehen in [MCP-Server](mcp.md#anbieter). Mitglieder melden sich darüber an und handeln mit ihren eigenen Rechten. Ein Login mit einem Subject früherer Dienstbenutzer (`mcp:<name>`) wird abgelehnt.

## Wer sich anmelden darf

Zuerst entscheidet der Anbieter: PocketID über die erlaubten Gruppen am Client, Authentik über Bindings an der Anwendung, Authelia über die `authorization_policy` des Clients, Entra über „Zuweisung erforderlich“. Tutti prüft zusätzlich selbst: Mit `OIDC_REQUIRED_GROUPS` wird eine Anmeldung ohne eine dieser Gruppen oder Rollen mit `403` abgelehnt, bevor ein Benutzer angelegt wird. Die Gruppen aus `OIDC_ADMIN_GROUPS` zählen immer als zugelassen, damit sich kein App-Admin aussperrt. Fehlt der Gruppen-Claim, gilt das als „in keiner Gruppe“. Ist dann auch der Userinfo-Endpunkt nicht erreichbar, scheitert die Anmeldung. Fehlt nur die E-Mail-Adresse, geht sie weiter.
