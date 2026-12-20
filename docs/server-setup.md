# Setting up the server

The whole path from a bare machine to a running system: the OS, the domain, the apps, the off-site backups and updates ([decisions 0046](decisions/0046-host-on-a-dedicated-linux-server.md), [0052](decisions/0052-package-the-apps-as-one-docker-image.md), [0053](decisions/0053-server-setup-os-domain-tunnel-and-off-site-backups.md), [0056](decisions/0056-reach-the-server-over-tailscale-and-run-claude-there-for-operations.md)). The Docker part lives in [Running with Docker](docker.md); this guide sends you there at the right point.

Work through it in order. Every secret you create along the way goes on the list in [Keys to keep off the machine](#keys-to-keep-off-the-machine): write each one down there as you go, not at the end.

## What you need

- A dedicated machine (64-bit, a few GB of RAM and disk are plenty) with a keyboard and screen for the install.
- A domain on Cloudflare (step 4), and a Cloudflare account.
- A Google account that sends the monthly report (the **sending account**). It can be the gym's account or one used only for sending; either way the gym owns it. This installation uses a sending-only one.
- A Google account for the off-site backups (the **backup account**). It can be the gym's account or one used only for backups; either way the gym owns it. This installation uses a backups-only one.
- A password manager or a printed sheet in the manager's office, for the keys.
- A PC to run the server from, with Tailscale on it, and a Tailscale account (the developer's own for now): step 9.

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
   Ubuntu starts SSH on demand (`ssh.socket`), so `systemctl is-active ssh` shows `inactive` until the first connection. That's normal.

   **The key is made on your own PC, never on the server.** One ed25519 key per device, with a passphrase:
   ```powershell
   ssh-keygen -t ed25519
   ```
   Only the public half (`.pub`) goes to the server. Windows has no `ssh-copy-id`; from PowerShell, while the server still accepts passwords:
   ```powershell
   type $env:USERPROFILE\.ssh\id_ed25519.pub | ssh <user>@<server> "mkdir -p ~/.ssh && chmod 700 ~/.ssh && cat >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys"
   ```
   Check that `ssh <user>@<server>` logs in with the key. Then turn passwords and root logins off with a drop-in file, not by editing `sshd_config`:
   ```bash
   printf 'PasswordAuthentication no\nKbdInteractiveAuthentication no\nPermitRootLogin no\n' | sudo tee /etc/ssh/sshd_config.d/00-keys-only.conf
   sudo sshd -t && sudo systemctl restart ssh
   ```
   The `00-` matters: sshd takes the first value it finds for each setting, so this file wins over any later one. Writing the file alone changes nothing until the restart. Check from your PC:
   ```powershell
   ssh -o PubkeyAuthentication=no <user>@<server>
   ```
   It must end in `Permission denied (publickey)`. The server's own keyboard still takes the password.

   The server opens no ports to the internet: the Cloudflare tunnel and Tailscale both connect out. SSH from outside the local network goes over Tailscale (step 9).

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

Then enter the opening hours for the whole week (`python -m app.opening_hours`, [Running with Docker](docker.md), "Maintenance commands"): until they're entered, check-ins aren't limited to the hours.

## 6. Off-site backups

The admin app makes an encrypted backup every night at 22:00 in `data/backups/`. A fourth compose service, `offsite`, copies each finished backup to a `gym-backups` folder on the backup account's Google Drive, and a systemd timer runs it every night at midnight ([decision 0053](decisions/0053-server-setup-os-domain-tunnel-and-off-site-backups.md)).

- It **only adds files**: it never deletes or overwrites anything on the Drive, so a wiped or tampered backups folder can't reach the off-site copies. The Drive grows by about 0.5 MB a night; delete old files there by hand if it ever matters.
- Google holds only the encrypted zips: without the backup password they're unreadable.
- rclone's access is limited to the files it uploads itself (the `drive.file` scope): it can't see anything else on the Drive.

### 6a. The gym's own Google client

rclone signs in to Google through an "app" that the backup account owns (rclone's shared one is being retired). One time, in a private window signed in to the backup account only, so nothing lands in another account:

1. At **console.cloud.google.com/projectcreate**, create a project, e.g. `gym-backups` (Location: *No organization*). Make sure it's the selected project for the next steps.
2. Enable the Drive API: **console.cloud.google.com/apis/library/drive.googleapis.com** → **Enable**.
3. The consent screen: **console.cloud.google.com/auth/overview** → **Get started**. App name `rclone`, the backup account's address as support email; Audience **External**; contact email; agree → **Create**.
4. The scope: **console.cloud.google.com/auth/scopes** → **Add or remove scopes** → under *Manually add scopes* paste `https://www.googleapis.com/auth/drive.file` → **Add to table** → **Update** → **Save**. Add nothing else: other scopes reach the whole Drive.
5. Branding: **console.cloud.google.com/auth/branding**. Application home page `https://<domain>`, privacy policy `https://<domain>/privacy` (neither has to exist: Google checks them only for verification, which this app never asks for), authorized domain `<domain>`, developer contact email. No logo (a logo makes Google require a review). **Save**.
6. Publish: **console.cloud.google.com/auth/audience** → **Publish app** → **Confirm**, until it says *In production*. In *Testing*, Google ends the sign-in every 7 days and the copies stop.
7. The client: **console.cloud.google.com/auth/clients** → **Create client**, type **Desktop app**, name `rclone` → **Create**. Keep the **client ID** and **client secret** with the keys.

The sign-in needs the account's password (and its second factor) only here, in 6b and when reconnecting; the nightly copies don't. If 2-Step Verification is on, keep a way in that doesn't depend on one phone: its backup codes with the keys, and a second method.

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
   - On the server's own desktop: open a **private window**, paste the **whole** link, sign in with the backup account.
   - From another computer: first open an SSH tunnel to the server, `ssh -L 53682:127.0.0.1:53682 <user>@<server>`, then open the link in that computer's browser.

   From a Windows PC with step 9 done, one PowerShell command does the tunnel and the connect together. It asks for the client ID and secret (the secret doesn't show), so neither lands in a shell history:
   ```powershell
   ssh -t -L 53682:127.0.0.1:53682 gym-server 'cd <checkout> && read -p ID: id && read -rsp SECRET: s && echo && docker compose run --rm offsite config create gdrive drive scope=drive.file client_id=$id client_secret=$s'
   ```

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

If the log shows an authorisation error (the sign-in revoked, the client deleted, or the backup account's password changed), connect again: `docker compose run --rm offsite config reconnect gdrive:`, and sign in as in 6b. If someone removes `rclone` from the backup account's third-party access, the same applies.

**Moving to another Google account:** do 6a in the new account, then 6b's connect (it replaces the old connection) and `docker compose run --rm offsite`, which copies only the backups still on the server. Once the new Drive has its `gym-backups` folder, remove `rclone` from the old account at myaccount.google.com/permissions and delete the old folder when you no longer need its older backups.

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

## 9. Remote access

SSH from anywhere goes over Tailscale, a VPN agent on the server and on each PC that connects outward, so no port is opened ([decision 0056](decisions/0056-reach-the-server-over-tailscale-and-run-claude-there-for-operations.md)). It runs on the host as a system service, outside Docker, so it keeps working when the apps or the tunnel are broken. SSH itself stays OpenSSH with keys only (step 2.3).

### 9a. Tailscale on the server

Install it from Tailscale's apt repository, not the `curl | sh` script. `<codename>` is `VERSION_CODENAME` in `/etc/os-release`. Paste the `sudo` lines one at a time: a `sudo` password prompt swallows any pasted lines after it.
```bash
curl -fsSL https://pkgs.tailscale.com/stable/ubuntu/<codename>.noarmor.gpg | sudo tee /usr/share/keyrings/tailscale-archive-keyring.gpg >/dev/null
curl -fsSL https://pkgs.tailscale.com/stable/ubuntu/<codename>.tailscale-keyring.list | sudo tee /etc/apt/sources.list.d/tailscale.list
sudo apt update && sudo apt install -y tailscale && sudo tailscale up
```
`tailscale up` prints a link: sign in with the Tailscale account. Then, in Tailscale's admin console: **Machines** → the server → **Disable key expiry**, so the tailnet never locks you out. Check on the server:
```bash
tailscale status --json | grep KeyExpiry
```
It should print nothing.

Install Tailscale on each PC and sign in with the same account. Tailscale connects the two directly where it can, and through its relays (DERP) where it can't.

### 9b. SSH from a PC

The first connection by the server's Tailscale name asks you to trust the host key again. Compare the fingerprint it shows with the one on the server before answering yes:
```bash
ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub
```

On Windows, give the server a short name in `~/.ssh/config`. The file must be named exactly `config`, with no extension (Notepad adds `.txt`):
```
Host gym-server
    HostName <tailscale name>
    User <user>
    IdentityFile ~/.ssh/id_ed25519
```
So the key's passphrase is asked once per login, not on every connection, start the ssh-agent. In an **administrator** PowerShell:
```powershell
Get-Service ssh-agent | Set-Service -StartupType Automatic; Start-Service ssh-agent
```
Then, in your own PowerShell, `ssh-add`. `ssh gym-server` now logs in. **While Windows is unlocked, the agent lets anyone at that PC log in to the server:** lock the PC when you leave it.

### 9c. Adding and removing a device

- **A new device:** make its own key on it (step 2.3), and add its `.pub` line to `~/.ssh/authorized_keys` on the server, from a device that already has access or from the server's own keyboard. Passwords are off, so the PowerShell copy command in step 2.3 no longer works for it.
- **A lost device:** delete its line from `~/.ssh/authorized_keys`.
- Keep at least two devices' keys on the server, so losing one PC doesn't lock you out. The server's own keyboard still takes the password.

### 9d. Claude on the server

Claude runs on the server for operations only: deploys, logs, Docker, updates, diagnosis. Code is written on the dev PC and reaches the server only through `git pull` in `scripts/deploy.sh`.

**The Claude desktop app's SSH connection.** It needs the app downloaded from claude.ai (not the Microsoft Store), version 2.2553.0 or newer, and OpenSSH 9.4 or newer on the PC. In the **Code** tab: the environment selector → **New environment** → **SSH** → **Add SSH connection…**: SSH host `gym-server`, port and key left empty, the folder is the server's checkout, and **no worktree**. A worktree would be a second checkout without `.env` and `data/`, and nothing is built on the server. The app installs its own Claude Code under `~/.claude/remote/` on the server.

**Working from a PC session.** Hand server work to Claude running on the server, so the server's deny rules apply:
- **(A)** Message a Remote Control session on the server. Both sessions need Remote Control on (`/remote-control`).
- **(B)** `ssh gym-server "cd <checkout> && claude -p '<task>'"`. The server's rules apply, but it can't ask you for permission mid-run.
- **Never** have a PC session run `ssh gym-server <command>` itself: the commands run without the server's deny rules.

`/remote-control` started at the server's own terminal works too, but needs someone at the server to start it. SSH removes that.

**The deny rules.** `.claude/settings.json` in the repository denies Claude's file tools reading or editing `.env`, `data/`, `backups/`, `cloudflared/` (the tunnel token) and `rclone/` (the Drive token), so customer data and keys stay out of its context. The rules cover Claude's file tools only, not its shell commands: they're a guardrail, not a wall, since your user is in the `docker` group, which is as powerful as root. Before the version with `.claude/settings.json` was deployed, the server kept the same rules in the git-ignored `.claude/settings.local.json` (`deploy.sh` ignores it); it can stay or be deleted.

### 9e. After a reboot

Remote access doesn't cover the boot: the disk stays locked, and Tailscale and SSH stay down, until someone types the LUKS passphrase at the server's own screen (step 1). Automatic reboots stay off.

## 10. Moving the server

The tunnel and Tailscale only connect out, so a new network needs no router or port settings. Take a screen, a keyboard, a network cable and the LUKS passphrase (not stored on or with the machine).

1. **Before unplugging**, check how it's connected: `nmcli device status`. If it's on Wi-Fi only, take a cable, or save the new Wi-Fi now with `sudo nmtui` (**Edit a connection** → **Add** → **Wi-Fi**; don't activate it while out of range).
2. Shut down: `sudo systemctl poweroff -i` (`-i`, because logged-in sessions otherwise block it).
3. At the new place, plug in the network and power, and type the passphrase.
4. **Check the network** with `ip -br addr`. An address starting `169.254.` means the cable is connected but nothing gave it an address: check the other end (a router's LAN port, or a live wall socket).
5. **Check the clock.** `journalctl --list-boots` shows the time each boot started with. An old date means the motherboard's clock battery is likely flat: replace it. Until the time syncs, check-ins and backups carry the wrong date.
6. Check `docker compose ps`, `tailscale status`, `systemctl list-timers gym-offsite.timer`, both hostnames from a phone on mobile data, SSH from another network and the dashboard's backup card.
7. Whoever holds the key to the room should know that check-in stays down after a power cut until the passphrase is typed, and how to reach the person who has it.

Setting **After Power Loss** to **Power On** in the BIOS, where the machine has it, makes it boot to the passphrase screen by itself.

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
| The sending account's login | the report email | the reports can't be sent once the app password needs replacing |
| The backup account login (and its backup codes) | the Drive, the Google client | the off-site backups can't be reached |
| The Tailscale account login | Tailscale on the server and the PCs (step 9) | no SSH from outside the local network (the server's own keyboard still works) |
| Each device's SSH key | `~/.ssh` on that device | (replaceable: add a new device's key from the server's keyboard or another device, step 9c) |

The first three can't be replaced: lose one and the data behind it is gone. rclone's Drive token, also in `rclone/rclone.conf`, isn't on the list: reconnecting (6b) makes a new one.
