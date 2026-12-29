"""The monthly report: what each customer pays for a month, worked out from
history only (design doc: "Monthly report"; decisions 0042, 0043).

One row per customer with something to pay or covered that month. Each
thing they had in the month is a **charge**:

- **Monthly**: its price; it ends on the month's last day.
- **Single entry**: the month's check-ins not charged to a punch card,
  times its price; no end date. A repeat within 4 hours is never stored, so it
  never counts.

A cancelled check-in (requested change 7) counts nowhere here: not for
single entry, a card's entries left on the 1st, or a partner's shared-card
row. Only this month's check-ins, or last month's until its report is
approved, can be cancelled, so a report that went out regenerates the
same.
- **Punch card bought this month**: its price; it ends on its last valid
  day (the day before ``expires_on``, as the screens show it).
- **Punch card bought in either of the two months before** that still had
  entries left on this month's 1st: 0, with the same end date (decision
  0059: a card counts through the end of the second month after it's
  bought).
- **A shared punch card**, for its partner (decision 0057): 0, with the
  card's end date, marked as the buyer's card, in each month the partner
  checked in on it. Check-ins are never changed and a partner can't be
  removed once they've used the card, so a past month regenerates the same.

Plan choices are read with ``app.core.plans.is_active()``: a choice counts
while nothing replaces it, and a "no plan" row covers nothing (decision
0026). Prices are the ones copied onto the choice or the card, never the
price table, so a past month regenerates the same.

A customer with two charges in one month (a card that ran out, then a
plan) gets one row: the payments added up, the plan types in the order they
were made, and the end date of the latest one.

A special group's members come in their own section, after everyone else.
The group is the one the customer was in when the month ended, so changing
it later leaves a past month's sections as they were. It only places the
row: the amounts are the prices already copied onto the choice or the card.

A guest's row names their host (decision 0074), for the month's single entry
only; it never changes an amount. It can be changed until the report is
approved, so a report that went out regenerates the same.

A manager can change what a customer pays before the report is approved
(``app.core.report_edits``). ``calculate()`` knows nothing of that: each
generation calculates, then ``apply_edits()`` puts the edited amounts in
place, keeping the calculated ones beside them. So an edit survives a
regeneration, and a sent month regenerates the same.

This module only reads, inside the caller's transaction.
"""

from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from itertools import groupby

from sqlalchemy import and_, case, func, select
from sqlalchemy.orm import Session, aliased, selectinload

from app.core.clock import start_of_local_day
from app.core.groups import group_names_at
from app.core.guest_hosts import hosts_of
from app.core.models import (
    CARD_ENTRIES,
    CheckIn,
    Customer,
    Plan,
    PlanChoice,
    PunchCard,
    ReportEdit,
    not_cancelled,
)
from app.core.months import Month
from app.core.plans import is_active


@dataclass(frozen=True)
class RowEdit:
    """A manager's change to a row's payment (``app.core.report_edits``)."""

    # What the customer would pay without the edit.
    calculated_agorot: int
    reason: str
    # Who made the edit, by their name when the report was generated.
    staff_name: str
    # The calculated amount isn't what it was when the edit was made.
    calculated_changed: bool


@dataclass(frozen=True)
class ReportRow:
    """One customer's line in a month's report."""

    customer_id: int
    first_name: str
    last_name: str
    # Every plan the customer had in the month, in the order they were made.
    plans: tuple[Plan, ...]
    payment_agorot: int
    # The latest plan's end; ``None`` when that's single entry.
    ends_on: date | None
    # For each of ``plans``, the buyer's name when it's a punch card shared
    # with this customer, else ``None``. Empty when none is (decision 0057).
    shared_card_of: tuple[str | None, ...] = ()
    # The special group the customer was in when the month ended, by the
    # name it had when the report was generated.
    group: str | None = None
    # Whose guest the customer was, on the month's single entry.
    host: str | None = None
    # Set when a manager changed ``payment_agorot``. Never by
    # ``calculate()``: ``apply_edits()`` does, after it.
    edit: RowEdit | None = None


@dataclass(frozen=True)
class MonthReport:
    month: Month
    # Customers in no special group first, then each group's, by its name.
    rows: tuple[ReportRow, ...]

    @property
    def sections(self) -> list[tuple[str | None, list[ReportRow]]]:
        """The rows by special group, ``None`` (no group) first. Only
        groups with a row have a section."""
        return [(name, list(rows)) for name, rows in groupby(self.rows, _group)]

    @property
    def total_agorot(self) -> int:
        return sum(row.payment_agorot for row in self.rows)


def _group(row: ReportRow) -> str | None:
    return row.group


