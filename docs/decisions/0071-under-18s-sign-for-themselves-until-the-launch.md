# 0071. Under-18s sign for themselves until the launch

- Status: Accepted; built in December 2026. Temporary: remove it with `GYM_LAUNCH_MONTH` from 1 January 2028, not before (decision 0072).
- Date: 2026-12-23

## Context
Decision 0067 has a parent sign an under-18's health form from an emailed link. During the pilot the app's forms don't count: every customer has a signed paper form, and everyone signs again in January (decision 0062). Asking parents now would mean asking them twice within weeks.

## Options
- **How to switch it off:** comment the parent rule out and deploy again on 1 January, or tie it to `GYM_LAUNCH_MONTH` (decision 0060), which already marks the pilot.
- **Forms already waiting for a parent:** leave them waiting, with their amber rows and reminders, or stop counting them so the child signs again.

## Decision
- **Tied to `GYM_LAUNCH_MONTH`.** Until the launch month begins (`in_pilot()` in `app/core/health_forms.py`), an under-18 signs like an adult, on the phone and at the desk. The form counts until the day before the launch, like every pilot form. A "yes" goes to the manager's review as usual.
- **Forms already waiting stop waiting.** The child signs a new form on their next visit, there's no amber row, and the emailed link answers "no longer valid". The gym gets a real signed form with its PDF, and any "yes" reaches the manager.
- **From the launch month the parent rule applies again by itself**, with no deploy.

## Consequences
- Until the launch the app holds no parent's signature for under-18s who signed this way. Accepted by the developer: the paper forms cover the pilot.
- A form an under-18 signed as an adult, under a birth date since corrected, also counts during the pilot. It ends at the launch like the rest.
- It depends on `GYM_LAUNCH_MONTH` being set on the server. Unset, the parent rule applies, now and after the launch.
- No schema change; rows and PDFs aren't touched.
- To remove, from 1 January 2028 (decision 0072): `in_pilot()` and its uses in `health_forms.py`, the cut-off line in `_counts()`, the demo data's two branches, and their tests.
- Amends decision 0067.
