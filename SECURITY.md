# Bazzar Terminal — Security model

Single-user **desktop** app. The FastAPI sidecar binds **127.0.0.1** only.
Renderer-to-sidecar calls use a **per-launch bearer token** when Electron
provides one; without Electron the documented development fallback is open
loopback. The login screen is a desktop gate, not network authentication.

## Secret storage

- `.env` is git-ignored; `.env.example` contains placeholders only.
- Kite session/access tokens and API secrets live in the **OS keyring**
  (`backend/kite_auth.py`), never in DuckDB, logs, JSON status, or git.
- OpenAlgo/broker credentials come from the operator's local configuration.
- Diagnostics never include `.env`, keyring dumps, or the DuckDB file.
- Do not commit real provider responses containing credentials or account
  identifiers. Market symbols and local paths are not treated as secrets but
  can remain in operational logs.

## Logging and diagnostics

`logs/bazzar.log` uses a rotating 5 MB active file plus five backups (about
30 MB maximum). Console and file handlers redact Authorization,
access/request-token and API-secret assignments, including escaped JSON.
Request-ID middleware binds an id and does not log authorization headers.
Never intentionally log credentials or raw provider responses containing
them; caught exception messages must follow the same rule.

`GET /api/v1/system/diagnostics` is bearer protected. Its ZIP contains
status/health JSON, migrations, the latest 100 scheduler/data-quality rows,
and at most 2,000 lines / 1 MB per recognized rotated log. A recursive scrub
redacts credential assignments and exact configured token/secret and Kite
keyring values before each entry is written. Review a bundle before sharing:
non-secret symbols, local paths, and operational metadata remain by design.
No `.env`, keyring export, or DuckDB database is included.

## Network and Electron boundary

- Sidecar listens on loopback only; no remote exposure or telemetry.
- CORS is limited to the Vite development origins and Electron's `null`
  origin; the bearer token is the actual request gate.
- Electron uses context isolation and a small preload IPC allowlist
  (`window.bazzar`). External navigation is restricted to explicitly allowed
  provider/login/update URLs.
- Do not expose the sidecar through a public reverse proxy. A public proxy
  would need its own authentication, TLS, CSRF/origin review, and threat
  model; that deployment is not supported.

## Supply chain and updates

Dependencies are pinned where practical and installed from the configured
registry. Run the offline test suite, lint, and build before packaging.
P9-B produces SHA-512 sidecars for release artifacts; these are checksums,
not signatures. The update mechanism is a notification-only localhost
manifest check, not an auto-updater. P11-B owns v2.0.0 release/signing and
final hosted-manifest documentation.

## Reporting a security issue

Do not open a public issue containing a secret or personal broker data.
Rotate any accidentally exposed token immediately, remove it from shell
history and diagnostics, and report a minimal reproduction privately to the
repository maintainer.
