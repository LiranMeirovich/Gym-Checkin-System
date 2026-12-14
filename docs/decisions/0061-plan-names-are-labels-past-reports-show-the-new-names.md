# 0061. Plan names are labels: past reports show the new names

- Status: Accepted
- Date: 2026-12-14

## Context
After the launch the manager asked for new Hebrew plan names: חודשי becomes "חופשי חודשי" and כניסה בודדת becomes "כניסה חד פעמית" (the punch card stays כרטיסייה). The names are written in two places: `PLAN_NAMES` in `frontend/src/shared/plans.ts` (every screen) and in `app/core/report_files.py` (the report's Excel and PDF).

Nothing stored holds a plan's Hebrew name. Plan choices, punch cards, the activity log and the report snapshot (`reports.rows_json`, decision 0044) all store the plan's code (`monthly`, `single_entry`), and the Hebrew is added only when a screen shows it or a file is made. So renaming changes how every past record reads, not just new ones. That bends the hard rule "past reports must regenerate identically", which is about the money: who paid what, for which month.

## Options
- **Change the labels only.** Edit the two name lists; past reports, their preview and the activity log show the new names. No schema change. A past report's file differs from the one first emailed in its labels only.
- **Keep the old names on old reports.** Store the Hebrew names in each snapshot, or keep a dated history of names. Past files stay byte-for-byte the same, at the cost of a schema or snapshot format change for a wording change.

## Decision
Change the labels only. "Regenerate identically" is read as the figures: every amount, date, customer and plan type stays exactly the same, and only the words naming a plan follow the current names. The punch card's name is unchanged.

## Consequences
- A past report opened, downloaded again or regenerated shows the new names; its figures don't change.
- Files already emailed to the recipients keep the old names, so an old email and a fresh download of the same month differ in their plan names only.
- Old activity log entries show the new names too.
- The two name lists must still change together (`docs/follow-ups.md`, code review leftovers). Editing names in settings stays a "maybe later".
- A future rename follows the same rule; this record covers it.
