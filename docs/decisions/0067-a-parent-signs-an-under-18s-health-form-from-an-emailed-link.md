# 0067. A parent signs an under-18's health form from an emailed link, and the child trains meanwhile

- Status: Accepted; built in December 2026
- Date: 2026-12-20

## Context
Decision 0031 had a parent sign an under-18's health form on the spot, on the child's phone or at the desk. Parents mostly don't come to the gym, so in practice the child would sign, or not train.

The manager asked for approval by email (requested change 3). The first idea was a separate approval next to the form, waiting for the insurer to say whether it could replace the parent's signature. The developer settled it differently: the form is one the Health Ministry suggests, not one the insurer requires, so the insurer isn't a condition for this change. The parent still signs the same form, only from their own device.

## Options
Where the child's unsigned answers live:
- **A nullable signature on `health_forms`**: every reader of signed forms would have to remember to skip the unsigned ones, and an append-only table would need updating when the parent signs. Not taken.
- **Tables of their own**: `health_forms` keeps meaning "signed, with a PDF". Taken.

While the parent hasn't signed:
- **Block check-in**: safest, but the child can't train on the first visit. Not taken.
- **Let the child in, and mark it for the staff**. Taken.

How long the link works:
- **(a) Until it's signed, replaced or the form expires**, with a reminder after 2 days.
- **(b) 2 days**, then a new one is needed. A parent who opens the email on the third day would find a dead link. Not taken.

When the child's answers are wrong:
- **The parent edits them**: then it's no longer clear who answered what. Not taken.
- **The child fills the form in again at the desk**, replacing the waiting one. Taken.

## Decision
- **The child** answers the questions and gives a parent's email, on the phone or at the desk PC. No signature, name or confirmation, and the declaration isn't shown: it's the parent's to make. The server refuses an under-18's own signature everywhere.
- **A form a child signed as an adult doesn't count** once staff correct the birth date: by the date on file, they were under 18 on the day they signed. The child can't check in until they fill in the form again with a parent's email. The old form and its PDF stay on record. A form signed by someone who really was 18 that day is unaffected.
- **The parent** gets an email with the gym's name and a link, never an answer. It says "ילדכם", not the child's name: whoever signed up typed the name, so it could carry a message to a stranger. The page shows the whole form, read-only. The parent confirms, writes their name and signs. Only then is there a `health_forms` row with its PDF, valid until 31 December of the year the parent signs (decision 0062). A "yes" reaches the manager's review (decision 0041) only now.
- **A waiting form lets the child in** until 31 December of the year it was filled in (a pilot form: until the launch). The phone shows plain success. After that day it counts for nothing, and the child fills in a new one.
- **Staff see it, every role.** The child's rows in the day's check-in lists are amber with "חתימת הורה דרושה". The mark shows how things stand now, so earlier check-ins clear too once the parent signs.
- **Reminders are by hand.** From 2 calendar days after the last email, the child's next visit on the phone first asks them to check the address and send it again, then goes on to check-in. Staff can send it again from the customer page: to the same address after 2 days or once sending failed, to another address at any time. Every new email cancels the older link. What staff do is logged with the addresses; what the child and parent do isn't.
- **The address the parent signed from is kept for good** with the signed form, and the manager sees it beside the form, in case the gym ever needs to check whose it is.
- **Two tables** (migration `35006843663e`): `parent_forms` (the answers, append-only) and `parent_form_emails` (one row per email: address, the token's hash, who sent it, whether it went out, and the form signed from it). An email's outcome and signed form are each filled in once; triggers refuse any other change.
- **The link** is `https://<GYM_PUBLIC_HOSTNAME>/parent#<token>`: 32 random bytes, stored only as a SHA-256 hash. The part after `#` is never sent with the page's address, so it stays out of server and proxy logs; the page sends it in a request's body. No login and no cookie. A used, replaced, expired or unknown link all get the same answer.
- **The email goes out after the request commits** (decision 0027), from whichever app took the request, so the public app now sends email too, with the same account as the report (decision 0045).
- **Permissions**: filling in and sending again are both `health_forms.fill_in`, which every role has.

## Consequences
- **An under-18 can train with no parent's signature**, for up to the rest of the year, if nobody acts on the amber row. This is the trade-off the developer chose over blocking. If it turns out to be abused, blocking after some days is a change in `waiting_form()`.
- **Nothing proves the address is a parent's.** A child could type their own and sign. The saved address and the manager's view of it are the only check.
- **Anyone holding the link can read the child's medical answers** until it's signed, replaced or expired. The email asks parents not to pass it on.
- **Anyone who signs up as an under-18 can make the gym's account email any address**, one email per sign-up and then one every 2 days. The text is fixed, so it can't carry a message; the page behind the link does show the name they typed. The limit on sign-ups is at the edge (Cloudflare), still to be set up.
- "Sent" means the mail server took the email. One to an address that doesn't exist usually bounces later to the sending account, and the system doesn't notice.
- Forms already signed, and adults' forms, are unchanged.
- The migration only adds tables. Its downgrade drops them, with every waiting form and the addresses of the signed ones.
- Not built: automatic reminders, a "parent declined" button, and a dashboard list of overdue signatures.
- Amends decisions 0004 (a waiting form counts as valid for check-in), 0031 and 0033 (a parent signing on the phone or at the desk).
