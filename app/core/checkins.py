"""Check-ins (design doc: "Check-in flow", "Manual check-in", "The monthly
choice"; decisions 0004, 0017, 0025, 0032).

Every check-in runs the same checks in order:

0. **The gym is open:** from 15 minutes before a shift opens until it
   closes, by the opening hours (requested change 6). Outside them
   nothing is recorded (``GymClosedError``, with the next opening), for
   phone and desk alike; staff can't override it. Until regular hours are
   entered, check-ins aren't limited.
1. **A signed health form** that hasn't expired on the day, in Israel
   time. Without one, nothing is recorded (``HealthFormRequiredError``):
   the gym isn't insured (decision 0004). A form waiting for a doctor's
   note lets the customer in; the manager reviews it (decision 0041). So
   does an under-18's form still waiting for a parent's signature.
2. **Not a repeat:** a second check-in by the same customer within
   ``REPEAT_WINDOW`` of the last one that wasn't cancelled, by any method,
   in the same month, is
   "already checked in". Nothing new is recorded, so it doesn't count as
   another single entry. A first visit just after midnight on the 1st is
   never a repeat of the evening before: it belongs to the new month.
3. **An active punch card, or else a plan covering this month.** A card
   that counts today, the customer's own or one they're the partner on,
   pays for the visit with one entry, in any month, with no plan page.
   It comes first: a partner linked while their month had single entry
   uses the card from then on (decision 0057). With neither, the phone shows the plan page
   (``PlanRequiredError``, with the plans and the punch card); the option
   the customer taps comes back with the next call, which chooses the plan
   (or buys the card and uses its first entry) and checks in, in the same
   transaction. An option sent when the month is already covered, or a
   card already counts (another phone, or the manager, got there first),
   is ignored: the customer checks in under what covers them. One this
   customer isn't offered (single entry, from a page opened before they
   joined a special group) is answered with the options again.
4. **Recorded**, and the phone counts as used (``last_seen_at``).

A manual check-in at the desk (``check_in_manually``) runs the same order,
records the staff member instead of a phone, and differs only at step 3:
a staff member who may choose plans (the manager) is asked for one, like
the phone, and may also sell a punch card; anyone else (an instructor)
gets single entry for the month, chosen in their name (decision 0017). A
special group's member has no single entry, so for them an instructor is
asked for a plan or a punch card too, at this check-in only. An
active card pays for the visit whoever checks the customer in. A price
that isn't set refuses it either way (``PriceNotSetError``). The
single-entry price is always set in practice, so that refusal has no
fallback of its own.

**Cancelling** (``cancel_checkin``, requested change 7): the manager or
owner cancels a check-in made by mistake. Nothing is changed or deleted: a
``checkin_cancellations`` row is added and logged. From then on the visit
counts nowhere (``not_cancelled()``): not for single entry, its card's
entries (one comes back), the report or the repeat window. A plan chosen
or a card bought with it stays; the manager corrects the plan separately.
Only a check-in from this month, or from last month until its report was
approved (Approve and send), may be cancelled, so a report that went out
never changes.

Every function works inside the caller's transaction and never commits.
A customer checking in on their own phone is not a staff change and isn't
written to the activity log (decision 0021); a manual check-in is.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.core.activity_log import Action, Target, record
from app.core.clock import local_today, start_of_local_day, to_local, utc_now
from app.core.customers import CustomerInactiveError
from app.core.groups import in_a_group
from app.core.guest_hosts import HostNotAllowedError
from app.core.health_forms import HealthFormStatus, health_form_status
from app.core.models import (
    CheckIn,
    CheckInCancellation,
    CheckInMethod,
    Customer,
    DeviceSession,
    Plan,
    PlanChoice,
    PunchCard,
    StaffUser,
    not_cancelled,
)
from app.core.months import Month
from app.core.opening_hours import is_open, next_opening
from app.core.permissions import Permission, has_permission
from app.core.plans import (
    PlanOption,
    check_in_options,
    choose_plan_at_check_in,
    choose_plan_by_customer,
    covering_choice,
)
from app.core.punch_cards import CardBalance, active_card, buy_card, card_balance
from app.core.report_delivery import was_approved, was_generated

# A check-in this soon after the last recorded one is "already checked in":
# leaving and coming back within 4 hours is one visit (design doc: "Rules
# the code and database enforce"; decision 0032, amended by 0063). A repeat
# records nothing, so it doesn't restart the window.
REPEAT_WINDOW = timedelta(hours=4)
# How many check-ins the customer page shows (decision 0037).
HISTORY_LENGTH = 10
# No check-in is older than the system. An earlier day is a typing mistake,
# and one near year 1 can't be turned into UTC.
FIRST_DAY = date(2000, 1, 1)


class HealthFormRequiredError(ValueError):
    """The customer has no signed health form today: never signed, or the
    newest has expired."""

    def __init__(self, status: HealthFormStatus) -> None:
        super().__init__(f"health form is {status.state.value}")
        self.status = status


class GymClosedError(ValueError):
    """The gym is closed now. ``next_opening`` is when the next shift opens
    (the gym's time zone), or None if nothing opens in the next two
    weeks."""

    def __init__(self, next_opening: datetime | None) -> None:
        super().__init__("the gym is closed")
        self.next_opening = next_opening


class PlanRequiredError(ValueError):
    """No plan covers ``month``, no punch card counts today, and nothing was
    chosen. ``options`` are the plans and the punch card with their prices;
    one without a price can't be chosen."""

    def __init__(self, month: Month, options: list[PlanOption]) -> None:
        super().__init__(f"no plan covers {month}")
        self.month = month
        self.options = options


class PlanNotAllowedError(ValueError):
    """A staff member without ``plans.choose`` sent a plan with a manual
    check-in. Instructors choose one only for a special group's member
    (decision 0017)."""


class DayOutOfRangeError(ValueError):
    """Check-ins were asked for on a day that can't have any: after today,
    or before ``FIRST_DAY``."""


class CancelRefusal(StrEnum):
    # The check-in was cancelled already.
    ALREADY_CANCELLED = "already_cancelled"
    # From before last month.
    TOO_OLD = "too_old"
    # From last month, whose report was approved and sent.
    REPORT_SENT = "report_sent"


class CancelRefusedError(ValueError):
    def __init__(self, refusal: CancelRefusal) -> None:
        super().__init__(refusal.value)
        self.refusal = refusal


@dataclass(frozen=True)
class Cancelled:
    check_in: CheckIn
    # The check-in's month, when it already has a generated report made
    # before this cancellation: the manager generates it again before
    # sending. None otherwise.
    report_to_regenerate: Month | None


class Outcome(StrEnum):
    CHECKED_IN = "checked_in"
    # Within REPEAT_WINDOW of the last check-in; nothing new was recorded.
    ALREADY_CHECKED_IN = "already_checked_in"


@dataclass(frozen=True)
class CheckInResult:
    outcome: Outcome
    # The new check-in, or the recent one this repeats.
    check_in: CheckIn
    # The plan covering this month, never a "no plan" row. ``None`` when a
    # punch card paid for the visit, or for a repeat whose month has since
    # lost its plan (the manager cleared it).
    plan: PlanChoice | None
    # The punch card this visit used an entry of, with its balance after
    # it; for a repeat, the card the first visit used. ``None`` otherwise.
    card: CardBalance | None = None


def check_in_by_phone(
    db: Session,
    device: DeviceSession,
    plan: Plan | None = None,
    *,
    host: str | None = None,
) -> CheckInResult:
    """Check in the customer whose phone is ``device``, choosing ``plan``
    first if no plan covers this month. ``host`` is the host's name when
    they're a guest choosing single entry; like ``plan``, it's ignored when
    the customer is already covered.

    Raises ``CustomerInactiveError``, ``GymClosedError``,
    ``HealthFormRequiredError``, ``PlanRequiredError`` or
    ``PriceNotSetError`` (the chosen plan or card has no price), checked in
    that order. Nothing is recorded when it
    raises.
    """
    customer = device.customer
    visit = _first_checks(db, customer)
    if visit.recent is not None:
        device.last_seen_at = visit.now
        db.flush()
        return _repeat(db, customer, visit.month, visit.recent)

    covering, card = _what_pays(db, customer, visit, plan, by=None, host=host)
    check_in = CheckIn(
        customer_id=customer.id,
        checked_in_at=visit.now,
        method=CheckInMethod.PHONE,
        device_session_id=device.id,
        punch_card_id=None if card is None else card.id,
    )
    db.add(check_in)
    device.last_seen_at = visit.now
    db.flush()
    return _checked_in(db, check_in, covering, card)


def check_in_manually(
    db: Session,
    customer: Customer,
    *,
    by: StaffUser,
    plan: Plan | None = None,
    host: str | None = None,
) -> CheckInResult:
    """Staff member ``by`` checks ``customer`` in at the desk. If no plan
    covers this month and no punch card counts today, ``by`` chooses
    ``plan`` (or sells a punch card) when they may choose plans or the
    customer is in a special group, and gets single entry otherwise
    (decision 0017). A plan sent when the
    customer is already covered is ignored, as on the phone, and so is
    ``host``, a guest's host for a new single entry.

    Raises ``PlanNotAllowedError`` (a plan sent by someone who may not
    choose one), then ``CustomerInactiveError``, ``GymClosedError``,
    ``HealthFormRequiredError``, ``PlanRequiredError`` or
    ``PriceNotSetError``, in that order. Nothing is recorded or logged
    when it raises, nor for a repeat.
    """
    # A special group's member has no single entry to fall back on.
    may_choose = has_permission(by.role, Permission.PLANS_CHOOSE) or in_a_group(
        db, customer
    )
    if plan is not None and not may_choose:
        raise PlanNotAllowedError("only staff who choose plans may send one")
    visit = _first_checks(db, customer)
    if visit.recent is not None:
        return _repeat(db, customer, visit.month, visit.recent)

    if not may_choose:
        plan = Plan.SINGLE_ENTRY
    covering, card = _what_pays(db, customer, visit, plan, by=by, host=host)
    check_in = CheckIn(
        customer_id=customer.id,
        checked_in_at=visit.now,
        method=CheckInMethod.MANUAL,
        staff_user_id=by.id,
        punch_card_id=None if card is None else card.id,
    )
    db.add(check_in)
    db.flush()
    record(
        db,
        by,
        Action.CHECKIN_MANUAL,
        Target.CHECKIN,
        check_in.id,
        after={
            "customer_id": customer.id,
            "plan_choice_id": None if covering is None else covering.id,
            "punch_card_id": None if card is None else card.id,
        },
    )
    return _checked_in(db, check_in, covering, card)


def cancel_checkin(db: Session, check_in: CheckIn, *, by: StaffUser) -> Cancelled:
    """Staff member ``by`` cancels ``check_in`` (logged). Permission is the
    caller's check (``checkins.cancel``).

    Raises ``CancelRefusedError``: already cancelled, from before last
    month, or from last month once its report was approved. Nothing is
    recorded when it raises.
    """
    refusal = cancel_refusal(db, check_in)
    if refusal is not None:
        raise CancelRefusedError(refusal)
    month = _local_month(check_in)
    cancellation = CheckInCancellation(checkin=check_in, staff_user_id=by.id)
    db.add(cancellation)
    db.flush()
    record(
        db,
        by,
        Action.CHECKIN_CANCEL,
        Target.CHECKIN,
        check_in.id,
        after={
            "customer_id": check_in.customer_id,
            "punch_card_id": check_in.punch_card_id,
        },
    )
    return Cancelled(check_in, month if was_generated(db, month) else None)


def cancel_refusal(db: Session, check_in: CheckIn) -> CancelRefusal | None:
    """Why ``check_in`` can't be cancelled now, or ``None`` if it can. Only
    reads. The rule ``cancel_checkin`` applies."""
    return _refusal(check_in, Month.current(), lambda month: was_approved(db, month))


def cancellable(db: Session, check_ins: list[CheckIn]) -> set[int]:
    """The ids of ``check_ins`` that can be cancelled now, by the same rule
    as ``cancel_refusal``, for the customer page's buttons. Reads last
    month's approval once. Only reads."""
    approved: dict[Month, bool] = {}

    def was_approved_once(month: Month) -> bool:
        if month not in approved:
            approved[month] = was_approved(db, month)
        return approved[month]

    this_month = Month.current()
    return {
        check_in.id
        for check_in in check_ins
        if _refusal(check_in, this_month, was_approved_once) is None
    }


def _refusal(
    check_in: CheckIn, this_month: Month, approved: Callable[[Month], bool]
) -> CancelRefusal | None:
    """The cancel rule: not cancelled yet, and from ``this_month``, or from
    last month while ``approved`` says its report wasn't approved."""
    if check_in.cancellation is not None:
        return CancelRefusal.ALREADY_CANCELLED
    month = _local_month(check_in)
    if month == this_month:
        return None
    if month != this_month.plus(-1):
        return CancelRefusal.TOO_OLD
    if approved(month):
        return CancelRefusal.REPORT_SENT
    return None


def _local_month(check_in: CheckIn) -> Month:
    """The gym's month the check-in was made in."""
    return Month.of(to_local(check_in.checked_in_at).date())


def recent_checkins(
    db: Session, customer: Customer, *, limit: int = HISTORY_LENGTH
) -> list[CheckIn]:
    """The customer's latest check-ins, newest first, by any method,
    cancelled ones included (each with its ``cancellation``). Only reads,
    and isn't logged: it's what every staff member sees on the customer
    page."""
    if limit < 1:
        raise ValueError("limit must be at least 1")
    return list(
        db.scalars(
            select(CheckIn)
            .options(selectinload(CheckIn.cancellation))
            .where(CheckIn.customer_id == customer.id)
            .order_by(CheckIn.checked_in_at.desc(), CheckIn.id.desc())
            .limit(limit)
        )
    )


def checkins_on(db: Session, day: date) -> list[CheckIn]:
    """Every check-in on the Israel-local ``day``, by any method and any
    customer, newest first, each with its customer and ``cancellation``
    loaded; cancelled ones included. Only reads, and isn't logged. Today's
    are what every staff member sees on the dashboard, the instructor's
    answer to fake check-ins (design doc: "Fake check-ins"); an earlier
    day's are the caller's check (``checkins.view_past``).

    Raises ``DayOutOfRangeError`` for a day after today or before
    ``FIRST_DAY``."""
    if not FIRST_DAY <= day <= local_today():
        raise DayOutOfRangeError(f"no check-ins on {day}")
    return list(
        db.scalars(
            select(CheckIn)
            .options(joinedload(CheckIn.customer), selectinload(CheckIn.cancellation))
            .where(
                CheckIn.checked_in_at >= start_of_local_day(day),
                CheckIn.checked_in_at < start_of_local_day(day + timedelta(days=1)),
            )
            .order_by(CheckIn.checked_in_at.desc(), CheckIn.id.desc())
        )
    )


@dataclass(frozen=True)
class _Visit:
    """What the first checks found: the one reading of the clock the whole
    check-in uses, its Israel month, and the recent check-in this one
    repeats, if any."""

    now: datetime
    today: date
    month: Month
    recent: CheckIn | None


def _what_pays(
    db: Session,
    customer: Customer,
    visit: _Visit,
    plan: Plan | None,
    *,
    by: StaffUser | None,
    host: str | None,
) -> tuple[PlanChoice | None, PunchCard | None]:
    """Step 3: the punch card that counts today, else the plan covering
    the visit's month, else ``plan`` chosen (or the card bought) by the
    customer when ``by`` is ``None``, or by staff member ``by``. Exactly
    one of the two comes back.

    Raises ``PlanRequiredError`` when nothing covers the customer and no
    ``plan`` this customer is offered was sent, or what choosing or buying
    raises."""
    current = active_card(db, customer, visit.today)
    if current is not None:
        return None, current.card
    covering = covering_choice(db, customer, visit.month)
    if covering is not None:
        return covering, None
    options = check_in_options(db, customer, visit.month)
    if plan is None or plan not in {option.plan for option in options}:
        raise PlanRequiredError(visit.month, options)
    if host is not None and plan is not Plan.SINGLE_ENTRY:
        raise HostNotAllowedError("only a single entry has a host")
    if plan is Plan.PUNCH_CARD:
        return None, buy_card(db, customer, visit.month, visit.today, by=by)
    if by is None:
        return choose_plan_by_customer(db, customer, plan, visit.month, host=host), None
    return choose_plan_at_check_in(
        db, customer, plan, visit.month, by=by, host=host
    ), None


def _checked_in(
    db: Session,
    check_in: CheckIn,
    covering: PlanChoice | None,
    card: PunchCard | None,
) -> CheckInResult:
    """The answer for a new check-in, with the card's balance after it."""
    return CheckInResult(
        Outcome.CHECKED_IN,
        check_in,
        covering,
        None if card is None else card_balance(db, card),
    )


def _repeat(
    db: Session, customer: Customer, month: Month, recent: CheckIn
) -> CheckInResult:
    """A repeat of ``recent``, with the plan covering ``month`` now, or the
    card ``recent`` used, with its balance now."""
    card = recent.punch_card
    if card is not None:
        # A card paid; a partner's month may still have its single entry.
        return CheckInResult(
            Outcome.ALREADY_CHECKED_IN, recent, None, card_balance(db, card)
        )
    return CheckInResult(
        Outcome.ALREADY_CHECKED_IN, recent, covering_choice(db, customer, month)
    )


def _first_checks(db: Session, customer: Customer) -> _Visit:
    """Steps 0 to 2, shared by every way of checking in: an active
    customer, the gym open, a signed form that hasn't expired, and whether
    this is a repeat.

    One reading of the clock for the whole check-in: the form's day, the
    month, the repeat window and the plan choice all follow from it, so a
    tap at midnight can't split them across two months.
    """
    if not customer.active:
        raise CustomerInactiveError("reactivate the customer first")
    now = utc_now()
    if not is_open(db, now):
        raise GymClosedError(next_opening(db, now))
    local_now = to_local(now)
    today = local_now.date()
    form = health_form_status(db, customer, today)
    if not form.allows_check_in:
        raise HealthFormRequiredError(form)
    # A repeat only within this month: the first visit of a month is never
    # swallowed by a late visit the evening before, so it still gets the
    # plan page and is counted in its own month.
    month_start = local_now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    recent = _recent(db, customer, after=now - REPEAT_WINDOW, from_=month_start)
    return _Visit(now, today, Month.of(today), recent)


def _recent(
    db: Session, customer: Customer, *, after: datetime, from_: datetime
) -> CheckIn | None:
    """The customer's latest check-in that wasn't cancelled, by any
    method, later than ``after`` and no earlier than ``from_``."""
    return db.scalar(
        select(CheckIn)
        .where(
            not_cancelled(),
            CheckIn.customer_id == customer.id,
            CheckIn.checked_in_at > after,
            CheckIn.checked_in_at >= from_,
        )
        .order_by(CheckIn.checked_in_at.desc(), CheckIn.id.desc())
        .limit(1)
    )
