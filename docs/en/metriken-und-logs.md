# Metrics and logs

**Metrics.** With `METRICS_ENABLED=true`, `GET /metrics` serves metrics in Prometheus format. The endpoint does **not belong on the internet**: add a rule in the reverse proxy that answers `/metrics` from outside with `404`, and have Prometheus query the app directly in the internal network (or additionally protect the path with `METRICS_TOKEN`).

| Metric | Content |
|---|---|
| `tutti_http_requests_total{method,route,status}` | Requests by method, route template (`/g/{slug}/scores`, never the real path), and status. Unknown paths share `route="unmatched"` |
| `tutti_http_request_duration_seconds` | Duration per method and route template (histogram) |
| `tutti_db_pool_connections{state}` | Connection pool: `checked_out`, `overflow`, `size` |
| `tutti_import_jobs{status}` | Import assistant jobs by status. `queued` is the length of the queue |
| `tutti_import_oldest_queued_age_seconds` | Age of the oldest waiting job, `0` when the queue is empty |
| `tutti_import_pages_processed_total`, `tutti_import_jobs_failed_total` | Pages processed and jobs failed in this process (combine across instances with `sum(rate(…))`) |
| `tutti_idp_calls_total{source,purpose,outcome}` | Calls of this process to the sign-in provider. `source`: `api` (token check) or `web` (login). `purpose`: `discovery`, `jwks`, `userinfo`, `token`, `login`, `callback`. `outcome`: `ok`, `error` (unreachable, 5xx, 408, 429, or unusable response), `timeout`, `rejected` (the IdP answered but rejected the token or the sign-in, e.g. canceled or used twice; not an outage), or `skipped` (not asked during the pause after an error). `web` counts started and completed logins, not every single call to the IdP |
| `tutti_storage_bytes` | Booked storage of all accounts combined |

**Alert on sign-in service outage.** If errors at the IdP rise, new users can no longer sign in, existing sessions keep working (see [Sign-in service outage](betrieb.md#outage-of-the-sign-in-service)). Example for Prometheus:

```yaml
- alert: AnmeldedienstNichtErreichbar
  expr: sum(rate(tutti_idp_calls_total{outcome=~"error|timeout"}[5m])) > 0
  for: 5m
```

In normal operation the rate is close to 0, because discovery and keys are fetched only daily and hourly respectively. `skipped` does not count as an error.

No label contains names, email addresses, or short names of groups, consumption per account is in the app's statistics. The registry is per process: with several uvicorn workers or a separate import worker, each process shows only its own counters, the values from the database apply everywhere.

**Logs.** Every response carries the `X-Request-Id` header. If the reverse proxy already sends one (8 to 64 characters of letters, digits, `.`, `_`, `-`), the app adopts it. With `LOG_FORMAT=json`, the app writes its logs (logger `tutti…`, from INFO) as JSON lines with `time`, `level`, `logger`, `message`, `request_id`, and `error` for errors. If an entry in the history of an object cannot be displayed, the log says `Details of history entry … left out` with its id, without any content; the page then only shows what happened. The uvicorn access logs stay in the usual format (the path of the calendar subscription appears as `/calendar/***.ics`, the token never shows up in logs or metrics, see [Calendar subscription](betrieb.md#calendar-subscription)), with `ACCESS_LOG_CLIENT_IPS=false` without the caller's address. The reverse proxy writes its own access log, where the address must be turned off separately, and where the full token of the calendar subscription is part of the path.
