# Running with Docker

How the two apps run on the server: one image, started twice by Docker Compose ([decision 0052](decisions/0052-package-the-apps-as-one-docker-image.md)). Development stays on Windows without Docker (README, "Getting started").

Setting up the machine itself (the OS, the domain, the off-site backups) is in [Setting up the server](server-setup.md), which sends you here for the Docker part.

This is for a **Linux** host. The services use the host network, so the apps listen on the server's own `127.0.0.1:8000` (admin) and `127.0.0.1:8001` (public), exactly as without Docker, and `cloudflared` reaches them there. Docker Desktop on Windows or a Mac doesn't give containers the host's network by default, so the apps can't be reached from the PC there; turning on its "Enable host networking" setting (Settings → Resources → Network) makes them reachable at the same addresses, for a local test.

Every command below runs in the checkout's folder, next to `compose.yaml`.

## What lives where

| What | On the host | In the container |
| --- | --- | --- |
| Code and both React builds | the image (`gym:latest`) | `/app` |
| Secrets and the hostname | `.env` next to `compose.yaml` | environment variables |
| The tunnel's token | `cloudflared/token` | `/etc/cloudflared/token`, `cloudflared` only |
| The off-site copy's config (Google Drive access) | `rclone/` (or `RCLONE_CONFIG_DIR`) | `/config/rclone`, `offsite` only |
| Database, `reports/`, `backups/` | `./data` (or `DATA_DIR`) | `/data` |
| The logo and background | `./branding` (or `BRANDING_DIR`) | `/app/branding`, read-only |

