# 0074. A guest's host is kept beside the single entry

- Status: Accepted; built in December 2026
- Date: 2026-12-29

## Context
Members bring guests, and the gym wants to know whose guest each one is, on the customer's page and in the monthly report (requested change 11). A guest signs up, signs the health form and pays for a single entry like anyone else, so only the host's name is missing. The plan is chosen once a month, so there's one host for the month.

`plan_choices` rows can never be changed (decision 0025), but a host's name has to be fixable: it's typed by the guest, on a phone.

## Options
- **Where the host is kept:** a column on `plan_choices`, which means rebuilding that table, and a fake plan correction to fix a typo; or a small table of its own.
- **A report row with a host and a changed amount's reason:** show one of them, or both.
- **A guest changed to monthly:** keep the host, or drop it.
- **Fixing a host:** only add or correct it, or also remove it, for a member who tapped the guest button by mistake.
- **Who may fix it:** a new permission, or the existing `plans.correct`.

## Decision
- **A separate append-only table, `guest_hosts`**, pointing at the plan choice. The newest row counts, and one with no name removes the host. Triggers refuse changes, deletes and a host on anything but a single entry.
- **The name is free text**, up to 60 characters. Nothing checks that the host is a member, the host isn't told, and a guest can't look members up. The price is the ordinary single entry's.
- **It's saved with the check-in that chooses single entry:** required on the phone's "כניסת אורח" screen, optional at the desk. If the month is already covered, it's ignored, as the plan is.
- **The owner and managers add, change or remove it** (`plans.correct`) until the month's report is approved; logged.
- **The report shows it in the "הערה" column**, before the reason for a changed amount: "אורח של ישראל ישראלי; שולם מראש". The plan and the amount don't change.
- **A report with an outdated host can't be approved** until it's generated again. The check compares the names themselves, not times, as with report edits (decision 0070).
- **A guest changed to monthly** has no host in the plan or the report; it stays in the history. Back on single entry, it's typed again. A correction that only updates the single-entry price keeps it.

## Consequences
- A sent month still regenerates the same, since its hosts are locked at the approval.
- **Unchecked text reaches the recipients.** A manager should look at the notes before approving.
- **Another person's name is stored and emailed** without them being told. Removing it hides it, but the history and the activity log keep it.
- Undoing the migration is refused once a host exists. Deploying it only adds an empty table.
- No new public route, so the Cloudflare rate limit (decision 0068) stays as it is.
