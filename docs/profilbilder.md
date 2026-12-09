# Profilbilder und Bild-Fallback

## Reihenfolge der Quellen

Für alle Anbieter gilt dieselbe Reihenfolge: ein selbst hochgeladenes Bild (`manual`), dann das Bild des Anmeldedienstes (`idp`), dann Gravatar (`gravatar`, nur mit `GRAVATAR_FALLBACK=true`), dann die Initialen. Tutti merkt sich die Quelle am Benutzer. Ein selbst hochgeladenes Bild fasst kein Login an: Es wird weder ersetzt noch gelöscht, auch nicht, wenn der Anbieter oder Gravatar ein Bild liefert. Bilder, die vor dieser Angabe gespeichert wurden, haben zunächst keine Quelle und werden beim nächsten Login einsortiert. Tutti verkleinert oder vergrößert Bilder des Anbieters und von Gravatar nicht, ein kleines Bild bleibt klein.

## Eigenes Bild hochladen

Jedes Mitglied kann unter „Mein Profil“ ein eigenes Bild hochladen und wieder entfernen. Es geht allen anderen Quellen vor (Anbieter, Gravatar) und bleibt, bis das Mitglied es entfernt: Kein Login ersetzt oder löscht es. Die Seite nennt die Quelle („selbst hochgeladen“).