Rebuilding or replacing the image never touches the data. Compose sets the three data paths itself (`/data/gym.db`, `/data/reports`, `/data/backups`); `.env` must not set `GYM_DATABASE_PATH`, `GYM_REPORTS_DIR` or `GYM_BACKUPS_DIR` (compose's values win anyway).

The app runs as uid **10001**, not root, and can write only to `/data`.

## First install

1. Make sure Docker starts at boot (most installs do this already; this makes sure):
   ```bash
   sudo systemctl enable --now docker
   ```
   Then clone the repository and `cd` into it.
2. Create the data folder, owned by the app's user. Without this, Docker creates it owned by root and the apps can't write to it:
   ```bash
   mkdir -p data branding && sudo chown 10001:10001 data
   ```
   To keep the data elsewhere (another disk), put `DATA_DIR=/srv/gym/data` in `.env` (and `BRANDING_DIR` for the logo); the apps ignore those two names.
3. Put the logo in `branding/` as `logo.jpg` if the gym has one, and the phone pages' background tile as `background.jpg` (decision 0034). Both are optional.
4. Create `.env` from `.env.example` with prod values: `GYM_ENVIRONMENT=prod`, `GYM_DATABASE_KEY`, `GYM_BACKUP_PASSWORD`, `GYM_SECRET_KEY`, `GYM_PUBLIC_HOSTNAME`, `GYM_ADMIN_HOSTNAME`, `GYM_ACCESS_TEAM_DOMAIN`, `GYM_ACCESS_AUD` and `GYM_SMTP_*`. The two Access values come from the admin app's Access application: make it first ("The admin app" below, step 1). Leave out the three data paths. Keep a copy of the database key and the backup password off the machine: a restore needs both.
   ```bash
   chmod 600 .env
   ```
5. Set up the tunnel and its token file: "The tunnel" below, steps 1–3. `docker compose up -d` starts `cloudflared` too and refuses to start it without the token file.
6. Build the image, create the database, start both apps and the tunnel:
   ```bash
   docker compose build
   docker compose run --rm admin alembic upgrade head
   docker compose up -d
   ```
7. Check both apps are healthy (`docker compose ps` shows `healthy` within about a minute) and the tunnel connected ("The tunnel", step 4). Then add the admin app's route ("The admin app", steps 3–4) and do the first-run setup through it at once (README, "Getting started"): until then, anyone the Access policy lets in could create the owner account.

With the Docker service enabled (step 1), `restart: unless-stopped` brings all three back after a reboot, so nothing else is needed. `docker compose stop` gives a running backup or report up to 60 seconds to finish before the app is killed.

## The tunnel

A third service, `cloudflared`, runs the named Cloudflare Tunnel ([decision 0053](decisions/0053-server-setup-os-domain-tunnel-and-off-site-backups.md)). It connects out to Cloudflare, so the server opens no ports. Its routes live in the Cloudflare dashboard, not here.

1. In the Cloudflare dashboard: **Networking → Tunnels → Create a tunnel**, type *cloudflared*. Don't run the install command it shows; copy only the token in it (after `--token`), and keep a copy off the machine with the other keys. Never paste it into a chat or a ticket: anyone holding it can run the tunnel and receive its traffic.
2. Add the route: `checkin.<domain>` → service **HTTP**, `127.0.0.1:8001`. The admin app's route comes later, after its Access application ("The admin app" below).
3. Put the token in its own file, readable only by the image's user (uid 65532):
   ```bash
   mkdir -p cloudflared && install -m 600 /dev/null cloudflared/token && nano cloudflared/token
   sudo chown 65532:65532 cloudflared/token
   ```
   It's kept out of `.env` so the apps never see it, and `cloudflared` sees nothing else. To keep it elsewhere, set `CLOUDFLARED_TOKEN_FILE` in `.env`.
4. `docker compose up -d`, then `docker compose logs cloudflared` shows "Registered tunnel connection" (usually four), and the dashboard shows the tunnel *Healthy*.

If the token leaks, refresh it in the dashboard (or delete the tunnel and make a new one), replace the file's contents with `sudo nano cloudflared/token` (it belongs to uid 65532 now), then `docker compose restart cloudflared`. `cloudflared`'s metrics listen on `127.0.0.1:20241` only.

## The admin app

Staff reach the admin app at `admin.<domain>` from any computer, through the same tunnel, behind Cloudflare Access ([decision 0055](decisions/0055-the-admin-app-behind-cloudflare-access-checks-its-token.md)). Access asks for an email sign-in first; only then does the staff PIN login show. The app also checks the token Access signs on every request and refuses (403) any request without a valid one, so a mistake in the dashboard leaves it closed, not open. `/health` is the one exception, for Docker's health check on the server.

1. **The Access application**, in the Cloudflare dashboard under **Zero Trust** (being renamed **Cloudflare One**). It belongs to the account, not to the domain: it's in the sidebar of the account's home, not inside the domain's pages. Cloudflare keeps moving its menus: if a name below is gone, look for the nearest one.
   - The first time, **Get started** sets up Zero Trust: a **team name** (it becomes the team domain, `<team>.cloudflareaccess.com`, the address of the sign-in page staff see) and the **Free** plan (up to 50 users). Free still asks for a payment card, charged only above the free limits. Skip the device client (WARP / Cloudflare One Client): nothing is installed on the PCs.
   - **Login methods** (**Integrations → Identity providers**, or **Settings → Authentication** in older layouts): add **One-time PIN** (Cloudflare emails a code; nothing else to set up).
   - **Access controls → Applications → Add an application → Self-hosted**: name it (e.g. "Gym admin"), domain `admin.<domain>`, **session duration 1 month** (the desk PC rarely sees the sign-in; the staff PIN and auto-lock still guard each session), login method One-time PIN only.
   - Its policy: action **Allow**, include **Emails**: the owner's, each manager's who uses their own computer, and the gym's Google account (used at the desk PC). Nobody else gets in, whatever they type: Cloudflare shows the code screen for any address but emails a code only to listed ones.
   - Copy the application's **Audience (AUD) tag** (64 hex digits, in the application's own settings; not its Application ID) and the **team domain**: the **Full domain** on Zero Trust's **Team domain** settings, `<team>.cloudflareaccess.com`, not the gym's domain.
2. **`.env`**: put in both values and the hostname (edit it yourself, not through Claude: `.env` holds the keys), then `docker compose up -d --force-recreate --wait admin public` so the apps read them:
   ```
   GYM_ADMIN_HOSTNAME=admin.<domain>
   GYM_ACCESS_TEAM_DOMAIN=<team>.cloudflareaccess.com
   GYM_ACCESS_AUD=<the AUD tag>
   ```
   None is a secret: they only tell the app whose signature to accept.
