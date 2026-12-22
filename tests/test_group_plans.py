"""What a special group's members can have and what it costs them: monthly
and the punch card at the groups' prices, no single entry, and an
instructor who picks for them at a check-in. Names, numbers and amounts are
made up."""

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import checkins, months, punch_cards
from app.core.activity_log import Action
from app.core.checkins import (
    Outcome,
    PlanNotAllowedError,
    PlanRequiredError,
    check_in_by_phone,
    check_in_manually,
)
from app.core.db import get_engine
from app.core.groups import add_group, set_group
from app.core.models import (
    ActivityLogEntry,
    CheckIn,
    Customer,
    CustomerGroup,
    DeviceSession,
    HealthForm,
    Plan,
    PlanChoice,
    Price,
    PunchCard,
    StaffUser,
)
from app.core.months import Month
from app.core.permissions import Role
from app.core.plans import (
    NoChangeError,
    NotAChoiceError,
    PlanOption,
    PriceNotSetError,
    check_in_options,
    choose_plan,
    correct_plan,
    plan_options,
    plan_overview,
)

# Midday on 15 November 2026, UTC (14:00 in Israel).
START = datetime(2026, 11, 15, 12, 0, tzinfo=UTC)
THIS_MONTH = Month(2026, 11)

REGULAR = {Plan.MONTHLY: 25000, Plan.SINGLE_ENTRY: 4000, Plan.PUNCH_CARD: 50000}
GROUPS = {Plan.MONTHLY: 15000, Plan.PUNCH_CARD: 30000}


class Clock:
    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture(autouse=True)
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    clock = Clock()
    for module in (checkins, months, punch_cards):
        monkeypatch.setattr(module, "utc_now", clock)
    return clock


@pytest.fixture
def db(migrated_db: Path) -> Iterator[Session]:
    with Session(get_engine()) as session:
        yield session


def add_staff(db: Session, name: str, role: Role) -> StaffUser:
    member = StaffUser(display_name=name, role=role, pin_hash="$argon2id$fake")
    db.add(member)
    db.flush()
    return member


@pytest.fixture
def manager(db: Session) -> StaffUser:
    return add_staff(db, "Dana", Role.MANAGER)


@pytest.fixture
def instructor(db: Session) -> StaffUser:
    return add_staff(db, "Yoni", Role.INSTRUCTOR)


@pytest.fixture
def customer(db: Session) -> Customer:
    """A regular customer with a valid health form."""
    customer = Customer(
        first_name="Noa",
        last_name="Levi",
        phone="+972501234567",
        date_of_birth=date(1990, 5, 1),
    )
    db.add(customer)
    db.flush()
    db.add(
        HealthForm(
            customer_id=customer.id,
            form_version="test",
            answers_json="{}",
            needs_doctor_note=False,
            signer_name="Noa Levi",
            signed_by_guardian=False,
            signed_on=date(2026, 3, 1),
            expires_on=date(2027, 3, 1),
            document=b"%PDF-1.4 made up",
        )
    )
    db.flush()
    return customer


@pytest.fixture
def phone(db: Session, customer: Customer) -> DeviceSession:
    device = DeviceSession(
        customer_id=customer.id,
        token_hash="a" * 64,
        created_at=START - timedelta(days=30),
        last_seen_at=START - timedelta(days=30),
    )
    db.add(device)
    db.flush()
    return device


@pytest.fixture
def group(db: Session, manager: StaffUser) -> CustomerGroup:
    return add_group(db, "Made-up group", by=manager)


@pytest.fixture
def member(
    db: Session, customer: Customer, group: CustomerGroup, manager: StaffUser
) -> Customer:
    """The customer, in the group."""
    set_group(db, customer, group, by=manager)
    return customer


@pytest.fixture
def prices(db: Session) -> None:
    add_prices(db, REGULAR, for_groups=False)
    add_prices(db, GROUPS, for_groups=True)


def add_prices(db: Session, amounts: dict[Plan, int], *, for_groups: bool) -> None:
    for plan, amount in amounts.items():
        db.add(
            Price(
                plan=plan,
                for_groups=for_groups,
                amount_agorot=amount,
                valid_from_month=Month(2026, 1),
            )
        )
    db.flush()


def amounts(options: list[PlanOption]) -> dict[Plan, int | None]:
    return {
        option.plan: None if option.price is None else option.price.amount_agorot
        for option in options
    }


def rows(db: Session, model: type) -> list:
    return list(db.scalars(select(model).order_by(model.id)))


def nothing_recorded(db: Session) -> bool:
    return not (rows(db, CheckIn) or rows(db, PlanChoice) or rows(db, PunchCard))


# What's offered


def test_a_member_is_offered_the_groups_prices_and_no_single_entry(
    db: Session, member: Customer, prices: None
) -> None:
    assert amounts(plan_options(db, member, THIS_MONTH)) == {Plan.MONTHLY: 15000}
    assert amounts(check_in_options(db, member, THIS_MONTH)) == GROUPS
    assert amounts(plan_overview(db, member).options) == {Plan.MONTHLY: 15000}


def test_everyone_else_is_offered_the_regular_prices(
    db: Session, customer: Customer, group: CustomerGroup, prices: None
) -> None:
    assert amounts(check_in_options(db, customer, THIS_MONTH)) == REGULAR


def test_leaving_the_group_brings_the_regular_offer_back(
    db: Session, member: Customer, manager: StaffUser, prices: None
) -> None:
    set_group(db, member, None, by=manager)

    assert amounts(check_in_options(db, member, THIS_MONTH)) == REGULAR


