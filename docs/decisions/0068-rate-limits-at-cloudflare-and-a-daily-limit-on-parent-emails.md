# 0068. Rate limits: one Cloudflare rule, and a daily limit on parent emails in the app

- Status: Accepted; the app's part built in December 2026, the Cloudflare rule set up by hand and checked on 2026-12-20 (amends 0029)
- Date: 2026-12-20

## Context
Decisions 0029 and 0035 left rate limiting to the edge, with nothing in the app. Decision 0067 then added a route that makes the gym's account email any address typed: anyone can sign up as an under-18. The same account sends the monthly report, so getting it blocked would stop the report too.

Cloudflare's Free plan (checked 2026-12-20) gives one rate limiting rule. It matches by path only (no hostname or method), counts requests per IP over 10 seconds, and blocks for 10 seconds. Counts are kept per Cloudflare data centre, and a few extra requests can slip through. After each block the count starts again, so 10 requests per 10 seconds still lets one IP send about 43,000 a day: enough against fast guessing and floods, no protection for a daily total.

## Options
- **Cloudflare only**: no code, but thousands of emails a day from one patient IP. Not taken.
- **Cloudflare's Pro plan** (counts over up to 1 minute, blocks for up to 1 hour): stronger, but paid, still per IP, and one block could shut out everyone on the gym's Wi-Fi for an hour. Not taken.
- **The Free rule, plus a daily limit on emails in the app**. Taken.

When the email limit is reached:
- **Refuse the form**: an attacker could then stop real children from checking in. Not taken.
- **Save the form and don't send the email**, so staff can. Taken.

## Decision
- **The Cloudflare rule**: more than 10 requests in 10 seconds from one IP to the login-free routes and the health form (`/api/link`, `/api/sign-up`, `/api/health-form`, `/api/health-form/for-parent`, `/api/health-form/for-parent/resend`, `/api/parent/form`, `/api/parent/sign`) blocks that IP from them for 10 seconds. Setup: `docs/docker.md`, "The rate limit".
- **Check-in and page loads aren't limited**: everyone on the gym's Wi-Fi shares one IP. Nor is the admin app: Access and the PIN lockout cover it.
- **Emails asked for from phones** are limited in any 24 hours to 50 for the gym and 5 to one address (`app/core/parent_approvals.py`). Past that, the form is saved, the child may check in, and the email is recorded as failed without being sent, so staff see it and can send it again. Every email a phone asks for counts, failed and held back too, so a mail server that refuses them isn't tried without end. A `+tag` is ignored when counting one address (`name+1@` is `name@`). Staff's emails have no limit and don't count.
- The count comes from the `parent_form_emails` rows: no new table, no IP addresses stored, and a restart doesn't reset it.

## Consequences
- Someone can use up the 50 on purpose. Parents' emails asked for from phones then wait for staff to send them; no child is turned away. A mail server that's down for a while uses up the 50 the same way.
- A phone that sends again past the limit ends the parent's earlier link without a new one going out, as any failed email does.
- Staff see the ordinary "sending failed" message, which doesn't name the limit, and nothing announces that it was reached.
- Fake sign-ups from many IPs, or slowly, are still possible. Stopping them needs the number verified (SMS, decision 0035).
- The rule lives in the Cloudflare dashboard, not in the repo: a new login-free route must be added to it by hand.
- Not built: a limit on request size in the public app. Cloudflare's body-size field is Enterprise only, so it would be app code (`docs/follow-ups.md`).