3. **The route**, only after step 1: in the tunnel's routes (**Networks → Tunnels** → the tunnel), **Add a route → Published application**: `admin.<domain>` → service **HTTP** (not HTTPS: this leg stays on the server, and the app speaks plain HTTP; the browser's leg is https through Cloudflare), `127.0.0.1:8000`.
4. **Check it**:
   - In a private browser window, `https://admin.<domain>` shows Cloudflare's sign-in page, not the app. After the emailed code, it shows the lock screen (or first-run setup).
   - On the server, the app itself refuses a request without Access's token: `curl -s -H 'Host: admin.<domain>' http://127.0.0.1:8000/` prints `Cloudflare Access required`.
   - `https://checkin.<domain>/api/session` is not the admin app (the public app has no such route).

**Adding or removing someone**: edit the application's policy. When someone leaves, also revoke their sign-in (Zero Trust → **My Team → Users**, or the application's **Revoke existing tokens**) and deactivate their staff account; either one keeps them out.

**Everyone gets "Cloudflare Access required"** after Cloudflare's sign-in: the AUD tag or team domain in `.env` doesn't match the application. To see which, copy the `CF_Authorization` cookie's value in the browser's developer tools (Application → Cookies) and decode its middle part in that tab's Console: `JSON.parse(atob("<value>".split('.')[1].replace(/-/g,'+').replace(/_/g,'/')))`. `aud` must equal `GYM_ACCESS_AUD`, and `iss` must be `https://` followed by `GYM_ACCESS_TEAM_DOMAIN`. The cookie is a month's sign-in: don't paste it anywhere else. Fix `.env`, then recreate the apps as in step 2. **"Cloudflare Access unavailable"** (503): the app couldn't fetch Cloudflare's signing keys; `docker compose logs admin` shows it, and it recovers on its own once Cloudflare is reachable.

## The rate limit

One Cloudflare rule slows down anyone guessing link codes or flooding the sign-up, health form and parent pages ([decision 0068](decisions/0068-rate-limits-at-cloudflare-and-a-daily-limit-on-parent-emails.md)). The Free plan allows one such rule, with these times fixed at 10 seconds.

1. In the Cloudflare dashboard, open the **domain** → **Security → Security rules** (in older layouts **Security → WAF → Rate limiting rules**) → **Create rule → Rate limiting rule**. If a rule already exists there, stop: the Free plan has room for one only.
2. Name it "Public forms", choose **Edit expression** and paste:
   ```
   (http.request.uri.path in {"/api/link" "/api/sign-up" "/api/health-form" "/api/health-form/for-parent" "/api/health-form/for-parent/resend" "/api/parent/form" "/api/parent/sign"})
   ```
3. Count by **IP**, **10** requests per **10 seconds**; action **Block**, for **10 seconds**. Leave the response as it is, then **Deploy**.
4. Check it from any computer with bash (Git Bash on Windows). It sends 30 empty requests, which the app refuses, so nothing is saved:
   ```bash
   for i in $(seq 30); do curl -s -o /dev/null -w "%{http_code} " -d "" https://checkin.<domain>/api/parent/form; done; echo
   ```
   It prints `403` (the app's refusal), then `429` (Cloudflare's block). Cloudflare counts with a short delay, so the first `429` may come after more than 10. After 10 seconds without requests it's `403` again. Only `403`s: the rule isn't deployed, or its paths don't match.

Check-in isn't in the rule on purpose: every phone on the gym's Wi-Fi shares one IP. A new public route that needs no login must be added to the expression by hand.

## Email

The apps send the monthly report, and parents' links to sign an under-18's health form ([decision 0067](decisions/0067-a-parent-signs-an-under-18s-health-form-from-an-emailed-link.md)), through Gmail's SMTP with a Google account the gym owns, its main one or one used only for sending ([decision 0045](decisions/0045-report-delivery-steps-email-and-the-scheduled-job.md)). Prod refuses to start without `GYM_SMTP_HOST`, `GYM_SMTP_USER` and `GYM_SMTP_PASSWORD` (`GYM_SMTP_PORT` defaults to 587).

