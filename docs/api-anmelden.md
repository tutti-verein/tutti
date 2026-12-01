# API anmelden

Die native App ruft die JSON-API unter `/api/v1` mit einem OIDC-Access-Token auf (`Authorization: Bearer …`). Sie ist ein eigener, öffentlicher OIDC-Client (Authorization Code mit PKCE). Ein Cookie öffnet die API nie.

Die Redirect-URI der Apps ist für alle Installationen gleich: **`tutti://oauth`** (eigenes URL-Schema für native Apps nach RFC 8252). Genau diesen Wert beim App-Client im Anbieter eintragen, `GET /api/v1/server` meldet ihn als `app_redirect_uri`. Die Apps unterstützen PocketID, Authentik und Entra. Authelia erlaubt nur Redirect-URIs mit `http` oder `https` und geht deshalb nur für den Web-Zugang (siehe unten).

1. **PocketID:** einen zweiten OIDC-Client für die App anlegen (öffentlich, PKCE, Callback-URL `tutti://oauth`) und die Gruppen `tutti-…` für ihn erlauben. Authentik und Entra siehe unten.
2. In `OIDC_API_AUDIENCE` den Wert eintragen, den das Access-Token in `aud` trägt (bei PocketID in der Regel die Client-ID der App). Ohne Wert ist die API aus.
3. Tutti prüft Signatur (`jwks_uri` der Discovery), `iss`, `aud`, `exp` und `sub`. Gruppen kommen aus dem Claim `groups` und gehen durch denselben Code wie beim Web-Login. Fehlt der Claim im Token (bei PocketID immer), fragt Tutti den Userinfo-Endpunkt (eine Minute je Token zwischengespeichert). Ist `OIDC_REQUIRED_GROUPS` gesetzt, lehnt die API Tokens ohne eine dieser Gruppen mit `401` ab.

**Entra:**

1. An derselben App-Registrierung unter *Eine API verfügbar machen* den Anwendungs-ID-URI setzen (`api://<client-id>`) und einen Scope `access_as_user` anlegen.
2. Im *Manifest* `requestedAccessTokenVersion` auf `2` setzen. Ein Token der Version 1 (`iss` `https://sts.windows.net/…`) lehnt Tutti ab und schreibt einen Hinweis ins Log.
3. Die App-Rollen derselben Registrierung (siehe [Microsoft Entra ID](anmeldung.md#microsoft-entra-id)) kommen als Claim `roles` ins Access-Token. Tutti fragt bei Entra den Userinfo-Endpunkt nie, er gehört zu Microsoft Graph und nimmt Tokens anderer APIs nicht an. `roles` und, falls gewünscht, `email` (optionaler Claim für das Access-Token) müssen deshalb im Token selbst stehen.
4. Für die App eine eigene Registrierung als öffentlicher Client anlegen (Plattform *Mobil- und Desktopanwendungen*, benutzerdefinierte Redirect-URI `tutti://oauth`), ihr unter *API-Berechtigungen* den Scope `access_as_user` geben und die Zustimmung erteilen.
5. `OIDC_API_AUDIENCE` ist das `aud` des Tokens. Bei Tokens der Version 2 ist das die Client-ID (GUID) der Registrierung, die die API bereitstellt, nicht der Anwendungs-ID-URI. Im Zweifel den Payload eines Tokens lokal dekodieren, nicht auf einer fremden Webseite. `OIDC_API_CLIENT_ID` ist die Client-ID der App-Registrierung. `OIDC_API_SCOPES` muss einen Scope der eigenen API enthalten, sonst bricht der Start ab.

```
OIDC_API_AUDIENCE=<client-id>
OIDC_API_CLIENT_ID=<client-id-der-app>
OIDC_API_SCOPES=openid profile email api://<client-id>/access_as_user
```

**Authentik:**

1. Die native App als eigenen Provider und eigene Anwendung anlegen: Client-Typ *öffentlich*, PKCE, Redirect-URI `tutti://oauth` (Modus *strikt*), derselbe Signierschlüssel wie beim Web-Provider.
2. Der Aussteller dieses Providers `https://<host>/application/o/<slug-der-app>/` gehört in `OIDC_API_ISSUER`. `OIDC_API_AUDIENCE` und `OIDC_API_CLIENT_ID` sind die Client-ID dieses Providers.
3. Beide Provider müssen denselben Subject-Modus nutzen, damit Web-Login und App denselben `sub` liefern und ein Mensch nicht zwei Benutzer wird. Erlaubt sind nur *Based on the User's hashed ID* (Standard) und *Based on the User's UUID*. Die Modi mit Benutzername oder E-Mail-Adresse machen `sub` veränderlich, damit würden Benutzer über ihre E-Mail-Adresse erkannt.
4. Gruppen und E-Mail ergänzt Tutti über den Userinfo-Endpunkt, wenn sie im Access-Token fehlen.

```
OIDC_API_ISSUER=https://auth.example.org/application/o/tutti-app/
OIDC_API_AUDIENCE=<client-id-der-app>
OIDC_API_CLIENT_ID=<client-id-der-app>
```

**Authelia:** Für die Apps nicht unterstützt. Laut Authelia-Dokumentation (Client-Einstellung `redirect_uris`) muss das Schema einer Redirect-URI `http` oder `https` sein, `tutti://oauth` lässt sich dort nicht eintragen. Der Web-Zugang mit Authelia bleibt davon unberührt. Ist `OIDC_PROVIDER=authelia` und `OIDC_API_AUDIENCE` gesetzt, schreibt Tutti beim Start eine Warnung ins Log.

Die App kennt keinen festen Server: Nach Eingabe der Adresse liest sie ohne Anmeldung `GET /api/v1/server` (Name, Aussteller (`OIDC_API_ISSUER`, leer `OIDC_ISSUER`), Discovery, `OIDC_API_CLIENT_ID`, `OIDC_API_AUDIENCE`, `OIDC_API_SCOPES`, Betriebsart, Funktionen, Redirect-URI) und meldet sich damit an. Weicht die Client-ID der App von der Audience ab, `OIDC_API_CLIENT_ID` setzen. Für einen QR-Code genügt die Adresse der Installation: Die Profilseite zeigt ihn unter „App einrichten“ (`<BASE_URL>/app`, siehe [Funktionen](funktionen.md)). `GET /api/v1/ping` prüft ein Token. Endpunkte, Modelle, Fehler und Abläufe für die App stehen in [docs/api/](api/README.md), das OpenAPI-Schema in `docs/api/openapi-v1.json`. Innerhalb von `/api/v1` kommen nur Erweiterungen dazu, was bestehende Clients bricht, bekommt `/api/v2`.
