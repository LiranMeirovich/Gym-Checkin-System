# 0062. Health forms end on 31 December of the year they're signed

- Status: Accepted; built in December 2026. The pre-launch cut-off is temporary: remove it with `GYM_LAUNCH_MONTH` from 1 January 2028, not before (decision 0072).
- Date: 2026-12-15

## Context
Decision 0031 stored each form's last valid day as 12 months after signing, "for now". The official health declaration says it is valid for the calendar year, and the manager asked for the system to match (requested change 2c, decided 2026-12-15).

Two things stood in the way:
- `health_forms` has a CHECK `expires_on > signed_on`. A form signed on 31 December would end that same day, so the database would refuse it.
- Pilot customers have signed forms since November 2026, stored with a year from signing. The gym wants everyone to sign again for the launch on 1 January 2027. `health_forms` is append-only (triggers refuse UPDATE and DELETE), so the stored dates can't be changed.

## Options
A form signed late in the year:
- **No carry-over**: it ends on 31 December, even one signed that day.
- **Carry-over**: a form signed in December (or on 31 December only) counts through the next year. This was rejected because it doesn't match the official form's year.

A form signed on 31 December:
- **(a) Relax the CHECK to `>=`** in a migration, so the form lasts that one day.
- **(b) The next-year exception**: no migration, but it's a carry-over.
- **(c) Refuse signing on 31 December**: the customer couldn't train that day.

Pilot forms:
- **Rewrite their `expires_on`**: refused by the append-only triggers, and it changes history.
- **Cut them off when read**: a form signed before the launch month counts only until the day before it, through the pilot's `GYM_LAUNCH_MONTH` (decision 0060). Nothing to run on the night.

## Decision
- **A new form ends on 31 December of the year it's signed**, with no carry-over (`expires_on()` in `app/core/health_forms.py`).
- **Option (a):** migration `54d5cb7b8373` replaces the CHECK with `expires_on_or_after_signed` (`expires_on >= signed_on`). The table is rebuilt with its rows and triggers, and the downgrade refuses while a one-day form exists.
- **Pilot forms end at the launch, when read** (the developer's choice). With `GYM_LAUNCH_MONTH` set, `last_day()` gives a form signed before the launch month the day before that month as its last day. `_last_day_column()` does the same inside queries. Every check uses it: check-in, the form status, the doctor's note flow and the review lists. The screens show that date (the status, the review list and the customer's form history). The rows and their PDFs keep the dates they were signed with.
- A form signed during the pilot is saved with that cut-off date too (`new_form_last_day()`): stored, promised under the form, and printed on the PDF. With a January launch this is 31 December anyway. It only matters if the setting ever names another month.

## Consequences
- **Everyone signs again on 1 January.** Every form ends on the same day, so on 1 January every customer signs a new form before their first check-in: on the phone, or at the desk PC with staff. The manager should expect the rush. No screen warns about it (the expiring list has been off the dashboard since decision 0041).
- A form signed on 31 December lasts one day.
- **Deploy before 1 January 2027**, with `GYM_LAUNCH_MONTH=2027-01` in the server's `.env` (already set for decision 0060). Until then, pilot forms keep their stored 2027 dates. Back up before running the migration, because it rebuilds the table that holds every signed PDF.
- **To remove, from 1 January 2028 (decision 0072),** with the rest of `GYM_LAUNCH_MONTH`: `launch_cut_off()`, `new_form_last_day()`'s cut-off, `_last_day_column()`'s `case` and `last_day()`'s cut-off, plus their tests. By then every pilot form has been replaced or passed its stored date, so removing them changes nothing.
- Amends decision 0031 (12 months from signing).