1. In that account, turn on 2-Step Verification, then create an app password at myaccount.google.com/apppasswords (e.g. "gym server"). Google shows 16 letters once.
2. In `.env`:
   ```
   GYM_SMTP_HOST=smtp.gmail.com
   GYM_SMTP_PORT=587
   GYM_SMTP_USER=<the sending account's Gmail address>
   GYM_SMTP_PASSWORD=<the 16 letters, no spaces>
   ```
3. `docker compose up -d --force-recreate admin public` so the apps read it.
4. In the admin app's Settings, set the manager's email and the report recipients.

The app password can send and read that account's mail, so `.env` guards it like the database key. Revoking it in the Google account cuts the server off at once; make a new one and replace it in `.env`. Only failed sends are logged (`docker compose logs admin`); a sent report shows on the dashboard's report card.

## Updating

```bash
scripts/deploy.sh
```

It runs these, in this order, and stops at the first failure ([Setting up the server](server-setup.md), "Deploying updates", has what to do then):

```bash
git pull --ff-only origin main
docker compose build
docker compose stop admin public
docker compose run --rm admin python -c "from app.core import backups; print(backups.make().name)"
docker compose run --rm admin alembic upgrade head
docker compose up -d --wait
```

It refuses to run off `main`, with local changes or untracked files, or with commits that aren't on GitHub. The apps refuse to start on a database that isn't at the newest migration, so migrating is never skipped silently. Old images pile up after updates: `docker image prune` removes them.

## Everyday commands

| To | Run |
| --- | --- |
| See whether all three are up | `docker compose ps` |
| Read the logs | `docker compose logs -f admin` (or `public`, `cloudflared`; `-t` adds Docker's timestamps) |
| Stop / start everything (the tunnel too) | `docker compose stop` / `docker compose up -d` |
| Stop only the apps (a restore, a migration) | `docker compose stop admin public` |
| Restart one | `docker compose restart admin` |
| Copy the backups off-site now | `docker compose run --rm offsite` (the timer does it nightly; [Setting up the server](server-setup.md), step 6) |
| See the last off-site copy | `journalctl -u gym-offsite.service -n 20` |

Each service keeps at most 50 MB of logs (5 files of 10 MB, set in `compose.yaml`); the oldest lines are deleted as new ones come. The apps' own lines (backups made and deleted, failures such as an email not sent) carry a UTC time and their source, e.g. `2026-12-01T13:02:43Z INFO app.core.backups: backup made: …`. The caps apply when a container is recreated, which `docker compose up -d` does after a change to `compose.yaml`.

## Maintenance commands

These are the same commands as without Docker (CLAUDE.md, "Commands"), run inside a container. Most ask for passwords or PINs, so run them from a real terminal.

- **Opening hours** (the apps may keep running; each change is logged as done by the owner). A check-in counts from 15 minutes before a shift opens until it closes; until regular hours are entered, check-ins aren't limited, and once they are, a weekday without hours is closed, so enter the whole week:
  ```bash
  docker compose exec admin python -m app.opening_hours show
  docker compose exec admin python -m app.opening_hours regular sunday --morning 06:00-12:00 --evening 16:00-22:00
  docker compose exec admin python -m app.opening_hours regular saturday --morning closed --evening 18:00-21:00
  docker compose exec admin python -m app.opening_hours date 2027-04-12 --morning closed --evening 16:00-19:00
  docker compose exec admin python -m app.opening_hours clear-date 2027-04-12
  ```
  A date's change applies on that date only; a shift it doesn't name keeps its hours. Enter each week's changes when the week's picture is uploaded, so check-ins are refused as the picture says.

- **Reset the owner's forgotten PIN** (the apps may keep running):
  ```bash
  docker compose exec admin python -m app.reset_owner_pin
  ```
- **Restore a backup** (both apps stopped; it keeps the replaced files in `data/` as `….before-restore-<time>`):
  ```bash
  docker compose stop admin public
  docker compose run --rm admin python -m app.restore_backup /data/backups/gym-backup-<time>.zip
  docker compose up -d
  ```
- **Encrypt a plain database once** (both apps stopped, after a backup; then delete the `gym.db.plain-<date>` it reports from `data/`):
  ```bash
  docker compose stop admin public
  docker compose run --rm admin python -m app.encrypt_database
  docker compose up -d
  ```

Paths given to these commands are the container's (`/data/...`), not the host's.
