# Anmeldung einrichten

Eine Instanz gehört zu einem Verein und meldet an genau einem Anbieter an. Der Anbieter steht in `OIDC_PROVIDER`, die Einrichtung läuft nur über Umgebungsvariablen, in der App ist nichts zu ändern. Wer sich anmelden darf, bestimmt zuerst der Anbieter (Zuweisung oder erlaubte Gruppen am Client). Zusätzlich lässt `OIDC_REQUIRED_GROUPS` nur Mitglieder bestimmter Gruppen oder Rollen hinein. Alle Anbieter nutzen Authorization Code mit PKCE, Tutti speichert keine Passwörter. Der Anbieter legt nur fest, wer sich anmelden darf und wer App-Admin ist: eine Gruppe, etwa `tutti-admins`, deren Name in `OIDC_ADMIN_GROUPS` steht (bei Entra eine App-Rolle mit diesem Wert). Mitglieder und Rollen vergibt die App, siehe [Rollen und Rechte](rollen-und-rechte.md). Redirect-URI ist immer `<BASE_URL>/auth/callback`, Abmelde-URL `<BASE_URL>/auth/logged-out`. Das Client-Secret steht in `.env.local`, nie in der `.env`.

## PocketID

1. Unter *Administration → OIDC Clients* mit *Add OIDC Client* einen Client `Tutti` anlegen.
2. Als Callback-URL `<BASE_URL>/auth/callback` eintragen, also zum Beispiel `https://noten.example.org/auth/callback`. Als Logout-Callback-URL `<BASE_URL>/auth/logged-out` eintragen, sonst lehnt PocketID die Rückleitung nach dem Abmelden ab.
3. Auf dem Tab *General* die Option *PKCE* aktivieren und speichern.
4. Client-ID und Secret als `OIDC_CLIENT_ID` und `OIDC_CLIENT_SECRET` eintragen. `OIDC_ISSUER` ist die Adresse der PocketID-Instanz, zum Beispiel `https://id.example.org`.
5. Unter *Administration → User Groups* die Admin-Gruppe anlegen, zum Beispiel `tutti-admins`, die App-Admins hineinsetzen und ihren technischen Namen (nicht den Anzeigenamen) in `OIDC_ADMIN_GROUPS` eintragen. Weitere Gruppen braucht Tutti nicht.
6. Empfohlen: Am Client unter *Allowed User Groups* die Gruppen auswählen, die sich anmelden dürfen. Mitglieder nimmt der Vorstand oder App-Admin in der App auf. Wer sich anmelden darf, bestimmt allein der Anbieter, der Client darf deshalb nur Gruppen zulassen, die in Tutti landen sollen.

