# 0069. Special groups pay group prices, have no single entry, and get their own report sections

- Status: Accepted; built in December 2026
- Date: 2026-12-20

## Context
Some of the gym's customers belong to special groups (אוכלוסיות מיוחדות). They pay less, can't buy single entries, and the manager wants them apart from everyone else in the monthly report. Decision 0036 gave each plan one price for every customer, and decision 0017 has an instructor's check-in record single entry when nothing covers the customer. Neither works for a group's member.

## Options
What the groups pay:
- **A percentage off the normal prices**: gives uneven amounts that need a rounding rule, and changes whenever a normal price does. Not taken.
- **Set amounts, different for each group**: nobody asked for it, and the Prices screen would grow with every group. Not taken.
- **Set amounts, the same for every group.** Taken.

Where a customer's group is kept:
- **A column on `customers`**: simple, but changing a group would move the customer in past reports. Not taken.
- **A history table, whose newest row is the current group.** Taken.

An instructor checking in a member with no plan and no card:
- **Refuse, and send them to the manager**: the customer can't train when only an instructor is there. Not taken.
- **Record monthly for them**: charges for something the customer didn't pick. Not taken.
- **Let the instructor pick, at the check-in only.** Taken.

The report:
- **A sheet for each group, or a group column.** Not taken.
- **Sections in the one table**, everyone else first. Taken.

## Decision
- **Groups are data.** The owner and managers add and rename them in Settings (`customer_groups`); none ship in the code. A group can't be deleted.
- **A customer is in at most one group**, set by the owner or a manager on the customer page (`customers.set_group`). Every change is a new row in `customer_group_changes` (append-only, logged). Every role sees the group.
- **Group prices live in `prices`**, marked `for_groups`: one for monthly and one for the punch card, shared by every group, with the same "valid from" months, history and permissions as the regular ones. A CHECK refuses a group price for single entry.
- **An unset group price never falls back to the regular one**: the option shows as not set and can't be chosen. `price_for()` makes its caller say which price it wants.
- **Members choose monthly or the punch card**, at the group prices, everywhere. The server refuses single entry too. A check-in that sends it from a page opened before the customer joined is answered with the current options.
- **An instructor picks for a member** at a check-in, from the same options, and it's logged as theirs. That's the only time: they still can't choose on the customer page, or change or clear a plan. For everyone else their check-in still records single entry.
- **Joining or leaving changes nothing already bought.** The manager can correct this month's plan to the current price.
- **The report** lists everyone else first, then a section for each group with customers that month, in the preview, the Excel sheet and the PDF, with no totals. The group is the one the customer was in when the month ended, in Israel time. It only places the row; the amounts are the ones copied onto the choice or the card.

## Consequences
- **Put a customer in their group before they buy.** A punch card can't be corrected or cancelled, so one bought at the regular price stays.
- **Group prices must be entered before members check in**, or they can't choose anything.
- A member can share their cheaper card with someone outside the group; the gym decides whether that's allowed (decision 0057's rules are unchanged).
- Single entry chosen before joining still covers that month, until the manager corrects it.
- Renaming a group shows the new name when a past month is generated again; its sections and figures stay the same.
- Reports saved before this open without sections.
- **The migrations** (`60578658abcf`, `2e86be830c76`) add two tables and rebuild `prices`, where every existing price becomes a regular one: back up first. Their downgrades refuse once a group or a group price exists.
- Not built: a group on the new-customer form or the phone's sign-up, a group filter or column on the customer list, the dashboard or the check-in lists, and the group's name on the phone.
- Amends decisions 0017 (an instructor picks for a group's member) and 0036 (one regular price per plan, plus one for the groups).
