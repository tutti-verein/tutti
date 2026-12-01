# Profilbilder und Bild-Fallback

## Profilbilder von Gravatar

Manche Anbieter liefern kein Profilbild, Microsoft Entra ID zum Beispiel nie. Mit `GRAVATAR_FALLBACK=true` fragt Tutti dann bei jedem Login [Gravatar](https://gravatar.com) nach dem Bild zur E-Mail-Adresse des Benutzers. Der Abruf läuft auf dem Server, der Browser spricht nie mit Gravatar. Gravatar erfährt dabei bei jedem Login den SHA-256-Hash der E-Mail-Adresse und die Adresse des Servers. Wer die Funktion einschaltet, nennt das in seiner Datenschutzerklärung. Deshalb ist sie standardmäßig aus.

Es gelten dieselben Grenzen wie beim Bild des Anbieters: feste Adresse `www.gravatar.com`, keine Weiterleitungen, höchstens 1 MB, nur PNG, JPEG oder WebP. Hat die Adresse kein Gravatar, löscht Tutti ein gespeichertes Bild und zeigt die Initialen. Ist Gravatar nicht erreichbar, bleibt das bisherige Bild. Ein Bild des Anbieters geht immer vor.

## Datenschutz beim Bild-Fallback

Der Import-Assistent liest Seiten zuerst über die Textebene und per Tesseract auf dem eigenen Server. Nur wenn `IMPORT_VISION_ENDPOINT` und `IMPORT_VISION_MODEL` gesetzt sind, schickt er bei Seiten, die er damit nicht zuordnen konnte, **den oberen Seitenbereich als Bild** an diesen Dienst, zusammen mit der Liste der bekannten Instrumente. Diese Bildausschnitte verlassen dann den Server. Setze den Fallback nur ein, wenn das für eure Noten und euren Dienst in Ordnung ist, am besten mit einem Endpunkt, den ihr selbst betreibt. Tutti bringt keinen Anbieter mit. Die Antwort ist nur ein Vorschlag, den die Prüfmaske als unsicher markiert. Bei Zeitüberschreitung, Fehler oder unbrauchbarer Antwort bleibt die Seite unsicher.
