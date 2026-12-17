# 0063. The repeat window is 4 hours

- Status: Accepted; built in December 2026
- Date: 2026-12-17

## Context
Decision 0032 made a second check-in within 10 minutes "already checked in": nothing is recorded, so a reloaded page or a second scan isn't billed. The manager asked for a wider window (requested change 5, decided 2026-12-15): a customer who steps out and comes back later the same session, or scans again on the way out, should count once, not use a second punch-card entry or single entry.

## Options
- **Window length**: keep 10 minutes, or 4 hours (the manager's request).
- **Constant or setting**: a constant in `app/core/checkins.py`, or a manager-editable setting.
- **Where the window starts**: the last recorded visit, or the last attempt (a repeat would push the window on).

## Decision
- **4 hours**: `REPEAT_WINDOW` in `app/core/checkins.py`. A check-in within 4 hours of the customer's last recorded one is "already checked in": one visit, one punch-card entry, one single entry. Visits further apart count separately.
- **A constant, not a setting.** Nothing asked for it to change per gym.
- **From the last recorded visit.** A repeat records nothing, so it doesn't extend the window: 18:00 counts, 21:00 is a repeat, 22:00 counts again.
- The rest of 0032's rule is unchanged: any phone or method counts, it applies only within the same Israel month (the first visit of a month always counts and still shows the plan page), and it's checked after the health form and before the plan.
- The desk dialog says "less than 4 hours ago". The phone's "כבר נרשמת" is unchanged.

## Consequences
- A customer who really comes twice within 4 hours is billed once.
- No schema change and nothing stored changes: past months' visits were recorded under the 10-minute rule and keep their counts, so past reports regenerate identically. The new rule applies from the deploy on.
- Amends decision 0032 (10 minutes).
