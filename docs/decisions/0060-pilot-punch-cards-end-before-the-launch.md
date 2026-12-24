# 0060. Punch cards bought in the pilot stop counting before the launch

- Status: Accepted; built in December 2026. Temporary: remove from 1 January 2028, not before (decision 0072).
- Date: 2026-12-09

## Context
Customers register and use the system from December 2026, as a pilot on the real server, and the gym officially launches on 1 January 2027. A punch card bought in month X counts through the end of X+2 (decision 0059), so a card bought in the pilot would carry into the launch. The gym wants every pilot card to stop counting at the end of 31 December 2026. Reports before January don't matter to the gym. Reports from January on must be correct.

`punch_cards` rows are append-only (triggers refuse UPDATE and DELETE), and a CHECK ties `expires_on` to `bought_month` (`expires_on` is the 1st of `bought_month` + 3).

## Options
- **Update pilot cards' dates on New Year's Eve with raw SQL**: rejected. The table is append-only, someone has to run it on the night, and it changes history.
- **Change the CHECK in a migration** so a card can expire earlier than its month says: a schema change and a protected area for a rule that lasts a few weeks.
- **Pick the stored month at purchase time**: while buying before the launch, store `bought_month` as the launch month minus 3 (October 2026 for a January launch). The CHECK then gives `expires_on` = the launch month's 1st. No migration, nothing to run on the night.

Where the launch month lives (it's gym-specific, decision 0006):
- **An optional `GYM_LAUNCH_MONTH` env setting** (`YYYY-MM`): unset changes nothing; no screen, no migration.
- **A `settings` table row**: the manager could edit it, but it needs a migration and a settings field.
- **A dated constant in code**: breaks "nothing gym-specific in code".

## Decision
Pick the stored month at purchase time, switched on by an optional `GYM_LAUNCH_MONTH` (the developer's choice). `card_month()` in `app/core/punch_cards.py`: a card bought in either of the two months before the launch month is stored as the launch month minus 3. Every other month, and every month with the setting unset, is stored as itself, so a card is never lengthened. `buy_card()` charges the real month's price and keeps the true `bought_at`; `valid_until_for()`, which the phone's plan page and the staff check-in dialog promise before the purchase, uses the same rule. From the launch month on, cards follow decision 0059 unchanged.

## Consequences
- The server's `.env` needs `GYM_LAUNCH_MONTH=2027-01` before pilot customers buy cards. A card bought without it gets the normal terms and carries into the launch.
- A pilot card shows its true purchase date and "valid until 31.12.2026" on the screens. The activity log is the one place its stored month shows: a staff sale reads "חודש הקנייה: 2026-10". Agreed with the developer: no explanation on screen, only this record.
- Pre-launch reports are wrong, which the gym accepted: a card bought in December shows as a 0 row in December's report, its price appears only in October's, and the Reports list starts at October 2026. January 2027's report ignores pilot cards: it only reads cards stored as bought from November 2026 on, and no pilot card can be used in January.
- Changing the setting later only affects cards bought after the change.
- To remove, from 1 January 2028 (decision 0072): `card_month()` and its callers, `launch_month` in `config.py`, `.env.example`'s line, the tests that use `use_launch_month()`, and the server's `.env` line. Pilot cards keep their stored rows.
- Amends decision 0059 for the pilot only.