def test_an_unset_group_price_never_falls_back_to_the_regular_one(
    db: Session, member: Customer, phone: DeviceSession, manager: StaffUser
) -> None:
    add_prices(db, REGULAR, for_groups=False)

    assert amounts(check_in_options(db, member, THIS_MONTH)) == {
        Plan.MONTHLY: None,
        Plan.PUNCH_CARD: None,
    }
    for plan in GROUPS:
        with pytest.raises(PriceNotSetError):
            check_in_by_phone(db, phone, plan)
    with pytest.raises(PriceNotSetError):
        choose_plan(db, member, Plan.MONTHLY, THIS_MONTH, by=manager)
    assert nothing_recorded(db)


# On the phone


def test_a_member_chooses_monthly_at_the_groups_price(
    db: Session, member: Customer, phone: DeviceSession, prices: None
) -> None:
    result = check_in_by_phone(db, phone, Plan.MONTHLY)

    assert result.plan is not None
    assert result.plan.unit_price_agorot == 15000


def test_a_member_buys_a_card_at_the_groups_price(
    db: Session, member: Customer, phone: DeviceSession, prices: None
) -> None:
    check_in_by_phone(db, phone, Plan.PUNCH_CARD)

    assert [card.price_agorot for card in rows(db, PunchCard)] == [30000]


def test_single_entry_from_an_old_page_is_answered_with_the_members_options(
    db: Session, member: Customer, phone: DeviceSession, prices: None
) -> None:
    with pytest.raises(PlanRequiredError) as refused:
        check_in_by_phone(db, phone, Plan.SINGLE_ENTRY)

    assert amounts(refused.value.options) == GROUPS
    assert nothing_recorded(db)


# On the customer page


def test_the_manager_cannot_choose_or_correct_to_single_entry(
    db: Session, member: Customer, manager: StaffUser, prices: None
) -> None:
    with pytest.raises(NotAChoiceError):
        choose_plan(db, member, Plan.SINGLE_ENTRY, THIS_MONTH, by=manager)
    monthly = choose_plan(db, member, Plan.MONTHLY, THIS_MONTH, by=manager)
    with pytest.raises(NotAChoiceError):
        correct_plan(db, member, monthly, Plan.SINGLE_ENTRY, by=manager)

    assert rows(db, PlanChoice) == [monthly]
    assert monthly.unit_price_agorot == 15000


def test_a_plan_keeps_its_price_until_the_manager_corrects_it(
    db: Session,
    customer: Customer,
    group: CustomerGroup,
    manager: StaffUser,
    prices: None,
) -> None:
    before = choose_plan(db, customer, Plan.MONTHLY, THIS_MONTH, by=manager)
    set_group(db, customer, group, by=manager)
    assert plan_overview(db, customer).covering == before
    assert before.unit_price_agorot == 25000

    after = correct_plan(db, customer, before, Plan.MONTHLY, by=manager)

    assert after.unit_price_agorot == 15000
    with pytest.raises(NoChangeError):
        correct_plan(db, customer, after, Plan.MONTHLY, by=manager)


def test_single_entry_chosen_before_joining_still_covers_the_month(
    db: Session,
    customer: Customer,
    group: CustomerGroup,
    manager: StaffUser,
    instructor: StaffUser,
    prices: None,
) -> None:
    single = choose_plan(db, customer, Plan.SINGLE_ENTRY, THIS_MONTH, by=manager)
    set_group(db, customer, group, by=manager)

    assert check_in_manually(db, customer, by=instructor).plan == single


# At the desk


def test_an_instructor_is_asked_to_pick_for_a_member(
    db: Session, member: Customer, instructor: StaffUser, prices: None
) -> None:
    with pytest.raises(PlanRequiredError) as refused:
        check_in_manually(db, member, by=instructor)

    assert amounts(refused.value.options) == GROUPS
    assert nothing_recorded(db)


@pytest.mark.parametrize(
    ("plan", "action"),
    [
        (Plan.MONTHLY, Action.PLAN_CHOOSE),
        (Plan.PUNCH_CARD, Action.PUNCH_CARD_BUY),
    ],
)
def test_an_instructors_pick_for_a_member_is_logged_as_theirs(
    db: Session,
    member: Customer,
    instructor: StaffUser,
    prices: None,
    plan: Plan,
    action: Action,
) -> None:
    result = check_in_manually(db, member, by=instructor, plan=plan)

    assert result.outcome is Outcome.CHECKED_IN
    bought = rows(db, PlanChoice) + rows(db, PunchCard)
    assert [row.staff_user_id for row in bought] == [instructor.id]
    log = [(e.action, e.staff_user_id) for e in rows(db, ActivityLogEntry)]
    assert log[-2:] == [
        (action, instructor.id),
        (Action.CHECKIN_MANUAL, instructor.id),
    ]


def test_an_instructor_picking_single_entry_for_a_member_is_asked_again(
    db: Session, member: Customer, instructor: StaffUser, prices: None
) -> None:
    with pytest.raises(PlanRequiredError):
        check_in_manually(db, member, by=instructor, plan=Plan.SINGLE_ENTRY)

    assert nothing_recorded(db)


def test_an_instructor_still_never_picks_for_anyone_else(
    db: Session,
    member: Customer,
    manager: StaffUser,
    instructor: StaffUser,
    prices: None,
) -> None:
    # The dialog was open while the customer left the group.
    set_group(db, member, None, by=manager)

    with pytest.raises(PlanNotAllowedError):
        check_in_manually(db, member, by=instructor, plan=Plan.MONTHLY)
    assert nothing_recorded(db)

    result = check_in_manually(db, member, by=instructor)
    assert result.plan is not None
    assert result.plan.plan is Plan.SINGLE_ENTRY
    assert result.plan.unit_price_agorot == 4000