- **Prüfung:** Tutti erkennt PNG, JPEG und WebP am Inhalt, nicht am Dateinamen. SVG, beschädigte Dateien, Bilder über 1 MB und Bilder mit mehr als 25 Millionen Pixeln lehnt es ab. Die Seite zeigt den Grund.
- **Verkleinern:** Tutti zeichnet das Bild neu und verkleinert es auf höchstens 256 Pixel Kantenlänge. Ein kleineres Bild wird nie vergrößert. Das Seitenverhältnis bleibt, ein Zuschnitt ist nicht nötig, weil die Oberfläche das Bild rund einpasst. Beim Neuzeichnen fallen Metadaten wie der Aufnahmeort weg, die Ausrichtung der Kamera wird übernommen.
- **Entfernen:** „Bild entfernen“ löscht das eigene Bild. Der nächste Login holt wieder das Bild des Anbieters oder von Gravatar, soweit eingeschaltet, sonst erscheinen die Initialen.
- **Abschalten:** `PROFILE_PICTURE_UPLOAD=false` (Standard `true`) für Vereine, die nur Bilder vom Anmeldedienst wollen. Dann fehlen die Bedienelemente, Hochladen antwortet mit 404 (Web und API). Schon hochgeladene Bilder bleiben sichtbar, das Mitglied kann sie noch entfernen.
- **Apps:** `PUT /api/v1/me/avatar` lädt ein Bild hoch, `DELETE /api/v1/me/avatar` entfernt es, siehe [API](api/endpunkte.md#put-apiv1meavatar).
- **Datenschutz:** Das Bild liegt nur auf dem Server dieser Installation (unter `users/<Benutzer-ID>/` im Dateispeicher) und wird nur Mitgliedern gezeigt, die eine Gruppe mit dem Mitglied teilen. Es geht an keinen Dritten.

## Foto aus Microsoft Entra ID

Bei `OIDC_PROVIDER=entra` holt Tutti das Foto des Mitglieds aus Microsoft Graph (`https://graph.microsoft.com/v1.0/me/photo/$value`). Das geht nur mit einem Zugriffstoken für Graph. Das Token, das der Login ohnehin liefert, genügt nicht, denn es gilt für die App selbst und nicht für Graph. Deshalb fordert Tutti beim Web-Login zusätzlich den Scope `User.Read` an (delegierte Berechtigung, siehe [Anmeldung einrichten](anmeldung.md#microsoft-entra-id)) und ruft das Foto mit dem Zugriffstoken dieses Logins ab. Der Browser spricht nie mit Graph.

- **Einstellung:** `OIDC_GRAPH_PHOTO` (Standard `true`). `false` verzichtet auf den Scope und den Abruf, dann gilt wieder die stille Übergehung des Claims `picture` (siehe unten) und bei Bedarf Gravatar. Das ist für Tenants gedacht, die die Berechtigung `User.Read` nicht erteilen wollen. Ohne `OIDC_FETCH_PICTURE=true` holt Tutti nichts aus Graph. Ein `OIDC_SCOPES`, das der Betreiber selbst setzt, gilt unverändert: Wer dort `User.Read` nicht nennt, bekommt kein Foto.
- **Grenzen:** Tutti ruft ausschließlich diese eine Adresse auf, nur bei `OIDC_PROVIDER=entra`, ohne Weiterleitungen, mit höchstens 1 MB und 5 Sekunden Zeitlimit, und nimmt nur PNG, JPEG oder WebP nach dem Inhalt. Das Token dient nur diesem Abruf, Tutti speichert und protokolliert es nie.
- **Hat das Mitglied kein Foto** (Graph antwortet 404), gilt die nächste Quelle: Gravatar, falls eingeschaltet, sonst die Initialen. Ein gespeichertes Bild des Anbieters wird dann gelöscht.
- **Vor dem Update** auf diese Version die delegierte Berechtigung `User.Read` (Microsoft Graph) in der App-Registrierung eintragen und die Administratoreinwilligung erteilen, sonst `OIDC_GRAPH_PHOTO=false` setzen. Ohne Einwilligung sieht der Benutzer beim Login eine Zustimmungsseite. Ist die Benutzerzustimmung im Tenant gesperrt, scheitert der Login mit „Administratorgenehmigung erforderlich“, bevor Tutti ihn sieht.
- **Schränkt der Tenant den Zugriff ein** (401 oder 403), antwortet Graph nicht mit einem Bild, oder dauert der Abruf zu lange: Der Login läuft ungestört weiter und ein vorhandenes Bild bleibt stehen. Nur wenn es noch kein Bild gibt, fragt Tutti die nächste Quelle (Gravatar). Das Log enthält eine Warnung ohne Token.

## Profilbilder von Gravatar

Manche Anbieter liefern kein Profilbild, das Tutti abrufen kann, Microsoft Entra ID zum Beispiel nie. Mit `GRAVATAR_FALLBACK=true` fragt Tutti dann bei jedem Login [Gravatar](https://gravatar.com) nach dem Bild zur E-Mail-Adresse des Benutzers. Der Abruf läuft auf dem Server, der Browser spricht nie mit Gravatar. Gravatar erfährt dabei bei jedem Login den SHA-256-Hash der E-Mail-Adresse und die Adresse des Servers. Wer die Funktion einschaltet, nennt das in seiner Datenschutzerklärung. Deshalb ist sie standardmäßig aus.

Es gelten dieselben Grenzen wie beim Bild des Anbieters: feste Adresse `www.gravatar.com`, keine Weiterleitungen, höchstens 1 MB, nur PNG, JPEG oder WebP. Hat die Adresse kein Gravatar, löscht Tutti ein gespeichertes Bild und zeigt die Initialen. Ist Gravatar nicht erreichbar, bleibt das bisherige Bild. Ein Bild des Anbieters und erst recht ein selbst hochgeladenes geht immer vor.

Als „kein Bild“ zählt auch ein Claim `picture`, dessen Adresse nicht auf dem Host von `OIDC_ISSUER` liegt. Tutti ruft eine solche Adresse nie ab. Mit `GRAVATAR_FALLBACK=true` fragt es dann Gravatar, ohne den Fallback bleibt das bisherige Bild und das Log enthält eine Warnung. Microsoft Entra ID nennt im Claim immer sein Foto in Microsoft Graph (`https://graph.microsoft.com/v1.0/me/photo/$value`), das sich nur mit einem Zugriffstoken für Graph abrufen lässt. Bei `OIDC_PROVIDER=entra` übergeht Tutti diese Adresse deshalb ohne Warnung, es sei denn, `OIDC_GRAPH_PHOTO` holt das Foto ohnehin selbst (siehe oben).

Gravatar braucht die E-Mail-Adresse des Benutzers. Entra ID schickt den Claim `email` nur, wenn das Feld „E-Mail“ (`mail`) am Benutzer gefüllt ist und die App-Registrierung den optionalen Claim `email` im ID-Token anfordert. Fehlt die Adresse, bleibt es bei den Initialen. Alle Eigenheiten von Entra ID (E-Mail, Foto, Zustimmung) stehen gesammelt in [Besonderheiten von Microsoft Entra ID](anmeldung.md#besonderheiten-von-microsoft-entra-id).

Als „kein Bild“ zählt auch ein Claim `picture`, dessen Adresse nicht auf dem Host von `OIDC_ISSUER` liegt. Tutti ruft eine solche Adresse nie ab. Mit `GRAVATAR_FALLBACK=true` fragt es dann Gravatar, ohne den Fallback bleibt das bisherige Bild und das Log enthält eine Warnung. Microsoft Entra ID nennt im Claim immer sein Foto in Microsoft Graph (`https://graph.microsoft.com/v1.0/me/photo/$value`), das sich nur mit einem Zugriffstoken für Graph abrufen lässt. Bei `OIDC_PROVIDER=entra` übergeht Tutti diese Adresse deshalb ohne Warnung.

Gravatar braucht die E-Mail-Adresse des Benutzers. Entra ID schickt den Claim `email` nur, wenn das Feld „E-Mail“ (`mail`) am Benutzer gefüllt ist und die App-Registrierung den optionalen Claim `email` im ID-Token anfordert. Fehlt die Adresse, bleibt es bei den Initialen.

## Datenschutz beim Bild-Fallback

Der Import-Assistent liest Seiten zuerst über die Textebene und per Tesseract auf dem eigenen Server. Nur wenn `IMPORT_VISION_ENDPOINT` und `IMPORT_VISION_MODEL` gesetzt sind, schickt er bei Seiten, die er damit nicht zuordnen konnte, **den oberen Seitenbereich als Bild** an diesen Dienst, zusammen mit der Liste der bekannten Instrumente. Diese Bildausschnitte verlassen dann den Server. Setze den Fallback nur ein, wenn das für eure Noten und euren Dienst in Ordnung ist, am besten mit einem Endpunkt, den ihr selbst betreibt. Tutti bringt keinen Anbieter mit. Die Antwort ist nur ein Vorschlag, den die Prüfmaske als unsicher markiert. Bei Zeitüberschreitung, Fehler oder unbrauchbarer Antwort bleibt die Seite unsicher.
