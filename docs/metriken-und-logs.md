# Metriken und Logs

**Metriken.** Mit `METRICS_ENABLED=true` liefert `GET /metrics` Metriken im Prometheus-Format. Der Endpunkt gehört **nicht ins Internet**: Lege im Reverse-Proxy eine Regel an, die `/metrics` von außen mit `404` beantwortet, und lass Prometheus die App im internen Netz direkt abfragen (oder schütze den Pfad zusätzlich mit `METRICS_TOKEN`).

| Metrik | Inhalt |
|---|---|
| `tutti_http_requests_total{method,route,status}` | Anfragen nach Methode, Routenvorlage (`/g/{slug}/scores`, nie der echte Pfad) und Status. Unbekannte Pfade teilen sich `route="unmatched"` |
| `tutti_http_request_duration_seconds` | Laufzeit je Methode und Routenvorlage (Histogramm) |
| `tutti_db_pool_connections{state}` | Verbindungspool: `checked_out`, `overflow`, `size` |
| `tutti_import_jobs{status}` | Aufträge des Import-Assistenten je Status. `queued` ist die Länge der Warteschlange |
| `tutti_import_oldest_queued_age_seconds` | Alter des ältesten wartenden Auftrags, `0` bei leerer Warteschlange |
| `tutti_import_pages_processed_total`, `tutti_import_jobs_failed_total` | Verarbeitete Seiten und fehlgeschlagene Aufträge dieses Prozesses (über Instanzen mit `sum(rate(…))` zusammenfassen) |
| `tutti_idp_calls_total{source,purpose,outcome}` | Aufrufe dieses Prozesses beim Anmeldeanbieter. `source`: `api` (Token-Prüfung) oder `web` (Login). `purpose`: `discovery`, `jwks`, `userinfo`, `token`, `login`, `callback`. `outcome`: `ok`, `error` (nicht erreichbar, 5xx, 408, 429 oder unbrauchbare Antwort), `timeout`, `rejected` (der IdP hat geantwortet, aber das Token oder die Anmeldung abgelehnt, z. B. abgebrochen oder doppelt benutzt; kein Ausfall) oder `skipped` (in der Pause nach einem Fehler nicht gefragt). `web` zählt gestartete und abgeschlossene Logins, nicht jeden einzelnen Aufruf beim IdP |
| `tutti_storage_bytes` | Gebuchter Speicher aller Konten zusammen |

**Alarm bei Ausfall des Anmeldedienstes.** Steigen die Fehler beim IdP, melden sich neue Nutzer nicht mehr an, bestehende Sitzungen laufen weiter (siehe [Ausfall des Anmeldedienstes](betrieb.md#ausfall-des-anmeldedienstes)). Beispiel für Prometheus:

```yaml
- alert: AnmeldedienstNichtErreichbar
  expr: sum(rate(tutti_idp_calls_total{outcome=~"error|timeout"}[5m])) > 0
  for: 5m
```

Im Normalbetrieb liegt die Rate nahe 0, weil Discovery und Schlüssel nur täglich bzw. stündlich geholt werden. `skipped` zählt nicht als Fehler.

In keinem Label stehen Namen, E-Mail-Adressen oder Kurznamen von Gruppen, Verbrauch je Konto steht in der Statistik der App. Die Registry gilt je Prozess: Mit mehreren uvicorn-Workern oder einem eigenen Import-Worker zeigt jeder Prozess nur seine eigenen Zähler, die Werte aus der Datenbank gelten überall.

**Logs.** Jede Antwort trägt den Header `X-Request-Id`. Schickt der Reverse-Proxy schon einen (8 bis 64 Zeichen aus Buchstaben, Ziffern, `.`, `_`, `-`), übernimmt die App ihn. Mit `LOG_FORMAT=json` schreibt die App ihre Logs (Logger `tutti…`, ab INFO) als JSON-Zeilen mit `time`, `level`, `logger`, `message`, `request_id` und bei Fehlern `error`. Lässt sich ein Eintrag im Verlauf eines Objekts nicht darstellen, steht `Details of history entry … left out` mit seiner Id im Log, ohne Inhalte; die Seite zeigt dann nur, was geschah. Die Zugriffslogs von uvicorn bleiben im üblichen Format (der Pfad des Kalender-Abos steht als `/calendar/***.ics`, das Token erscheint nie in Logs und Metriken, siehe [Kalender-Abo](betrieb.md#kalender-abo)), mit `ACCESS_LOG_CLIENT_IPS=false` ohne die Adresse des Aufrufers. Der Reverse-Proxy schreibt sein eigenes Zugriffslog, dort muss die Adresse getrennt abgeschaltet werden, und dort steht auch das volle Token des Kalender-Abos im Pfad.
