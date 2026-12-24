# 0072. The launch keeps the pilot's data

- Status: Accepted
- Date: 2026-12-24

## Context
The launch checks (decision 0047) were to end by wiping the server's `data/` and doing the first-run setup on an empty database. Since then many customers have signed up during the pilot. A wipe would make each of them register and link their phone again, and would lose the prices, groups, staff accounts and opening hours.

## Options
- **Wipe and set up from nothing**: a clean start, but everyone registers again.
- **Keep the data** ("light reset"): the pilot's records stay as history, and anything left from testing is cleaned up by hand.

## Decision
Keep the data. `data/` is not wiped and there is no second first-run setup. Nothing has to be run on the night, because on 1 January 2027:
- monthly plans end with December, so every customer chooses again;
- pilot punch cards stop counting (decision 0060) and pilot health forms end, with the parent rule back for under-18s (decisions 0062, 0071), all through `GYM_LAUNCH_MONTH`;
- accounts, linked phones, staff, prices, groups and opening hours carry on.

## Consequences
- **`GYM_LAUNCH_MONTH`, and the code that reads it, stay until 1 January 2028.** Health forms signed before decision 0062 was deployed are stored as valid for a year from signing, and only this setting ends them at the launch. Removed during 2027, they would count again. This replaces "remove after the launch" in decisions 0060, 0062 and 0071.
- **December 2026's report is pilot data.** The scheduled job still creates it and emails it to the manager on 1 January. It must not be approved. January 2027's is the first real report.
- **Test records are cleaned up by hand before the launch**: archive made-up customers, deactivate test staff, and give the owner and every remaining staff account a new private PIN.
- The owner's account can't be replaced or renamed in the app, so it keeps its name.
- Pilot check-ins, plans and cards stay in the customers' history and the activity log.
- Amends decisions 0047 (the last launch check), 0060, 0062 and 0071.