@dataclass(frozen=True)
class _Charge:
    plan: Plan
    payment_agorot: int
    ends_on: date | None
    # When the choice was made or the card bought: orders a row's charges.
    made_at: datetime
    made_id: int
    # The buyer's name, for a partner's share of a card.
    shared_card_of: str | None = None


def calculate(db: Session, month: Month) -> MonthReport:
    """The report for ``month``, from the plan choices, punch cards and
    check-ins on record. Rows are sorted by last name, then first name,
    within each section."""
    starts = start_of_local_day(_first_day(month))
    ends = start_of_local_day(_first_day(month.plus(1)))
    charges: dict[int, list[_Charge]] = defaultdict(list)
    for customer_id, charge in [
        *_plan_charges(db, month, starts, ends),
        *_card_charges(db, month, starts),
        *_shared_card_charges(db, starts, ends),
    ]:
        charges[customer_id].append(charge)
    customers = db.scalars(select(Customer).where(Customer.id.in_(charges))).all()
    groups = group_names_at(db, ends)
    hosts = _hosts_in(db, month)
    rows = [
        _row(
            customer,
            charges[customer.id],
            groups.get(customer.id),
            hosts.get(customer.id),
        )
        for customer in customers
    ]
    rows.sort(
        key=lambda row: (
            row.group is not None,
            row.group or "",
            row.last_name,
            row.first_name,
            row.customer_id,
        )
    )
    return MonthReport(month, tuple(rows))


def apply_edits(db: Session, report: MonthReport) -> MonthReport:
    """``report``, as calculated, with the month's edits in place. The
    manager's amount wins even if the calculated one has changed since; the
    row then says so. An edit whose customer has no row any more applies to
    nothing."""
    edits = current_edits(db, report.month)
    return replace(report, rows=tuple(_edited(row, edits) for row in report.rows))


def has_every_edit(db: Session, report: MonthReport) -> bool:
    """Whether a saved generation holds the month's edits as they stand
    now: false once one was made or undone after it. Compares the amounts and
    reasons themselves, not times, so a wrong clock can't hide an edit."""
    edits = current_edits(db, report.month)
    return all(
        _amount_and_reason(row) == _wanted(edits.get(row.customer_id))
        for row in report.rows
    )


def has_every_host(db: Session, report: MonthReport) -> bool:
    """Whether a saved generation names the month's hosts as they stand
    now: false once one was added, changed or removed after it."""
    hosts = _hosts_in(db, report.month)
    return all(row.host == hosts.get(row.customer_id) for row in report.rows)


def current_edits(db: Session, month: Month) -> dict[int, ReportEdit]:
    """Each edited customer's newest edit for ``month``. Customers put back
    on the calculated amount have none."""
    newest = (
        select(func.max(ReportEdit.id))
        .where(ReportEdit.month == month)
        .group_by(ReportEdit.customer_id)
    )
    edits = db.scalars(
        select(ReportEdit)
        .where(ReportEdit.id.in_(newest), ReportEdit.amount_agorot.is_not(None))
        .options(selectinload(ReportEdit.staff))
    )
    return {edit.customer_id: edit for edit in edits}


def _edited(row: ReportRow, edits: dict[int, ReportEdit]) -> ReportRow:
    edit = edits.get(row.customer_id)
    if edit is None or edit.amount_agorot is None or edit.reason is None:
        return row
    return replace(
        row,
        payment_agorot=edit.amount_agorot,
        edit=RowEdit(
            calculated_agorot=row.payment_agorot,
            reason=edit.reason,
            staff_name=edit.staff.display_name,
            calculated_changed=edit.calculated_agorot != row.payment_agorot,
        ),
    )


def _amount_and_reason(row: ReportRow) -> tuple[int, str] | None:
    return None if row.edit is None else (row.payment_agorot, row.edit.reason)


def _wanted(edit: ReportEdit | None) -> tuple[int | None, str | None] | None:
    return None if edit is None else (edit.amount_agorot, edit.reason)


def _hosts_in(db: Session, month: Month) -> dict[int, str]:
    """The host of each guest in ``month``, by the guest's customer id, from
    the single entries still in force."""
    rows = db.execute(
        select(PlanChoice.id, PlanChoice.customer_id).where(
            PlanChoice.plan == Plan.SINGLE_ENTRY,
            PlanChoice.start_month <= month,
            PlanChoice.end_month >= month,
            is_active(),
        )
    ).all()
    guests = {choice_id: customer_id for choice_id, customer_id in rows}
    return {guests[choice_id]: host for choice_id, host in hosts_of(db, guests).items()}


