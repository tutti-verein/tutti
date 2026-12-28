# Documentation

This is where you find out how Tutti is set up, operated, and developed further. The [README](../../README.md) describes the project, these pages go into the details. If you run Tutti yourself, start with the quick start.

- [Quick start](schnellstart.md): start Tutti with the app and PostgreSQL using Docker Compose, when the reverse proxy and the sign-in provider are already running
- [Features](funktionen.md): what Tutti can do, by sheet music and setlists, inventory, import, and groups, accounts, and operation
- [Roles and permissions](rollen-und-rechte.md): who may do what, how members are admitted, and what to do on an update
- [Operation with Docker](betrieb.md): Compose, rotating secrets, multiple instances, demo installation, image and releases
- [Structure and optional components](komponenten.md): what is required and which optional parts exist (Valkey, MCP server, multiple instances, metrics, image recognition), each with an example
- [Backup and updates](sicherung-und-updates.md): what is backed up, restoring, updates of Tutti, Postgres, and Valkey, schedule
- [Data protection for operators](datenschutz.md): what is encrypted, templates for measures and the record of processing activities, retention periods, encrypting backups, reporting route for data breaches
- [Bringing in members from another program](mitglieder-import.md): order of the import and structure of the workbook for earlier periods, honours, fees, and bank data
- [Bringing in the books of another program](buchhaltung-import.md): steps of the import, conversion from Commusic, and structure of the workbook for accounts, balances, and bookings
- [Table export](export.md): what the account export contains as XLSX and CSV, format, and all columns
- [Configuration](konfiguration.md): all environment variables
- [Setting up sign-in](anmeldung.md): PocketID, Microsoft Entra ID, Authentik, and Authelia
- [Profile pictures and image fallback](profilbilder.md): Gravatar and data protection for the image fallback of the import assistant
- [Metrics and logs](metriken-und-logs.md): Prometheus metrics, request ID, and log format
- [Development](entwicklung.md): start locally, commands, measure the hit rate of part recognition
- [MCP server](mcp.md): connect AI assistants through the Model Context Protocol, sign-in with OAuth, permissions, and tools
- [API](api/README.md): the JSON API under `/api/v1` for the native apps
- [Sign in to the API](api-anmelden.md): set up the native app at the provider (kept outside `api/` like the German page, which lives outside `docs/api/` because that folder is additionally licensed under CC0)
