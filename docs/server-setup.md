# Setting up the server

The whole path from a bare machine to a running system: the OS, the domain, the apps, the off-site backups and updates ([decisions 0046](decisions/0046-host-on-a-dedicated-linux-server.md), [0052](decisions/0052-package-the-apps-as-one-docker-image.md), [0053](decisions/0053-server-setup-os-domain-tunnel-and-off-site-backups.md)). The Docker part lives in [Running with Docker](docker.md); this guide sends you there at the right point.

Work through it in order. Every secret you create along the way goes on the list in [Keys to keep off the machine](#keys-to-keep-off-the-machine): write each one down there as you go, not at the end.

## What you need

- A dedicated machine (64-bit, a few GB of RAM and disk are plenty) with a keyboard and screen for the install.
- A domain on Cloudflare (step 4), and a Cloudflare account.
- The gym's Google account: it sends the monthly report and holds the off-site backups.
- A password manager or a printed sheet in the manager's office, for the keys.

## 1. Install Ubuntu with disk encryption

Install **Ubuntu 26.04 LTS** (Server or Desktop) and wipe the disk. When the installer asks how to set up the disk, choose **Use LVM and encryption** (on Desktop, under *Advanced features*) and set a passphrase. This is LUKS: it protects the data if the machine or its disk is stolen.

- The passphrase goes on the keys list. Without it, nothing on the disk can be read, ever.
- **The machine asks for it at every boot, at its own screen.** After a power cut or a reboot, the apps stay down until someone types it there. Plan who does that, and keep automatic reboots off (step 2).

## 2. Base setup

1. Set the timezone to the gym's (the same as `GYM_TIMEZONE`). The nightly off-site copy runs at midnight in this timezone:
   ```bash
   sudo timedatectl set-timezone Asia/Jerusalem
   ```
2. Automatic security updates. Ubuntu usually has them on already; this makes sure:
   ```bash
   sudo apt install unattended-upgrades
   sudo dpkg-reconfigure -plow unattended-upgrades
   ```
   Answer **Yes**. Leave *automatic reboot* off (the default): a reboot stops at the LUKS passphrase. When you log in and see `*** System restart required ***`, reboot by hand at a time someone can type the passphrase.
3. Remote login over SSH, by key only:
   ```bash
   sudo apt install openssh-server
   ```
   From your own computer, copy your public key over (`ssh-copy-id <user>@<server>`) and check you can log in with it. Then turn passwords off: in `/etc/ssh/sshd_config` set `PasswordAuthentication no`, and run `sudo systemctl restart ssh`. SSH stays reachable only on the gym's network; the server opens no ports to the internet (the tunnel connects out).

## 3. Docker and the code

1. Docker from Ubuntu's own packages, so the security updates cover it:
   ```bash
   sudo apt install docker.io docker-compose-v2 git
   sudo usermod -aG docker $USER
   ```
   Log out and in again for the group to take effect. Membership of the `docker` group is as powerful as root: give it only to whoever runs the server.
2. Clone the repository (it's public, so no key is needed) and go into it:
   ```bash
   git clone <the repository's URL>
   cd <the folder it made>
   ```
   Every command from here on runs in this folder.

## 4. The domain

The public app is reached only through a domain on Cloudflare, never by the server's IP: the wall QR, https and the tunnel all need one (decision 0053). Buy one (for example with Cloudflare Registrar), or add a domain you already own to Cloudflare and change its nameservers as Cloudflare shows. Phones use `checkin.<domain>`; staff use `admin.<domain>`, behind Cloudflare Access.

## 5. The apps, the tunnel and email

Follow [Running with Docker](docker.md), "First install", from step 1: it covers the data folder, `.env` with its keys, the tunnel, the admin app behind Cloudflare Access, email and the first start. Come back here when `docker compose ps` shows the apps healthy and you've done the first-run setup in the admin app.

## 6. Off-site backups

The admin app makes an encrypted backup every night at 22:00 in `data/backups/`. A fourth compose service, `offsite`, copies each finished backup to a `gym-backups` folder on the gym's Google Drive, and a systemd timer runs it every night at midnight ([decision 0053](decisions/0053-server-setup-os-domain-tunnel-and-off-site-backups.md)).

- It **only adds files**: it never deletes or overwrites anything on the Drive, so a wiped or tampered backups folder can't reach the off-site copies. The Drive grows by about 0.5 MB a night; delete old files there by hand if it ever matters.
- Google holds only the encrypted zips: without the backup password they're unreadable.
- rclone's access is limited to the files it uploads itself (the `drive.file` scope): it can't see anything else on the Drive.

### 6a. The gym's own Google client

rclone signs in to Google through an "app" that the gym's Google account owns (rclone's shared one is being retired). One time, signed in to the gym's Google account:

1. At **console.cloud.google.com/projectcreate**, create a project, e.g. `gym-backups` (Location: *No organization*). Make sure it's the selected project for the next steps.
2. Enable the Drive API: **console.cloud.google.com/apis/library/drive.googleapis.com** → **Enable**.
3. The consent screen: **console.cloud.google.com/auth/overview** → **Get started**. App name `rclone`, the gym's email as support email; Audience **External**; contact email; agree → **Create**.
4. The scope: **console.cloud.google.com/auth/scopes** → **Add or remove scopes** → under *Manually add scopes* paste `https://www.googleapis.com/auth/drive.file` → **Add to table** → **Update** → **Save**. Add nothing else: other scopes reach the whole Drive.
5. Branding: **console.cloud.google.com/auth/branding**. Application home page `https://<domain>`, privacy policy `https://<domain>/privacy` (neither has to exist: Google checks them only for verification, which this app never asks for), authorized domain `<domain>`, developer contact email. No logo (a logo makes Google require a review). **Save**.
6. Publish: **console.cloud.google.com/auth/audience** → **Publish app** → **Confirm**, until it says *In production*. In *Testing*, Google ends the sign-in every 7 days and the copies stop.
7. The client: **console.cloud.google.com/auth/clients** → **Create client**, type **Desktop app**, name `rclone` → **Create**. Keep the **client ID** and **client secret** with the keys.

Keep this client for good. With `drive.file`, a client sees only the files it uploaded itself: a new client (or a new project) can't see the existing `gym-backups` folder, and would quietly start a second folder with the same name. If you ever have to make a new one, rename the old folder on the Drive first (e.g. `gym-backups-old`) and keep it until the new folder holds a month of backups.

### 6b. Connect rclone to the Drive

1. rclone's config folder, owned by the app's user (the same user that owns the backups):
   ```bash
   mkdir -p rclone && sudo chown 10001:10001 rclone && sudo chmod 700 rclone
   ```
   It's git-ignored. To keep it elsewhere, set `RCLONE_CONFIG_DIR` in `.env`.
2. Connect. Start the line with a space so the secret stays out of the shell history (this works when `echo $HISTCONTROL` shows `ignorespace` or `ignoreboth`, Ubuntu's default; otherwise run `history -d -1` straight after):
   ```bash
    docker compose run --rm offsite config create gdrive drive scope=drive.file client_id=<client ID> client_secret=<client secret>
   ```
   It prints a link ending in `please go to the following link: http://127.0.0.1:53682/auth?state=...` and waits. (The `ERROR : Failed to open browser automatically` before it is harmless.)
   - On the server's own desktop: open a **private window**, paste the **whole** link, sign in with the gym's Google account.
   - From another computer: first open an SSH tunnel to the server, `ssh -L 53682:127.0.0.1:53682 <user>@<server>`, then open the link in that computer's browser.

   Google warns *"Google hasn't verified this app"*: it's the gym's own app, so choose **Advanced → Go to rclone (unsafe)** and allow access. The page says **Success!** and the command ends. A *state did not match* error means the link came from an older attempt: use the newest one, in a fresh private window.
3. A first copy by hand. It lists each backup it copies:
   ```bash
   docker compose run --rm offsite
   ```
   The Drive now has a `gym-backups` folder with the zips.

### 6c. The nightly timer

```bash
sed "s|@CHECKOUT@|$PWD|" scripts/systemd/gym-offsite.service | sudo tee /etc/systemd/system/gym-offsite.service
sudo cp scripts/systemd/gym-offsite.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now gym-offsite.timer
sudo systemctl start gym-offsite.service
```

The first command prints the service: its `WorkingDirectory=` must be this folder. If the folder ever moves, run the first and third commands again. The timer runs at 00:00 every night; if the server was off then, it runs at the next boot.

### Checking it

- `systemctl list-timers gym-offsite.timer`: when the next copy runs.
- `journalctl -u gym-offsite.service -n 20`: the last run. `Copied (new)` or `There was nothing to transfer` is fine; `Failed` or `ERROR` isn't. rclone's own lines carry UTC times.
- **A failed copy shows nowhere else**: the dashboard's backup card shows the server's backups only. Look at the log now and then, and at the Drive folder.

If the log shows an authorisation error (the sign-in revoked, the client deleted, or the gym's Google password changed), connect again: `docker compose run --rm offsite config reconnect gdrive:`, and sign in as in 6b. If someone removes `rclone` from the gym account's third-party access, the same applies.

## 7. Deploying updates

```bash
scripts/deploy.sh
```

It runs the update in a fixed order and stops at the first failure: refuse unless on `main` exactly as it is on GitHub (no local changes, untracked files or unpushed commits), pull (and restart itself if the pull changed `deploy.sh`), build the new image (the apps keep running meanwhile), stop the two apps, back up the database, migrate it, start everything and wait until healthy. Phone check-ins are down from the stop on (usually under a minute), so deploy outside opening hours. The tunnel stays up.

- **The backup failed:** nothing was migrated and the apps are stopped. Fix the cause shown and run `scripts/deploy.sh` again.
- **The migration failed:** the apps stay stopped on purpose (the new image refuses an old database). Read the error. To go back, restore the backup the deploy just made (it prints its name, `data/backups/gym-backup-….zip`; see [Running with Docker](docker.md), "Maintenance commands"), then check out and deploy the version that matches it. That backup is kept only until a newer one is made the same day (the app keeps the newest of each day), so restore it before starting the apps.
- **The apps didn't become healthy:** `docker compose ps` and `docker compose logs admin public` say why.
- Old images pile up: `docker image prune` now and then.

## 8. Restoring from the Drive

If the server's own backups are gone (a dead disk, a new machine): set up the machine from step 1 up to step 5's first start, **without** doing the first-run setup. Then download the newest zip from the Drive's `gym-backups` folder, put it in `data/backups/` (owned by uid 10001: `sudo chown 10001:10001 data/backups/<file>`), and restore it as in [Running with Docker](docker.md), "Maintenance commands". `.env` needs the **same** `GYM_DATABASE_KEY`, and the restore asks for the backup password: both from the keys list.

## Keys to keep off the machine

In a password manager or printed in the manager's office, never only on the server. Update the list when one changes.

| What | Where it's used | Without it |
| --- | --- | --- |
| The LUKS passphrase | at every boot | the disk can't be read, ever |
| `GYM_DATABASE_KEY` | `.env` | the database and every backup are unreadable |
| `GYM_BACKUP_PASSWORD` | `.env` | no backup can be restored |
| `GYM_SECRET_KEY` | `.env` | (replaceable: open admin screens need a reload after a new one) |
| The tunnel token | `cloudflared/token` | (replaceable from the Cloudflare dashboard) |
| The Gmail app password | `.env` (`GYM_SMTP_PASSWORD`) | (replaceable: make a new one in the Google account) |
| The Google client ID and secret | `rclone/rclone.conf` | a new client can't see the existing off-site copies (step 6a) |
| The owner's PIN | the admin app | reset on the server: `docker compose exec admin python -m app.reset_owner_pin` |
| The Cloudflare account login | the domain, the tunnel and Access | the domain, the tunnel and the admin app's gate (who may sign in) can't be managed |
| The gym's Google account login | email, the Drive, the Google client | the reports and the off-site backups can't be reached |

The first three can't be replaced: lose one and the data behind it is gone. rclone's Drive token, also in `rclone/rclone.conf`, isn't on the list: reconnecting (6b) makes a new one.
