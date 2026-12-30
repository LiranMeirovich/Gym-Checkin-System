# Gym Check-In & Subscription System

A check-in and subscription system built for a real local gym. Customers check in by scanning one QR code on the wall with their own phone; staff manage customers, plans and prices from an admin app; and a monthly billing report is generated, reviewed and emailed to the people who do the billing.

> **Status:** running as a pilot at the gym, on its own server; the official launch is on 1 January 2027. What comes next is in [`docs/follow-ups.md`](docs/follow-ups.md), and the full design is in the [design doc](<Gym Check-In & Subscription System — Design Doc.md>).

## What it does

**For customers, on their own phone (no app to install)**

- **Check-in:** scan the QR on the wall and tap once. A phone is linked once and stays signed in through a server-set cookie.
- **Sign-up:** new customers register themselves, or link their phone with a short code from the front desk.
- **Plans:** at the first check-in of each month they pick a monthly plan, single entry (also as a member's guest) or a 15-entry punch card, which can be shared with one partner.
- **Health form:** signed with a finger on the phone. Without a valid form there's no check-in, because the gym isn't insured without one. From the launch, a parent signs for an under-18 from an emailed link.

**For staff, in the browser**

- **Three roles:** instructors run the desk; managers also handle prices, plan corrections, reports and settings; the owner manages the managers. Every permission is checked on the server.
- **Dashboard:** the day's check-ins, health forms to review, and the state of the report and the backups.
- **Special groups** with their own prices and their own sections in the report.
- **Opening hours:** check-ins are refused while the gym is closed.
- **Activity log:** every staff change is recorded, and entries can't be changed or deleted.

**The monthly report**

- Built automatically on the 1st as Excel and PDF, and emailed to the manager.
- The manager can change an amount, with a reason, then approves it, and it goes out to the recipients.
- An approved report is locked, and past months always regenerate with the same amounts.

The UI is in Hebrew, right to left. Code, comments and docs are in English.

## Architecture

```mermaid
flowchart LR
    phone["Customer's phone"] --> cf["Cloudflare"]
    desk["Staff browser"] --> access["Cloudflare Access<br/>(email sign-in)"]
    access --> cf
    cf -- "tunnel, no open ports" --> public["Public app<br/>127.0.0.1:8001"]
    cf -- "tunnel, no open ports" --> admin["Admin app<br/>127.0.0.1:8000"]
    subgraph server["The gym's Linux server (Docker Compose, encrypted disk)"]
        public --> db[("SQLite<br/>encrypted with SQLCipher")]
        admin --> db
        admin --> jobs["Scheduled jobs:<br/>report, backups"]
    end
    jobs --> mail["Report by email"]
    jobs --> drive["Encrypted backups,<br/>copied off-site nightly"]
```

One codebase runs as two apps: an **admin** app for staff and a **public** app with only the customer pages. Admin routes are never registered on the public app. Each app serves its own React build and a JSON API under `/api`; the public build never contains admin code ([decision 0020](docs/decisions/0020-react-typescript-frontend-with-a-json-api.md)).

Some choices worth a look:

- **Two apps instead of one with hidden pages**, so the part phones can reach has no admin code to attack.
- **History is never overwritten.** Plan choices, prices and corrections are added as new rows, so an old report can always be explained ([decision 0025](docs/decisions/0025-plan-choices-are-append-only-rows.md)).
- **SQLite, encrypted as a whole file**, because one gym on one server doesn't need a database server ([decision 0048](docs/decisions/0048-sqlcipher-driver-raw-key-and-plain-dev.md)).
- **The admin app checks Cloudflare Access's signed token itself**, instead of trusting that every request came through the gate ([decision 0055](docs/decisions/0055-the-admin-app-behind-cloudflare-access-checks-its-token.md)).
- **Changes that came from the pilot**, such as a tap to confirm after customers were checked in by accident ([decision 0065](docs/decisions/0065-a-tap-checks-in-and-staff-cancel-mistaken-check-ins.md)).

## Tech stack

- **Backend:** Python 3.12, FastAPI, SQLAlchemy 2 and Alembic, SQLite with SQLCipher
- **Frontend:** React and TypeScript, Vite, React Router, TanStack Query, with API types generated from the backend
- **Operations:** Docker Compose on Ubuntu, Cloudflare Tunnel and Access, Tailscale, rclone
- **Quality:** pytest (over 1,600 tests), ruff, ESLint, Prettier, gitleaks, GitHub Actions

## Getting started

Requires [uv](https://docs.astral.sh/uv/) (it installs Python 3.12 itself) and [Node.js](https://nodejs.org/) 26 LTS.

```bash
uv sync                    # install dependencies into .venv
npm ci --prefix frontend   # install the frontend's exact locked packages
uv tool install pre-commit
pre-commit install         # run gitleaks, ruff, ESLint and Prettier on every commit
```

Create your local config from the template (on Windows PowerShell: `Copy-Item .env.example .env`):

```bash
cp .env.example .env
```

Create the database (and re-run after pulling changes that add migrations). The apps never create or upgrade it themselves, and refuse to start until it's up to date:

```bash
uv run alembic upgrade head
```

Build the frontend (both apps serve these files; re-run after frontend changes):

```bash
npm run build --prefix frontend
```

Run the apps:

```bash
uv run uvicorn app.admin.main:app --host 127.0.0.1 --port 8000
uv run uvicorn app.public.main:app --host 127.0.0.1 --port 8001
```

Never bind either app to `0.0.0.0`.

On the Linux server the apps run in Docker instead: see [Setting up the server](docs/server-setup.md) and [Running with Docker](docs/docker.md).

On a fresh database, open the admin app: `http://127.0.0.1:8000` in dev, or `https://admin.<domain>` (`GYM_ADMIN_HOSTNAME`) through Cloudflare Access in prod, where 127.0.0.1 answers only `/health` ([Running with Docker](docs/docker.md), "The admin app"). It asks for the gym's name and the owner's account (first-run setup). After that it opens on the lock screen: tap your name and enter your PIN. Do this right after installing, since until then anyone who can reach the admin app can become the owner.

## Configuration

Deployment config comes from `GYM_`-prefixed environment variables or a `.env` file in the folder the apps are started from. Real environment variables win. [`.env.example`](.env.example) lists every key with a comment. Both apps check the config when they start, and refuse to start if a value is invalid or the `.env` file has an unknown key. A blank value counts as unset. A misspelt *environment variable* can't be detected and is simply ignored, so double-check names set outside `.env` ([decision 0013](docs/decisions/0013-deployment-config-with-pydantic-settings.md)).

| Key | Default | Notes |
| --- | --- | --- |
| `GYM_ENVIRONMENT` | `prod` | `dev` or `prod` |
| `GYM_DATABASE_PATH` | `gym.db` | SQLite file. In `prod`, this and the two folders below must be absolute paths |
| `GYM_DATABASE_KEY` | none | Encrypts the whole database file, 64 hex digits; without it in `dev`, the database is a plain file. Losing it loses the data and every backup; required in `prod` |
| `GYM_REPORTS_DIR` | `reports` | Folder for the monthly reports |
| `GYM_BACKUPS_DIR` | `backups` | Folder for the encrypted backups |
| `GYM_BACKUP_PASSWORD` | none | Encrypts every backup, at least 32 characters; without it in `dev`, no backups are made; required in `prod` |
| `GYM_TIMEZONE` | `Asia/Jerusalem` | Timezone used to show times; timestamps are stored in UTC |
| `GYM_PUBLIC_HOSTNAME` | none | Bare hostname phones reach the public app on; the wall QR opens `https://<it>/c`; required in `prod` |
| `GYM_ADMIN_HOSTNAME` | none | Bare hostname staff reach the admin app on, behind Cloudflare Access; in `prod` the admin app answers only to it (and `127.0.0.1` / `localhost` for checks on the server); required in `prod` |
| `GYM_ACCESS_TEAM_DOMAIN` | none | The Cloudflare Access team domain, `<team>.cloudflareaccess.com`; required in `prod` |
| `GYM_ACCESS_AUD` | none | The admin app's Access application's Audience (AUD) tag, 64 hex digits; in `prod` every admin request but `/health` needs Access's signed token for it; required in `prod` |
| `GYM_SECRET_KEY` | random per run in `dev` | Signs the admin app's CSRF tokens; at least 32 characters; required in `prod` (both apps and `alembic` read it). Generate with `uv run python -c "import secrets; print(secrets.token_urlsafe(32))"` |
| `GYM_SMTP_HOST`, `GYM_SMTP_PORT`, `GYM_SMTP_USER`, `GYM_SMTP_PASSWORD` | none (port `587`) | The mail server for reports and parents' links; without it in `dev`, emails are saved in `outbox/`; required in `prod` |
| `GYM_LAUNCH_MONTH` | none | Temporary, for a pilot before the launch: the launch month, `YYYY-MM` ([decision 0060](docs/decisions/0060-pilot-punch-cards-end-before-the-launch.md)) |

### Gym settings

Values the manager edits in the app live in the database's `settings` table instead, one row per key ([decision 0014](docs/decisions/0014-settings-table-after-database-foundation.md), [decision 0016](docs/decisions/0016-gym-settings-in-a-key-value-table.md)). Every key, with its type, default and validation, is defined in `GymSettings` (`app/core/gym_settings.py`); a key with no row uses its default. Adding a setting means adding a field there, with no migration.

| Key | Default | Notes |
| --- | --- | --- |
| `gym_name` | not set | 1–100 characters; filled in at first-run setup |
| `manager_email` | not set | Gets the monthly report to approve |
| `report_recipients` | empty | Get the report after approval |
| `lock_screen_minutes` | `5` | 1–60 minutes without activity before a manager's session locks |
| `instructor_lock_screen_minutes` | `60` | 1–720 minutes without activity before an instructor's session locks |

The SMTP password and other secrets are never stored here.

### Staff logins

Staff log in on the lock screen with a 6–12 digit PIN ([decision 0018](docs/decisions/0018-staff-pins-and-the-permission-map.md)). A session lives in the `gym_staff` cookie and the `staff_sessions` table (token hash only); it ends on Lock, after the role's idle time, after 12 hours, or when the staff member is deactivated. Every admin request that changes something is protected against CSRF by an origin check and a signed per-session token (the React app keeps it in memory and sends it as the `X-CSRF-Token` header), and the admin app answers only to its own hostname, `127.0.0.1` and `localhost` ([decision 0019](docs/decisions/0019-staff-sessions-csrf-and-lock-times.md)).

## Development

```bash
uv run pytest              # tests
uv run ruff check .        # lint
uv run ruff format .       # format
```

For frontend work, run the backend as above, then a Vite dev server with live reload; it proxies `/api` to the backend:

```bash
npm run dev:admin --prefix frontend    # http://127.0.0.1:5173 → admin app on 8000
npm run dev:public --prefix frontend   # http://127.0.0.1:5174 → public app on 8001
npm run typecheck --prefix frontend    # TypeScript
npm run lint --prefix frontend         # ESLint
npm run format --prefix frontend       # Prettier
```

The frontend's API types are generated from the backend's Pydantic schemas. After changing an `/api` route or schema, regenerate and commit them:

```bash
npm run api:types --prefix frontend
```

CI runs the Python lint, format check and tests, the frontend type-check, lint, format check, builds and API types check, a Docker image build, and a gitleaks scan of the full history on every pull request. A pull request that only changes docs runs just the scan.

### Database and migrations

The schema lives in SQLAlchemy models in `app/core/models/` and changes only through Alembic migrations in `migrations/versions/`:

```bash
uv run alembic revision --autogenerate -m "add customers"   # draft a migration from model changes
uv run alembic upgrade head                                  # apply it
```

Generated migrations are drafts: review each one by hand (the [`/migration`](.claude/skills/migration/SKILL.md) skill lists what to check). Foreign keys are switched off while migrations run and checked before the upgrade commits, so a schema change can't silently break or cascade-delete related rows ([decision 0015](docs/decisions/0015-database-access-and-migration-conventions.md)). Tests fail if the models and migrations disagree. In production, stop both apps and back up the database before upgrading; `scripts/deploy.sh` is the update script for the server.

## Project layout

```
app/core     shared logic: database, models, plan and price rules, reports, email
app/admin    the staff app
app/public   the customer app (phone pages)
frontend/    React + TypeScript: src/admin and src/public build separately
migrations/  Alembic database migrations
tests/
scripts/     the server's update script and scheduled off-site copy
docs/        server setup, Docker, follow-ups
docs/decisions/   decision records: why each technical choice was made
```

## Security and data

This repository is public. It contains no real customer data and no secrets: tests use made-up data, secrets come from environment variables, and gitleaks blocks commits that contain anything that looks like a key. Each gym runs its own installation, configured through settings; nothing gym-specific is in the code. See [decision 0007](docs/decisions/0007-public-repository-rules.md).

## Built with Claude Code

This project is built with [Claude Code](https://claude.com/claude-code): Claude writes the code, and the developer owns the architecture, the decisions and the review ([decision 0012](docs/decisions/0012-claude-builds-developer-supervises.md)). The developer works with the gym's manager on what to build, approves every plan before it's built, and runs the server. The working rules and workflow are public: [`CLAUDE.md`](CLAUDE.md) sets the rules, `.claude/skills/` holds the workflow commands (start a feature, record a decision, explain changes, finish a feature), and every significant choice is recorded in [`docs/decisions/`](docs/decisions/).
