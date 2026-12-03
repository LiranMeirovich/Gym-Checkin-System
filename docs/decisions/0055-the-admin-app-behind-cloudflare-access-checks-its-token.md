# 0055. The admin app sits behind Cloudflare Access and checks Access's token itself

- Status: Accepted
- Date: 2026-12-03

## Context
Staff use the admin app from any computer, over the web (decision 0046), so it can no longer rely on being reachable only on `127.0.0.1`. Decision 0047's feature 7 asked for its own hostname through the tunnel, a Cloudflare Access gate, the allowed host name, the `Secure` staff cookie and the client IP from `CF-Connecting-IP`. Behind the gate is the staff PIN login (decision 0018), which alone shouldn't face the whole internet. The admin app holds every customer's data and health forms.

## Options
- **The gate**: (a) rely on Cloudflare Access alone, configured in the dashboard; no code. (b) Access, and the app also checks the token Access signs on every request it lets through (`Cf-Access-Jwt-Assertion`), as Cloudflare advises. Costs a dependency, two settings and an outbound fetch of Cloudflare's public keys.
- **The client IP**: (a) leave it to uvicorn, which already takes the client address from the `X-Forwarded-For` that cloudflared passes on from 127.0.0.1 (the rightmost entry, the one Cloudflare adds); (b) a middleware that sets it from `CF-Connecting-IP` in prod. Nothing in the app reads the IP except the access log: no app-level rate limiting, and the PIN lockout is per account.
- **Sign-in**: Cloudflare's one-time PIN by email, or Sign in with Google (an OAuth client in a Google Cloud project).

## Decision
- **Access and the app's own check (gate option b).** In prod, `CloudflareAccessMiddleware` (`app/admin/cloudflare_access.py`) accepts a request only with an RS256 token signed by one of the team's current keys, for this Access application (`GYM_ACCESS_AUD`), from this team (`GYM_ACCESS_TEAM_DOMAIN`, which must end in `.cloudflareaccess.com`), not expired (60 seconds' leeway). It refuses others with a 403, and answers 503 (logged) when the keys can't be fetched or aren't JSON. `/health` is exempt for Docker's health check; dev doesn't check. A mistake in the Cloudflare dashboard then leaves the app closed, not behind the PIN alone. PyJWT (`pyjwt[crypto]`) checks the tokens.
- **Only the whole key set is cached, for an hour**, not each key on its own: PyJWT's per-key cache has no time limit, so a key Cloudflare retired or revoked would stay trusted until a restart. A token naming a key not yet fetched refetches at once, after PyJWT's 30-second cooldown.
- **The order**: the arriving address (0050), the Host, Access's token, the Origin, then the staff session. Nothing in the token is used beyond the check: who did what is still the staff member's own PIN login.
- **Hostname**: `GYM_ADMIN_HOSTNAME` (e.g. `admin.<domain>`), required in prod. The admin app answers only to it, plus `127.0.0.1` / `localhost` for checks on the server (`AdminHostMiddleware`, replacing the fixed `ALLOWED_HOSTS`); dev answers only to the local names, keeping the DNS-rebinding guard.
- **The `gym_staff` cookie is `Secure` in prod**, still HttpOnly and SameSite=Strict.
- **The Access policy**: Allow a list of email addresses (the owner, managers on their own computers, the gym's Google account at the desk PC); one-time PIN by email for now, Sign in with Google later; sessions last 1 month, so the desk PC rarely sees the sign-in while the PIN and auto-lock still guard each session.
- **The client IP (option a)**: no code; check on the server that the access log shows real IPs, and read `CF-Connecting-IP` only if it doesn't. This amends 0047's "the client IP from `CF-Connecting-IP`".

## Consequences
- Prod refuses to start without the three new settings, so the Access application is made before the deploy that brings them (`docs/docker.md`, "The admin app"). A wrong AUD tag refuses every staff request while `/health` stays green.
- The admin app makes an outbound HTTPS call to Cloudflare about once an hour. If Cloudflare's keys can't be reached, staff get a 503; the tunnel is then usually down too.
- Right after Cloudflare rotates its key, staff may be refused for up to 30 seconds.
- The email list lives only in the Cloudflare dashboard: when someone leaves, remove them there, revoke their sign-in, and deactivate their staff account.
- Until the owner is created, anyone the policy lets in could do the first-run setup: do it as soon as the route goes live.
- Prod admin tests need a token: the `access_tokens` fixture signs one with a throwaway key.
