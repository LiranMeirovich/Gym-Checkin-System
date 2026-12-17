# 0065. A tap on the phone checks in, and the manager cancels a check-in made by mistake

- Status: Accepted; built in December 2026 (amends 0032)
- Date: 2026-12-17

## Context
Requested change 7 (decided 2026-12-15): customers were checked in by accident, mainly by an old tab of the check-in page opened at home, which checked in as soon as it loaded (decision 0032). A visit recorded by mistake uses a punch-card entry or a single entry, and check-ins could never be undone. The developer's main worry is lost punch-card entries: a mistaken check-in on the 31st, noticed on the 1st, must still be cancellable.

## Options
- **The phone:** keep checking in on page load (0032's "one scan"), or show a "כניסה" button that sends the check-in.
- **Who cancels:** the owner and managers, or instructors too.
- **How far back:** the current month only (like plan corrections); last month too, until its report is approved and sent; a fixed number of days in any month (a sent report could change); or card check-ins further back than others.
- **Storing it:** a separate append-only `checkin_cancellations` table, or a `cancelled_at` column on `checkins` (breaks its append-only triggers).
- **Which rows get the button:** the server marks each history row (`cancellable`), or every row shows one and the server refuses old ones.
- **A card check-in cancelled after the card ran out and a plan was chosen:** the entry comes back anyway, or the cancellation is refused.

## Decision
- **The phone shows "כניסה"**: opening the page records nothing; the tap sends `POST /api/check-in`. The same button follows linking, signing up and signing the form (one rule). The route is unchanged: the tap stops accidents, it isn't a security control.
- **The owner and managers cancel** (`checkins.cancel`), from the customer page's check-in history, after a browser confirm (a cancellation can't be undone).
- **This month, or last month until its report is approved**: once Approve and send was pressed for any generation of last month, its check-ins are settled (`report_sent`); older ones are `too_old`. A report that went out never changes. When last month's report was already generated, the answer names the month and the screen asks to prepare it again before sending.
- **An append-only `checkin_cancellations` row** (`checkin_id` unique, `staff_user_id`, `created_at`), logged as `checkin.cancel`. `checkins` stays untouched.
- **A cancelled check-in counts nowhere** (`not_cancelled()`): single entry, the card's entries (one comes back), the report (single entry, a card's entries left on the 1st, a partner's shared-card row), the 4-hour repeat window, the partner lock and the customer list's last visit. The history and the dashboard still show it, marked "בוטלה".
- **The server marks which rows may be cancelled** (`cancellable` on the history, by the same core rule `cancel_checkin()` applies; always false for staff without the permission).
- **The entry comes back regardless**: a used-up card whose last entry is cancelled counts again, and pays the next visit before a plan chosen meanwhile (rare; accepted).
- Two triggers skip cancelled check-ins: the card's 15-entry cap and the partner-removal check. `checkins_same_customer_card` is created again after the cap so it still runs first.

## Consequences
- One more tap per visit on the phone.
- A plan chosen or a card bought with a mistaken check-in stays; the manager corrects the plan separately. Cancelling a card is still not built.
- A cancellation can't be undone; `downgrade()` of the migration refuses while any exists.
- `checkin_cancellations` is read by two triggers: a migration that rebuilds it must drop and create them again, and one that re-creates `checkins_card_entries` must re-create `checkins_same_customer_card` after it.
- Amends decision 0032 ("the page checks in as soon as it opens"; "check-ins can't be voided").
