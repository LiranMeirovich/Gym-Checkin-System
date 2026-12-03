# 0056. Reach the server over Tailscale, unlock its disk on site, and run Claude there for operations only

- Status: Accepted
- Date: 2026-12-03

## Context
The server sits at the developer's home for now and will move to the town's shared server room (decision 0046). Today SSH works only on the local network (decision 0053, `docs/server-setup.md`), so once the server moves, nobody can deploy, read logs or fix anything without going there. The developer also wants to run Claude Code on the server from their own PC. Three questions: how the developer's PC reaches SSH from anywhere, how the LUKS disk is unlocked after a reboot when nobody is there, and what Claude may do on a machine that holds the database key, the real customer data and the tunnel token.

## Options
SSH from anywhere:
- **Tailscale**: a small VPN agent on the server and the PC; it connects outward, so no port is opened. It runs on the host, outside Docker, so it keeps working when the app stack or `cloudflared` is broken, which is when access is needed most. One more free account.
- **Cloudflare Tunnel with Access**: `ssh.<domain>` on the existing tunnel, behind Access, and `cloudflared` on the PC. No new vendor, but SSH would go through the `cloudflared` compose service: if Docker or the tunnel breaks, the developer is locked out.
- **Open port 22** on the server room's router, key-only: needs the town IT's agreement and puts SSH on the internet.

Unlocking the disk after a reboot:
- **TPM auto-unlock**: the machine unlocks itself at boot; a stolen machine boots too.
- **Type the passphrase on site**: as today; the gym stays down until someone gets there.
- **SSH into early boot** (`dropbear-initramfs`): works only on the local network, because Tailscale isn't running yet.

Claude on the server:
- **Operations only**: deploys, logs, Docker, updates, diagnosis; code is written on the dev PC and reaches the server through git.
- **Also write code there**: mixes the production checkout with work in progress, and puts Claude next to real data more often.

## Decision
- **Tailscale** for SSH from anywhere. The agent runs on the host as a system service, not in Docker. SSH stays OpenSSH with keys only (no passwords, no Tailscale SSH), reachable over the tailnet and the local network; no port is opened to the internet. The server's node key doesn't expire, so the tailnet never locks the developer out.
- **The LUKS passphrase is typed on site** after every reboot, as today: the disk's protection stays as strong as decision 0053 set it, at the cost of downtime after a power cut. Automatic reboots stay off.
- **Claude runs on the server for operations only**, through the Claude desktop app's SSH connection to the server (or `claude` in an SSH terminal). The server's checkout changes only through `git pull` in `scripts/deploy.sh`. Claude's settings on the server deny reading `.env`, `data/`, the backups and `cloudflared/token`, so customer data and keys stay out of its context. This is a guardrail, not a wall: the developer's user is in the `docker` group, which is as powerful as root.
- This becomes a new milestone 6 feature, **remote access to the server**, after remote access to the admin app and before the launch checks (amends 0047: launch checks become feature 9).

## Consequences
- The developer can deploy and fix the server from anywhere, and the Claude desktop app can run sessions on it.
- One more account and agent to keep: the tailnet is on the developer's own account for now. The PC needs Tailscale too.
- The town's server room must allow an outbound VPN agent (Tailscale works over outbound UDP and falls back to HTTPS relays). Ask before the move.
- After any reboot the apps stay down until someone types the passphrase at the server. Before the move, agree with the town who can do that and how to reach them.
- The feature updates `docs/server-setup.md` (Tailscale, SSH no longer local-only, the Claude deny rules) and the design doc's Security section, which says SSH is reachable only on the local network.
