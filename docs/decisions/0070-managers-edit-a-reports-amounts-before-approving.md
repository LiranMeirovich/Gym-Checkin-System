# 0070. Managers edit a report's amounts before approving it

- Status: Accepted; built in December 2026 (amends 0044, 0045; what the recipients see is amended by 0073)
- Date: 2026-12-23

## Context
The manager checks each month's report before it goes to the recipients (decision 0045), but could only fix it by fixing the data behind it, and most of last month's data can't be changed any more. The manager needs to change what one customer pays, say why, and send that. The original amount must be kept, the change must survive Regenerate, and a report that went out must never change (decision 0044: past reports regenerate identically).

## Options
- **Where an edit lives:** on the generation (its snapshot is append-only, and a regeneration would lose the edit); or in a table of its own, by month and customer, applied at every generation.
- **When it shows:** laid over the saved snapshot when it's read (the approved generation would no longer say what was sent); collected until someone presses Regenerate; or a new generation after every edit.
- **What the recipients see:** the final amount only, or the original and the reason too.
- **A calculated amount that changes after the edit:** the edit is dropped, or it wins and the row says so.
- **Finding a report that lacks an edit:** compare times, or compare the amounts themselves.

## Decision
- **An append-only `report_edits` table:** month, customer, the new amount (empty: back to the calculated one), the calculated amount at the time, the reason (required, up to 200 characters), who and when. A customer's newest row for a month counts.
- **`calculate()` knows nothing of edits.** `apply_edits()` (`app/core/reports.py`) puts them in place after it, and the snapshot keeps both amounts, the reason and who.
- **Every edit or undo generates the report again**, so the preview, the files and what gets approved are the same generation.
- **The month locks once any of its generations was approved**, the rule cancelled check-ins follow (decision 0065). Regenerating later doesn't open it again, and there is no unlocking.
- **The edit wins** over a calculated amount that changed since, and the screen says so.
- **Approving is refused (`report_outdated`) while the report lacks an edit**, when the rebuild after it failed. It compares amounts and reasons, not times, so a wrong server clock can't hide one.
- **The recipients get only the final amount.** The original and the reason, which can be personal, stay on the managers' screen and in the activity log.
- **`reports.manage`** (owner and managers): whoever approves can edit. One route, `POST /api/reports/{month}/edits`; `amount_agorot: null` undoes.
- ₪0 to ₪10,000, the price limit, to catch extra digits.

## Consequences
- A sent month still regenerates identically: its edits are part of its history, and can't change any more.
- Only the amount changes. If the plan was wrong, the report still names it beside the corrected amount.
- An edit whose customer has no row any more (a card partner whose check-ins that month were all cancelled) applies to nothing.
- Each edit adds a generation, and two log entries: the edit and the generation.
- An edit made after the scheduled email makes a new generation, which shows as not emailed to the manager, as Regenerate does.
- A mistake found after approving is settled outside the system.
- The migration's `downgrade()` refuses while any edit exists.
