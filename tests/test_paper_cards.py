"""Existing paper punch cards (requested change 8): entering one, when it's
refused, using it, cancelling one entered by mistake, and what is logged.
Names and amounts are made up."""

import json
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import card_partners, checkins, months, paper_cards, punch_cards
from app.core.activity_log import Action, Target
from app.core.card_partners import link_partner
from app.core.checkins import REPEAT_WINDOW, PlanRequiredError, check_in_manually
from app.core.db import get_engine
from app.core.gym_settings import update_gym_settings
from app.core.models import (
    ActivityLogEntry,
    CheckIn,
    ChosenBy,
    Customer,
    HealthForm,
    Plan,
    Price,
    PunchCard,
    StaffUser,
)
from app.core.months import Month
from app.core.paper_cards import (
    PaperCardRefusedError,
    Refusal,
    add_paper_card,
    cancel_paper_card,
)
from app.core.permissions import Role
from app.core.plans import choose_plan, correct_plan
from app.core.punch_cards import active_card, buy_card, card_balance, card_history
from tests.conftest import use_launch_month

# Midday on 5 January 2027, UTC (14:00 in Israel).
START = datetime(2027, 1, 5, 12, 0, tzinfo=UTC)
JANUARY = Month(2027, 1)
FAKE_PIN_HASH = "$argon2id$v=19$m=65536,t=3,p=4$fake"


class Clock:
    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture(autouse=True)
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    clock = Clock()
    for module in (card_partners, checkins, months, paper_cards, punch_cards):
        monkeypatch.setattr(module, "utc_now", clock)
    return clock


@pytest.fixture
def db(migrated_db: Path) -> Iterator[Session]:
    with Session(get_engine()) as session:
        for plan, amount in (
            (Plan.MONTHLY, 25000),
            (Plan.SINGLE_ENTRY, 4000),
            (Plan.PUNCH_CARD, 50000),
        ):
            session.add(
                Price(plan=plan, amount_agorot=amount, valid_from_month=JANUARY)
            )
        session.flush()
        yield session


def add_staff(db: Session, name: str, role: Role) -> StaffUser:
    member = StaffUser(display_name=name, role=role, pin_hash=FAKE_PIN_HASH)
    db.add(member)
    db.flush()
    return member


@pytest.fixture
def manager(db: Session) -> StaffUser:
    """A manager who has turned the paper cards on."""
    member = add_staff(db, "Dana", Role.MANAGER)
    update_gym_settings(db, {"paper_cards": True}, by=member)
    return member


@pytest.fixture
def instructor(db: Session, manager: StaffUser) -> StaffUser:
    return add_staff(db, "Yoni", Role.INSTRUCTOR)


def add_customer(db: Session, first_name: str, phone: str) -> Customer:
    """An active customer with a valid health form."""
    customer = Customer(
        first_name=first_name,
        last_name="Levi",
        phone=phone,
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
            signer_name=f"{first_name} Levi",
            signed_by_guardian=False,
            signed_on=date(2027, 1, 1),
            expires_on=date(2027, 12, 31),
            document=b"%PDF-1.4 made up",
        )
    )
    db.flush()
    return customer


@pytest.fixture
def customer(db: Session) -> Customer:
    return add_customer(db, "Noa", "+972501234567")


@pytest.fixture
def partner(db: Session) -> Customer:
    return add_customer(db, "Maya", "+972507654321")


def last_logged(db: Session) -> ActivityLogEntry:
    return db.scalars(
        select(ActivityLogEntry).order_by(ActivityLogEntry.id.desc()).limit(1)
    ).one()


def refusal_to_add(db: Session, customer: Customer, by: StaffUser) -> Refusal:
    """Why entering a card is refused; nothing is written."""
    before = (
        len(db.scalars(select(PunchCard)).all()),
        len(db.scalars(select(ActivityLogEntry)).all()),
    )
    with pytest.raises(PaperCardRefusedError) as refused:
        add_paper_card(db, customer, 6, by=by)
    assert before == (
        len(db.scalars(select(PunchCard)).all()),
        len(db.scalars(select(ActivityLogEntry)).all()),
    )
    return refused.value.refusal