def _plan_charges(
    db: Session, month: Month, starts: datetime, ends: datetime
) -> list[tuple[int, _Charge]]:
    """The active plan choice covering ``month``, for each customer who has
    one (at most one each, decision 0025)."""
    choices = db.scalars(
        select(PlanChoice).where(
            PlanChoice.plan.is_not(None),
            PlanChoice.start_month <= month,
            PlanChoice.end_month >= month,
            is_active(),
        )
    ).all()
    visits = _single_entry_visits(db, starts, ends)
    result = []
    for choice in choices:
        plan, price = choice.plan, choice.unit_price_agorot
        # A real choice always has both (the ``no_plan_row_is_complete`` CHECK).
        if plan is None or price is None:
            raise ValueError(f"plan choice {choice.id} has no plan or price")
        if plan is Plan.MONTHLY:
            payment, ends_on = price, _last_day(month)
        else:
            payment, ends_on = visits.get(choice.customer_id, 0) * price, None
        charge = _Charge(plan, payment, ends_on, choice.chosen_at, choice.id)
        result.append((choice.customer_id, charge))
    return result


def _single_entry_visits(
    db: Session, starts: datetime, ends: datetime
) -> dict[int, int]:
    """Each customer's check-ins between ``starts`` and ``ends`` that no
    punch card paid for and weren't cancelled."""
    rows = db.execute(
        select(CheckIn.customer_id, func.count())
        .where(
            CheckIn.checked_in_at >= starts,
            CheckIn.checked_in_at < ends,
            CheckIn.punch_card_id.is_(None),
            not_cancelled(),
        )
        .group_by(CheckIn.customer_id)
    ).all()
    return {customer_id: count for customer_id, count in rows}


def _card_charges(
    db: Session, month: Month, starts: datetime
) -> list[tuple[int, _Charge]]:
    """Cards bought in ``month`` at their price, and cards bought in either
    of the two months before that still had entries on ``month``'s 1st, at
    0."""
    used_before = (
        select(func.count())
        .select_from(CheckIn)
        .where(
            CheckIn.punch_card_id == PunchCard.id,
            CheckIn.checked_in_at < starts,
            not_cancelled(),
        )
        .scalar_subquery()
    )
    rows = db.execute(
        select(PunchCard, used_before).where(
            PunchCard.bought_month.in_([month, month.plus(-1), month.plus(-2)])
        )
    ).all()
    result = []
    for card, used in rows:
        if card.bought_month == month:
            payment = card.price_agorot
        elif used < CARD_ENTRIES:
            payment = 0
        else:
            continue
        ends_on = card.expires_on - timedelta(days=1)
        charge = _Charge(Plan.PUNCH_CARD, payment, ends_on, card.bought_at, card.id)
        result.append((card.customer_id, charge))
    return result


def _shared_card_charges(
    db: Session, starts: datetime, ends: datetime
) -> list[tuple[int, _Charge]]:
    """A 0 charge for each partner who checked in on someone else's card
    between ``starts`` and ``ends`` (check-ins that weren't cancelled),
    made when they first used it."""
    buyer = aliased(Customer)
    in_month = and_(CheckIn.checked_in_at >= starts, CheckIn.checked_in_at < ends)
    rows = db.execute(
        select(
            CheckIn.customer_id,
            PunchCard,
            buyer.first_name,
            buyer.last_name,
            func.min(CheckIn.checked_in_at),
        )
        .join(PunchCard, PunchCard.id == CheckIn.punch_card_id)
        .join(buyer, buyer.id == PunchCard.customer_id)
        .where(CheckIn.customer_id != PunchCard.customer_id, not_cancelled())
        .group_by(CheckIn.customer_id, PunchCard.id)
        .having(func.sum(case((in_month, 1), else_=0)) > 0)
    ).all()
    return [
        (
            partner_id,
            _Charge(
                Plan.PUNCH_CARD,
                0,
                card.expires_on - timedelta(days=1),
                first_used,
                card.id,
                shared_card_of=f"{first_name} {last_name}",
            ),
        )
        for partner_id, card, first_name, last_name, first_used in rows
    ]


def _row(
    customer: Customer, charges: list[_Charge], group: str | None, host: str | None
) -> ReportRow:
    ordered = sorted(charges, key=lambda c: (c.made_at, c.plan, c.made_id))
    shared = tuple(charge.shared_card_of for charge in ordered)
    return ReportRow(
        customer_id=customer.id,
        first_name=customer.first_name,
        last_name=customer.last_name,
        plans=tuple(charge.plan for charge in ordered),
        payment_agorot=sum(charge.payment_agorot for charge in ordered),
        ends_on=ordered[-1].ends_on,
        shared_card_of=shared if any(shared) else (),
        group=group,
        host=host,
    )


def _first_day(month: Month) -> date:
    return date(month.year, month.month, 1)


def _last_day(month: Month) -> date:
    return _first_day(month.plus(1)) - timedelta(days=1)
