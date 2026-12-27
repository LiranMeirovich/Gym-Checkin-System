# 0064. Opening hours are entered by a server command, and check-ins are refused while the gym is closed

- Status: Accepted. Keeping the hours off the admin app was only the quick way at the time, not a rule: requested change 12 (`docs/follow-ups.md`) brings them there.
- Date: 2026-12-17

## Context
The manager asked that customers can't check in while the gym is closed (requested change 6 in `docs/follow-ups.md`), and that the phone shows the week's hours, which the gym already makes as a picture each week. The hours are two shifts a day, a morning and an evening, and they change for holidays and shorter evenings. The developer decided on 2026-12-17 against a settings screen for the hours: whoever enters them works on the server, as for the owner's PIN reset (decision 0050).

## Options
- **Hours on a settings screen:** staff edit them in the admin app. Friendlier, but a full editor for regular hours plus dated changes is a big screen, and the developer wanted it kept off the admin app.
- **Hours by a server command** (chosen): `python -m app.opening_hours` with `show`, `regular`, `date` and `clear-date`, checking the hours make sense and logging each change. Small, scriptable, no new screen.
- For the picture: **a file under `data/`** (the backup zip would have to start including it) or **a row in the database** (chosen: encrypted and backed up with everything else, like doctor's notes).
- Before any hours exist: **closed** (every check-in refused until someone runs the command) or **no limit** (chosen).

## Decision
- **The hours:** `opening_hours` holds each weekday's two shifts (a missing row is closed); `opening_hours_changes` holds a date's change, one shift at a time (empty times close it). A shift with a change that day follows it, the rest follow the regular hours, and after the date the regular hours apply again by themselves: nothing to reset, no job. Times are minutes after midnight, Israel time; a shift never runs past midnight. The rows are updated in place, since the hours never feed a report; the activity log keeps before and after.
- **The check-in rule** (`app/core/checkins.py`): a check-in counts from 15 minutes before a shift opens until it closes. It's checked first, before the health form, for phone and desk alike, with no staff override; the refusal (`gym_closed`) carries the next opening, looking two weeks ahead. Until regular hours are entered for some weekday, check-ins aren't limited; once they are, a weekday without hours is closed.
- **The command** logs as the owner, as the PIN reset does, and refuses before first-run setup. It runs while the apps are up (one short transaction).
- **The picture:** one row in `opening_hours_picture`, a JPEG re-encoded by the doctor's-note checker. The owner and managers upload it on the Settings screen (`settings.edit`, logged); a new one replaces the old. The phone gets it without a login, like the logo, shows it on the "closed" screen and behind a "שעות פתיחה" link on every page, and `/api/branding` says whether there is one.

## Consequences
- Check-ins depend on the server's clock: a wrong clock (the suspect battery, `docs/follow-ups.md`) refuses customers.
- A half-entered week refuses check-ins on the missing days, and a forgotten holiday change lets them in. `show` is the check after each change. The picture and the hours are kept in step by hand.
- There's no override: a private session outside the hours can't be checked in (it may come later).
- The table, not the picture, decides; the picture is only shown.