# Entering a card


def test_an_instructor_enters_a_free_card_and_it_is_logged(
    db: Session, customer: Customer, instructor: StaffUser
) -> None:
    card = add_paper_card(db, customer, 6, by=instructor)

    assert (card.entries, card.from_paper, card.price_agorot) == (6, True, 0)
    # Like a card bought in January: through 31 March.
    assert (card.bought_month, card.expires_on) == (JANUARY, date(2027, 4, 1))
    assert (card.bought_by, card.staff_user_id) == (ChosenBy.STAFF, instructor.id)
    active = active_card(db, customer)
    assert active is not None
    assert (active.card, active.entries_left) == (card, 6)
    entry = last_logged(db)
    assert (entry.action, entry.target_type, entry.target_id, entry.staff_user_id) == (
        Action.PUNCH_CARD_ADD_PAPER,
        Target.PUNCH_CARD,
        card.id,
        instructor.id,
    )
    assert entry.after_json is not None
    assert json.loads(entry.after_json) == {
        "customer_id": customer.id,
        "entries": 6,
        "expires_on": "2027-04-01",
    }


def test_the_month_is_israels(
    db: Session, customer: Customer, manager: StaffUser, clock: Clock
) -> None:
    # 31 January 22:30 UTC is already 1 February in Israel.
    clock.now = datetime(2027, 1, 31, 22, 30, tzinfo=UTC)
    card = add_paper_card(db, customer, 6, by=manager)
    assert (card.bought_month, card.expires_on) == (Month(2027, 2), date(2027, 5, 1))