Die Admin-Rolle hängt nur am `groups`-Claim des signierten Tokens, nie an der E-Mail-Adresse. Die Anwendung fragt den Scope `groups` selbst an. Fehlt der Claim, gilt das als „in keiner Gruppe“: Wer App-Admin war, ist es dann nach dem nächsten Login nicht mehr. Wer nur noch die App oder einen Assistenten nutzt, verliert das Recht überall mit dem ersten Token, das seine Gruppen ohne eine Admin-Gruppe nennt. Auch eine leere Liste zählt. Entra lässt den Claim `roles` weg, wenn jemand keine App-Rolle hat: Dort endet das Recht im Browser und im Kalender-Abo erst mit der nächsten Anmeldung im Browser.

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
5. Für die E-Mail-Adresse: Unter *Token-Konfiguration → Optionalen Anspruch hinzufügen* den Tokentyp *ID* wählen und den Claim `email` hinzufügen. Bietet Entra dabei an, die Graph-Berechtigung `email` mit zu erteilen, das bestätigen. Entra schickt `email` im ID-Token sonst nicht zuverlässig mit, auch nicht für Mitglieder des eigenen Tenants mit Postfach. Tutti fragt dann zwar zusätzlich den Userinfo-Endpunkt, in einem beobachteten Fall kam die Adresse dort aber auch nicht, und die Mitgliederliste zeigt keine E-Mail-Adresse. Mit dem Claim übernimmt Tutti die Adresse bei der nächsten Anmeldung des Mitglieds. Laut Microsoft-Doku, am Tenant noch nicht geprüft: ob der Claim die Adresse in diesem Fall tatsächlich liefert. Fehlt die Adresse trotzdem, geht die Anmeldung auch ohne sie weiter. Entra liefert `email` nur, wenn am Benutzer das Feld *E-Mail* (`mail`) gefüllt ist, bei Konten ohne Postfach oft nicht. Entspricht der Anmeldename (UPN) der echten Mailadresse, übernimmt Tutti mit `OIDC_EMAIL_FROM_USERNAME=true` ersatzweise `preferred_username` bzw. `upn`. Das passt bei Entra ID, weil der Administrator den UPN vergibt und Benutzer ihn nicht selbst ändern können. Bei Anbietern mit selbst änderbarem Anmeldenamen den Schalter nicht setzen: Die Adresse dient auch zum Suchen eines Benutzers (etwa als neuer Besitzer) und erscheint in der API, man könnte sich als jemand anderes ausgeben. Ob und woher eine Adresse ankommt, sieht jedes Mitglied unter *Mein Profil*.
6. Für das Foto des Mitglieds (Standard, `OIDC_GRAPH_PHOTO=true`): Unter *API-Berechtigungen → Berechtigung hinzufügen → Microsoft Graph → Delegierte Berechtigungen* `User.Read` eintragen (bei neuen Registrierungen oft schon vorhanden) und die Zustimmung geben. Tragen Sie die Berechtigung **vor dem Update** auf diese Version ein und erteilen Sie unter *Administratoreinwilligung erteilen* die Zustimmung für den ganzen Tenant. Tutti fordert `User.Read` beim Login an und ruft mit dem Zugriffstoken nur das eigene Foto ab. Fehlt die Einwilligung, entscheidet Entra schon beim Anmelden: Darf der Benutzer selbst zustimmen, sieht er eine zusätzliche Zustimmungsseite. Ist die Benutzerzustimmung im Tenant gesperrt, scheitert der Login mit „Administratorgenehmigung erforderlich“, bevor Tutti ihn sieht. Wer die Berechtigung nicht vergeben will, setzt `OIDC_GRAPH_PHOTO=false`. Details in [Profilbilder](profilbilder.md#foto-aus-microsoft-entra-id).
7. `OIDC_ISSUER` ist der v2.0-Aussteller genau eines Tenants, mit der Tenant-ID (GUID) und ohne Schrägstrich am Ende. Sonst bricht der Start ab. `OIDC_ADMIN_GROUPS` ist der Wert der Admin-Rolle. Tutti erkennt Benutzer bei Entra an `oid` (Objekt-ID), nicht an `sub`, denn `sub` ist für jede Anwendung ein anderer Wert. Web-Login und native App würden sonst zwei Benutzer anlegen. `OIDC_SCOPES` darf keinen Scope der eigenen API enthalten, der gehört in `OIDC_API_SCOPES`.

```
OIDC_PROVIDER=entra
OIDC_ISSUER=https://login.microsoftonline.com/<tenant-id>/v2.0
OIDC_CLIENT_ID=<anwendungs-id>
OIDC_ADMIN_GROUPS=tutti-admins
# optional: nur diese Rollen dürfen hinein (dafür eine zweite App-Rolle anlegen), die Admin-Rolle zählt immer mit
OIDC_REQUIRED_GROUPS=tutti-admins,tutti-nutzer
```

## Besonderheiten von Microsoft Entra ID

Entra ID verhält sich an einigen Stellen anders als PocketID, Authentik und Authelia. Die Punkte hier erklären, was bei der Einrichtung auffällt, und wann man keinen Fehler in Tutti suchen muss. Was der Code von Tutti tut, ist am Code belegt. Angaben zu Entra selbst, die noch nicht an einem Tenant geprüft sind, tragen den Vermerk „laut Microsoft-Doku, am Tenant noch nicht geprüft“.

### Unterschied zu PocketID

- **Anmeldung:** PocketID gibt Refresh-Tokens ohne feste Obergrenze aus, die MCP-Anmeldung eines Assistenten hält dort dauerhaft. Entra begrenzt Tokens und kann über Richtlinien des Tenants eine neue Anmeldung erzwingen. Eine neue Anmeldung nach einiger Zeit ist bei Entra deshalb zu erwarten und kein Fehler von Tutti.
- **Bild und Adresse:** PocketID liefert `picture` und `email` als Claims. Bei Entra kommt das Bild nur über Microsoft Graph, und `email` nur, wenn am Benutzer das Feld *E-Mail* gefüllt ist.
- **Gruppen:** Entra gibt Gruppen nur als Objekt-IDs aus. Tutti liest deshalb App-Rollen aus dem Claim `roles` (siehe [Microsoft Entra ID](#microsoft-entra-id), Schritt 3).

### E-Mail-Adresse

- Die Scopes `openid`, `profile`, `email` und `offline_access` genügen nicht allein. Entra schickt den Claim `email` nur, wenn das Attribut *E-Mail* (`mail`) am Benutzer gefüllt ist. Bei reinen Entra-Konten ohne Postfach oder Microsoft-365-Lizenz ist es oft leer, auch wenn der Anmeldename (UPN) wie eine Adresse aussieht.
- Als Ersatz übernimmt Tutti mit `OIDC_EMAIL_FROM_USERNAME=true` den Claim `preferred_username` bzw. `upn`. Das taugt nur, wenn der UPN der echten Adresse entspricht. Die Bedingungen stehen in [Konfiguration](konfiguration.md) und bei Schritt 5 oben.
- Den optionalen Claim `email` für das ID-Token trägt man unter *Token-Konfiguration* der App-Registrierung ein. Ob und woher eine Adresse ankommt, sieht jedes Mitglied unter *Mein Profil*.
- Ohne Adresse arbeitet der Gravatar-Fallback nicht, es bleibt bei den Initialen.

### Profilbild

- Entra setzt den Claim `picture` auf eine Adresse bei Microsoft Graph. Das Bild gibt es nur mit einem Graph-Token mit `User.Read`. Tutti ruft eine Adresse außerhalb des Hosts des Ausstellers nie ab. Bei Entra ist das erwartet und bleibt still, bei anderen Anbietern steht im Log eine Warnung „Picture claim ignored“.
- Tutti holt das Foto selbst über Graph (`OIDC_GRAPH_PHOTO`, Standard an). Dafür muss **vor dem Update** `User.Read` als delegierte Berechtigung eingetragen und die Administratoreinwilligung erteilt sein. Sonst sieht jeder Benutzer eine Zustimmungsseite, oder der Login scheitert, wenn der Tenant die Benutzerzustimmung sperrt. Die Schritte stehen bei Schritt 6 oben, die Einzelheiten in [Profilbilder](profilbilder.md#foto-aus-microsoft-entra-id). Laut Microsoft-Doku, am Tenant noch nicht geprüft: ob Entra bei `User.Read` ohne Einwilligung des Administrators eine Zustimmungsseite zeigt oder den Login ablehnt, hängt von den Zustimmungseinstellungen des Tenants ab.
- Ohne Foto in Entra fragt Tutti Gravatar (mit `GRAVATAR_FALLBACK=true`, Hinweis zum Datenschutz in [Profilbilder](profilbilder.md#profilbilder-von-gravatar)). Ein selbst hochgeladenes Bild (`PROFILE_PICTURE_UPLOAD`) geht allen Quellen vor, siehe [Profilbilder](profilbilder.md#eigenes-bild-hochladen).

### MCP-Anmeldung

Die Schritte der App-Registrierung `Tutti MCP` stehen in [MCP-Server](mcp.md#microsoft-entra-id). Diese Punkte entscheiden darüber, wie lange eine Anmeldung hält:

- **Plattformtyp der Umleitungs-URI:** Der Assistent ist ein öffentlicher Client, die URI gehört an die Plattform *Öffentlicher Client/nativ (mobil und Desktop)*, mit *Öffentliche Clientflows zulassen* = *Ja*. Laut Microsoft-Doku, am Tenant noch nicht geprüft: Steht dieselbe URI an der Plattform *Single-Page-Anwendung*, läuft das Refresh-Token nach 24 Stunden ab. Beim öffentlichen Client hält es deutlich länger (bis zu 90 Tage bei Nutzung). Die Plattform *Web* verlangt ein Client-Secret, das ein Assistent nicht hat.
- **`offline_access`:** Der Scope gehört in `MCP_OIDC_SCOPES`, und der Assistent muss ihn anfordern. Sonst gibt Entra kein Refresh-Token aus, und die Anmeldung läuft nach der Lebensdauer des Zugriffstokens ab. Claude fordert ihn an (am Tenant geprüft).
- **Erneuern ohne Scope:** Claude erneuert das Token, ohne einen Scope zu nennen, und Entra lehnt das ab (`AADSTS90009`, am Tenant geprüft). Der MCP-Server ergänzt ihn, dafür läuft das Erneuern über ihn, siehe [Erneuern der Anmeldung bei Entra ID](mcp.md#erneuern-der-anmeldung-bei-entra-id).
- **Zustimmung des Administrators:** Der Bereich `https://<host>/mcp/access` braucht die Administratorzustimmung (Schritt 3 der Anleitung), sonst fragt Entra jedes Mitglied einzeln.
- **Lebensdauer der Zugriffstokens:** Laut Microsoft-Doku, am Tenant noch nicht geprüft: Zugriffstokens halten etwa 60 bis 90 Minuten. Danach antwortet der Server mit `401`, und im Log steht „API token refused“ mit dem Hinweis auf ein abgelaufenes Token. Das ist normal und kein Fehler: Der Assistent holt mit dem Refresh-Token ein neues Zugriffstoken.
- **Richtlinien des Tenants:** Laut Microsoft-Doku, am Tenant noch nicht geprüft: Bedingter Zugriff mit *Anmeldehäufigkeit*, Richtlinien zur Tokenlebensdauer und die Standardsicherheitseinstellungen können eine neue Anmeldung erzwingen, auch bei gültigem Token. Ein zurückgesetztes Passwort macht Refresh-Tokens ungültig.
- **Häufige Neuanmeldung eingrenzen:** Zuerst im Anmeldeprotokoll unter *Nicht interaktive Benutzeranmeldungen* den Fehlercode nachsehen. Bei `90009` den Connector neu anlegen und die Weiterleitung im Proxy prüfen. Sonst den Plattformtyp der Umleitungs-URI prüfen, dann `offline_access` in `MCP_OIDC_SCOPES`, dann die Richtlinien des Tenants.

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

## Ausnahme: geheimer Kalender-Link

Die Anmeldung läuft sonst nur über OIDC. Eine bewusste Ausnahme ist der Link des Kalender-Abos (`/calendar/<token>.ics`): Er gibt nur lesend wenige Einträge frei (Titel, Tag oder Uhrzeit, Ort), das Mitglied kann ihn jederzeit erneuern oder löschen, und die Rechte werden bei jedem Abruf neu geprüft. Siehe [Kalender-Abo](betrieb.md#kalender-abo).

## Zugangslink

Gilt für Gruppen mit dem Modul „Mitgliederverwaltung“ (#713). Dort gibt es keine manuelle Aufnahme mehr, die Mitglieder einer Gruppe kommen aus der Kartei: Wer mit seiner Anmeldung verknüpft ist und einen laufenden Bereich der Gruppe hat, ist Mitglied (mit der Standardrolle), endet der Bereich, endet die Mitgliedschaft. Die Verknüpfung entsteht auf zwei Wegen, nie automatisch über Name oder E-Mail-Adresse:

- **Zugangslink.** Wer `mitglieder.bearbeiten` hat, erzeugt auf dem Stammblatt einer Person einen persönlichen Link (oder per API, [Endpunkte](api/endpunkte.md); ein KI-Assistent erstellt keinen, #1078) und gibt ihn der Person. Sie öffnet `/register/link/<token>`, meldet sich beim Anbieter an (Anmeldeweg wie sonst, danach zurück zur Seite) und bestätigt „Du bist <Name>, Mitglied Nr. <n>?“. Erst die Bestätigung verknüpft das Konto mit der Person, trägt es in die Gruppen ihrer Bereiche ein und schreibt einen Eintrag in den Verlauf der Person und das Protokoll der Gruppe.
- **Von Hand.** Wer `mitglieder.bearbeiten` hat, wählt auf dem Stammblatt ein Konto aus der Liste der Angemeldeten, die noch keine Person haben (Dienstkonten fehlen), und löst die Verknüpfung bei Bedarf wieder. Die Liste schlägt nach Namen vor und verknüpft nie von selbst. Beim Lösen enden die Mitgliedschaften, die die Mitgliederverwaltung angelegt hat; von Hand angelegte bleiben.

Der Link ist zufällig (256 Bit), gilt 14 Tage und einmal und lässt sich widerrufen; ein neuer Link ersetzt den alten. Tutti speichert nur den Hash, das Token steht im Klartext nur einmal in der Antwort, die den Link anlegt (API: `POST …/register/people/{person_id}/access-link`). Ein unbekannter, abgelaufener, benutzter oder widerrufener Link zeigt dieselbe Seite „nicht gefunden“. Ist das Konto schon mit einer anderen Person des Vereins verknüpft oder die Person mit einem anderen Konto, bricht die Bestätigung ab, ohne jemanden zu nennen; der Link bleibt dann gültig. Ebenso, wenn jemand ohne `mitglieder.beitraege` einen selbst erstellten Link einlösen will und zu der Person Bankdaten gespeichert sind (#1240). Die Kartei gleicht die Mitgliedschaften nach jeder Änderung der Bereiche, beim Anmelden und einmal täglich ab (für Bereiche, die nach Kalender beginnen oder enden). Auf der Seite mit dem neuen Link gibt es ein Druckblatt als PDF mit QR-Code, Link und Anleitung zum Aushändigen; es lässt sich nur dort erzeugen, solange das Token zu sehen ist.

Wer das Modul in einer Gruppe einschaltet, nimmt alle bisherigen Mitglieder der Gruppe in die Kartei auf (eine Person je Konto, Status „Aktiv“ und Bereich der Gruppe ab heute), damit niemand den Zugang verliert. Aushilfen und Gäste, die nicht zum Verein gehören, bekommen ebenfalls einen Karteieintrag (Status „Aushilfe“ oder „Gast“).

## Wer sich anmelden darf

Zuerst entscheidet der Anbieter: PocketID über die erlaubten Gruppen am Client, Authentik über Bindings an der Anwendung, Authelia über die `authorization_policy` des Clients, Entra über „Zuweisung erforderlich“. Tutti prüft zusätzlich selbst: Mit `OIDC_REQUIRED_GROUPS` wird eine Anmeldung ohne eine dieser Gruppen oder Rollen mit `403` abgelehnt, bevor ein Benutzer angelegt wird. Die Gruppen aus `OIDC_ADMIN_GROUPS` zählen immer als zugelassen, damit sich kein App-Admin aussperrt. Fehlt der Gruppen-Claim, gilt das als „in keiner Gruppe“. Ist dann auch der Userinfo-Endpunkt nicht erreichbar, scheitert die Anmeldung. Fehlt nur die E-Mail-Adresse, geht sie weiter. Adresse, Name und Bild, die Tutti schon kennt, bleiben dabei stehen, solange der Anbieter nicht gefragt werden konnte. Meldet er selbst keine Adresse, wird sie entfernt.
