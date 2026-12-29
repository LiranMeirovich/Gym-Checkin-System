# 0073. The reason for a changed amount is sent with the report

- Status: Accepted; built in December 2026 (amends 0070)
- Date: 2026-12-29

## Context
Managers can change what a customer pays in a report, and must give a reason (decision 0070). The recipients got only the final amount: the reason could be personal, so it stayed on the managers' screen. But an amount that doesn't match the plan needs explaining to the people who receive the report. Requested change 11 (guest entry) also needs a place in the files for a short note about a customer.

## Options
- **What the recipients see:** only the final amount, as before; the amount and the reason; or those and the calculated amount and who changed it.
- **Keeping private things out:** a separate note field beside a private reason; or one field, with the edit window saying it's sent.
- **Reasons typed before this, as private:** hide them in code; or no special handling.
- **The PDF page:** landscape, with more room for notes; or portrait, with narrower columns.

## Decision
- **The Excel and the PDF have a last column, "הערה"**, with the reason for a changed amount. It's always there, and empty for everyone else. The calculated amount and who changed it stay on the managers' screen and in the activity log.
- **One field.** It's still called "סיבה", and the edit window says that it's sent with the report and that private information, medical above all, doesn't belong in it.
- **`note()` in `app/core/report_files.py` is the one place that decides a row's note**, for both files. It reads the reason from the generation's snapshot, so there's no schema, route or calculation change.
- **No handling of older reasons.** A month can be edited only once it has ended, so none exist for December 2026 if this is deployed before anyone edits that month. Its report isn't approved anyway (decision 0072).
- **Portrait**, so the report keeps its look.

## Consequences
- The recipients can read a changed amount without asking the gym.
- Nothing checks what a manager writes, and a note that was sent can't be taken back.
- A reason typed as private for an earlier month appears if that month is generated again, or emailed, after this is deployed: check those months on the Reports screen first.
- Files already saved get the column only when their month is generated again. The amounts of a past month never change.
- In the PDF, a note near the 200-character limit makes its row about nine lines tall, and letters Heebo lacks print blank.
- In the files a note is always one paragraph: line breaks, and characters Excel can't store (some pasted from Word), become spaces, so they can't stop a report from being made. The managers' screen keeps the reason as typed.