def test_a_card_entered_before_the_launch_ends_with_the_pilot(
    db: Session,
    customer: Customer,
    manager: StaffUser,
    clock: Clock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    use_launch_month(monkeypatch, "2027-01")
    clock.now = datetime(2026, 12, 28, 12, 0, tzinfo=UTC)
    assert add_paper_card(db, customer, 6, by=manager).expires_on == date(2027, 1, 1)


@pytest.mark.parametrize("entries", [-1, 0, 16])
def test_the_entries_left_are_1_to_15(
    db: Session, customer: Customer, manager: StaffUser, entries: int
) -> None:
    with pytest.raises(ValueError, match="1 to 15"):
        add_paper_card(db, customer, entries, by=manager)


def test_the_card_pays_until_its_entries_run_out(
    db: Session, customer: Customer, manager: StaffUser, clock: Clock
) -> None:
    card = add_paper_card(db, customer, 2, by=manager)
    for left in (1, 0):
        result = check_in_manually(db, customer, by=manager)
        assert result.card is not None
        assert (result.card.card, result.card.entries_left) == (card, left)
        clock.now += REPEAT_WINDOW + timedelta(minutes=1)

    with pytest.raises(PlanRequiredError):
        check_in_manually(db, customer, by=manager)
    # A second paper card can follow the first.
    add_paper_card(db, customer, 15, by=manager)


# When it's refused


def test_it_is_off_by_default(db: Session, customer: Customer) -> None:
    member = add_staff(db, "Dana", Role.MANAGER)
    assert refusal_to_add(db, customer, member) is Refusal.TURNED_OFF


def test_turning_it_off_keeps_the_cards_entered(
    db: Session, customer: Customer, partner: Customer, manager: StaffUser
) -> None:
    card = add_paper_card(db, customer, 6, by=manager)
    update_gym_settings(db, {"paper_cards": False}, by=manager)

    assert refusal_to_add(db, partner, manager) is Refusal.TURNED_OFF
    result = check_in_manually(db, customer, by=manager)
    assert result.card is not None and result.card.entries_left == 5
    # A mistake can still be cancelled.
    cancel_paper_card(db, card, by=manager)


def test_an_inactive_customer_is_refused(
    db: Session, customer: Customer, manager: StaffUser
) -> None:
    customer.active = False
    assert refusal_to_add(db, customer, manager) is Refusal.CUSTOMER_INACTIVE


def test_an_active_card_refuses_another(
    db: Session, customer: Customer, partner: Customer, manager: StaffUser
) -> None:
    card = buy_card(db, customer, JANUARY, date(2027, 1, 5), by=None)
    assert refusal_to_add(db, customer, manager) is Refusal.PUNCH_CARD_ACTIVE
    # One shared with them counts as theirs.
    link_partner(db, card, partner, by=manager)
    assert refusal_to_add(db, partner, manager) is Refusal.PUNCH_CARD_ACTIVE


def test_a_monthly_plan_refuses_it_until_cleared(
    db: Session, customer: Customer, manager: StaffUser
) -> None:
    choice = choose_plan(db, customer, Plan.MONTHLY, JANUARY, by=manager)
    assert refusal_to_add(db, customer, manager) is Refusal.HAS_MONTHLY

    correct_plan(db, customer, choice, None, by=manager)
    add_paper_card(db, customer, 6, by=manager)


def test_with_single_entry_the_card_pays_from_then_on(
    db: Session, customer: Customer, instructor: StaffUser, clock: Clock
) -> None:
    before = check_in_manually(db, customer, by=instructor)
    assert before.plan is not None and before.plan.plan is Plan.SINGLE_ENTRY
    clock.now += REPEAT_WINDOW + timedelta(minutes=1)

    card = add_paper_card(db, customer, 6, by=instructor)
    after = check_in_manually(db, customer, by=instructor)

    assert after.card is not None and after.card.entries_left == 5
    charged = db.scalars(select(CheckIn.punch_card_id).order_by(CheckIn.id)).all()
    assert charged == [None, card.id]


# Cancelling a card


def test_a_mistyped_card_is_cancelled_and_entered_again(
    db: Session, customer: Customer, manager: StaffUser
) -> None:
    wrong = add_paper_card(db, customer, 9, by=manager)
    check_in_manually(db, customer, by=manager)

    cancel_paper_card(db, wrong, by=manager)

    assert active_card(db, customer) is None
    entry = last_logged(db)
    assert (entry.action, entry.target_id) == (
        Action.PUNCH_CARD_CANCEL_PAPER,
        wrong.id,
    )
    assert entry.before_json is not None
    assert json.loads(entry.before_json) == {"customer_id": customer.id, "entries": 9}
    # Its check-in stays charged to it.
    assert card_balance(db, wrong).entries_used == 1

    right = add_paper_card(db, customer, 5, by=manager)
    active = active_card(db, customer)
    assert active is not None and active.card == right
    assert [balance.card for balance in card_history(db, customer)] == [right, wrong]


def test_a_cancelled_card_stops_counting_for_the_partner_too(
    db: Session, customer: Customer, partner: Customer, manager: StaffUser
) -> None:
    card = add_paper_card(db, customer, 9, by=manager)
    link_partner(db, card, partner, by=manager)
    assert active_card(db, partner) is not None

    cancel_paper_card(db, card, by=manager)

    assert active_card(db, partner) is None
    choose_plan(db, partner, Plan.MONTHLY, JANUARY, by=manager)


def test_only_a_paper_card_is_cancelled_and_only_once(
    db: Session, customer: Customer, partner: Customer, manager: StaffUser
) -> None:
    bought = buy_card(db, customer, JANUARY, date(2027, 1, 5), by=None)
    with pytest.raises(PaperCardRefusedError) as refused:
        cancel_paper_card(db, bought, by=manager)
    assert refused.value.refusal is Refusal.NOT_FROM_PAPER

    paper = add_paper_card(db, partner, 6, by=manager)
    cancel_paper_card(db, paper, by=manager)
    with pytest.raises(PaperCardRefusedError) as refused:
        cancel_paper_card(db, paper, by=manager)
    assert refused.value.refusal is Refusal.ALREADY_CANCELLED
