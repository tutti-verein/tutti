# Dokumentation

Hier steht, wie Tutti eingerichtet, betrieben und weiterentwickelt wird. Das [README](../README.md) beschreibt das Projekt, diese Seiten gehen in die Einzelheiten. Wer Tutti selbst betreibt, beginnt mit dem Schnellstart.

- [Schnellstart](schnellstart.md): Tutti mit App und PostgreSQL per Docker Compose starten, wenn Reverse-Proxy und Anmeldeanbieter schon laufen
- [Funktionen](funktionen.md): was Tutti kann, nach Noten und Setlists, Inventar, Import sowie Gruppen, Konten und Betrieb
- [Rollen und Rechte](rollen-und-rechte.md): wer was darf, wie Mitglieder aufgenommen werden und was bei einem Update zu tun ist
- [Betrieb mit Docker](betrieb.md): Compose, Secrets rotieren, mehrere Instanzen, Demo-Installation, Image und Releases
- [Aufbau und optionale Komponenten](komponenten.md): was Pflicht ist und welche optionalen Teile es gibt (Valkey, MCP-Server, mehrere Instanzen, Metriken, Bilderkennung), jeweils mit Beispiel
- [Sicherung und Updates](sicherung-und-updates.md): was gesichert wird, Zurückspielen, Updates von Tutti, Postgres und Valkey, Zeitplan
- [Datenschutz für Betreiber](datenschutz.md): was verschlüsselt ist, Vorlagen für Maßnahmen und Verzeichnis der Verarbeitungstätigkeiten, Löschfristen, Backups verschlüsseln, Meldeweg bei Datenpannen
- [Mitglieder aus einem anderen Programm übernehmen](mitglieder-import.md): Reihenfolge des Imports und Aufbau der Arbeitsmappe für frühere Zeiträume, Ehrungen, Beiträge und Bankdaten
- [Buchungen aus einem anderen Programm übernehmen](buchhaltung-import.md): Ablauf des Imports, Umwandlung aus Commusic und Aufbau der Arbeitsmappe für Konten, Bestände und Buchungen
- [Tabellenexport](export.md): was der Kontoexport als XLSX und CSV enthält, Format und alle Spalten
- [Konfiguration](konfiguration.md): alle Umgebungsvariablen
- [Anmeldung einrichten](anmeldung.md): PocketID, Microsoft Entra ID, Authentik und Authelia
- [Profilbilder und Bild-Fallback](profilbilder.md): Gravatar und der Datenschutz beim Bild-Fallback des Import-Assistenten
- [Metriken und Logs](metriken-und-logs.md): Prometheus-Metriken, Request-Id und Logformat
- [Entwicklung](entwicklung.md): lokal starten, Befehle, Trefferquote der Stimmenerkennung messen
- [MCP-Server](mcp.md): KI-Assistenten über das Model Context Protocol anbinden, Anmeldung per OAuth, Rechte und Tools
- [API](api/README.md): die JSON-API unter `/api/v1` für die nativen Apps
- [API anmelden](api-anmelden.md): die native App am Anbieter einrichten (liegt außerhalb von `api/`, weil dort alles zusätzlich unter CC0 steht)
