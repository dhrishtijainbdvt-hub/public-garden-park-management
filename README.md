# Davangere Park and Garden Management

A bilingual (English/Kannada) Flask website for exploring Davangere parks, reporting
maintenance issues, suggesting improvements, and following repair progress. It uses
SQLite locally and can use hosted PostgreSQL in production; it cannot be hosted as a
static GitHub Pages site.

Municipality staff can cancel an invalid report with a required reason. The report
is retained for recordkeeping, removed from technician assignments, and its status
and cancellation reason are shown to the reporter when they track it.

## Run locally

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
$env:ADMIN_PASSWORD = "replace-with-a-private-password-of-at-least-12-characters"
$env:SECRET_KEY = python -c "import secrets; print(secrets.token_hex(32))"
python app.py
```

Open <http://127.0.0.1:5000>. The first run creates `data.db` and stores a hash of
`ADMIN_PASSWORD`; the password itself is never returned by an API. Change it later
from the municipality dashboard. Add technician accounts there too; technician
passwords must be at least 12 characters.

When running locally, the app also reads a Git-ignored `.env.local` file (for
example, one created by the Neon CLI). Tests and Render do not load this file.

If an existing database already has an administrator password hash, changing
`ADMIN_PASSWORD` does not overwrite it. Use the dashboard to change that password.

## Deploying the Flask app

Use a Python web host that supports persistent disks. Set the start command to:

```sh
gunicorn app:app
```

Configure these environment variables in the hosting provider's secret settings,
not in Git:

| Variable | Purpose |
| --- | --- |
| `SECRET_KEY` | Required on Render and in production: a long, random, stable Flask session-signing key. Keep it unchanged between restarts. |
| `ADMIN_PASSWORD` | Initial municipality password, at least 12 characters. Used only to initialize a new database. |
| `DATABASE_URL` | Optional PostgreSQL connection URL. When set, the app uses PostgreSQL instead of SQLite. Keep it private. |
| `DATABASE_PATH` | SQLite file path on persistent storage, for example `/var/data/data.db`; required in production when `DATABASE_URL` is not set. |
| `COOKIE_SECURE` | Set to `true` when the site is served over HTTPS. |
| `APP_ENV` | Set to `production`; Render is treated as production automatically. Production requires `SECRET_KEY` and enables secure cookies by default. |

For Render's free web service, use a hosted PostgreSQL provider and set its
connection URL as `DATABASE_URL` in the Render web service's environment settings.
Provider free tiers have limits and may pause or expire; review their terms and
configure backups. The app uses `DATABASE_URL` when present. Otherwise, attach a
persistent disk (for example, mounted at `/var/data`) and set
`DATABASE_PATH=/var/data/data.db`. Production startup fails clearly if neither
database setting is provided instead of silently creating a fresh database in
Render's temporary deploy directory. Render does not receive the local
`.env.local` file; add `DATABASE_URL` to the Render web service's environment
settings without committing or sharing its value. The app uses a bounded
PostgreSQL connection pool with a health check when borrowing connections.
Neon URLs are normalized to the pooled `-pooler` hostname, which Neon recommends
for web applications; the app's transaction-scoped queries are compatible with
Neon transaction pooling. If a database checkout times out, Render logs include
the sanitized endpoint hostname and pool statistics; Psycopg pool connection
errors are also logged at INFO level. Never share the `DATABASE_URL` value.
Municipality and technician dashboards poll every 15 seconds while visible and
do not overlap slow refreshes. The first request can still be slower after
Render's free web service or Neon's free compute has suspended.

Switching from SQLite to PostgreSQL does not automatically copy existing data.
Back up and migrate the SQLite database before switching if it is still available.
If it has already been lost, a new database cannot restore those records; check
the hosting provider's backups or snapshots.

Enable HTTPS before inviting users. The host must retain the database disk across
deploys/restarts, and you should schedule and test database backups. Do not put
`data.db`, passwords, session keys, or real citizen records in the public repository.
For a one-off SQLite backup, Python's online backup API can copy a live database:

```python
import sqlite3

with sqlite3.connect("data.db") as source, sqlite3.connect("data-backup.db") as backup:
    source.backup(backup)
```

## Privacy and safeguards

- Municipality and technician dashboards require server-side sessions. Technician
  passwords are hashed; dashboard write requests require a CSRF token.
- Citizens can submit reports and suggestions without an account. Report tracking
  requires both the report number and the submitting phone number.
- Names and phone numbers are not stored in browser local storage and are omitted
  from technician responses and the public repair gallery. Only authorized staff can
  retrieve the full complaint list.
- Public report and suggestion endpoints validate input and apply per-IP rate limits.
  Report photos are resized to JPEG in the browser and size-limited on the server.
- Report photos stay private by default. The submitter must opt in before the before
  and after repair photos can appear in the public gallery.
- The public gallery shows photos only for resolved repairs whose submitter opted in.
  Follow the municipality's data-retention and
  privacy requirements before using this with real citizen information.

These safeguards are an improvement, not a substitute for a production security and
privacy review. In particular, review access policies, backups, data retention,
account recovery, hosting proxy/rate-limit behavior, and applicable local privacy law.
Only publish verified park details; confirm facilities, hours, and accessibility with
the relevant authority before adding them to park listings. Have Kannada copy reviewed
by a fluent speaker before a public launch.

## Tests

```sh
python -m unittest discover -s tests -v
```
