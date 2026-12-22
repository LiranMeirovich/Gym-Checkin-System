"""The monthly report's calculation (design doc: "Monthly report"; decisions
0042, 0043, 0057): each plan, punch cards in the month bought and the next,
a shared card's partner, a card running out mid-month, corrections, the
Israel-local month boundary, and the same answer every time. The history
is written straight into the tables. Names and amounts are made up."""

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from itertools import count
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from app.core.db import get_engine
from app.core.models import (
    CARD_ENTRIES,
    CheckIn,
    CheckInCancellation,
    CheckInMethod,
    ChosenBy,
    Customer,
    CustomerGroup,
    CustomerGroupChange,
    Plan,
    PlanChoice,
    Price,
    PunchCard,
    PunchCardCancellation,
    PunchCardPartner,
    StaffUser,
)
from app.core.months import Month
from app.core.permissions import Role
from app.core.punch_cards import buy_card, expiry_for
from app.core.reports import MonthReport, ReportRow, calculate
from tests.conftest import use_launch_month

OCT = Month(2026, 10)
NOV = Month(2026, 11)
DEC = Month(2026, 12)
JAN = Month(2027, 1)
MONTHLY = 25000
SINGLE = 4000
CARD = 50000
FAKE_PIN_HASH = "$argon2id$v=19$m=65536,t=3,p=4$fake"

_phones = count(1234567)


def at(month: Month, day: int, hour: int = 12) -> datetime:
    """Midday UTC (14:00 in Israel in winter) on ``day`` of ``month``."""
    return datetime(month.year, month.month, day, hour, tzinfo=UTC)


@pytest.fixture
def db(migrated_db: Path) -> Iterator[Session]:
    with Session(get_engine()) as session:
        yield session


@pytest.fixture
def staff(db: Session) -> StaffUser:
    member = StaffUser(display_name="Dana", role=Role.MANAGER, pin_hash=FAKE_PIN_HASH)
    db.add(member)
    db.flush()
    return member


def add_customer(db: Session, first: str = "Noa", last: str = "Levi") -> Customer:
    customer = Customer(
        first_name=first,
        last_name=last,
        phone=f"+97250{next(_phones)}",
        date_of_birth=date(1990, 5, 1),
    )
    db.add(customer)
    db.flush()
    return customer


def choose(
    db: Session,
    customer: Customer,
    plan: Plan | None,
    start: Month,
    price: int | None,
    *,
    when: datetime | None = None,
    replaces: PlanChoice | None = None,
) -> PlanChoice:
    choice = PlanChoice(
        customer_id=customer.id,
        plan=plan,
        start_month=start,
        end_month=start,
        unit_price_agorot=price,
        chosen_at=when or at(start, 1),
        chosen_by=ChosenBy.CUSTOMER,
        replaces_id=None if replaces is None else replaces.id,
    )
    db.add(choice)
    db.flush()
    return choice


def buy(
    db: Session, customer: Customer, month: Month, *, day: int = 1, price: int = CARD
) -> PunchCard:
    card = PunchCard(
        customer_id=customer.id,
        price_agorot=price,
        bought_month=month,
        expires_on=expiry_for(month),
        bought_at=at(month, day),
        bought_by=ChosenBy.CUSTOMER,
    )
    db.add(card)
    db.flush()
    return card


def visit(
    db: Session,
    customer: Customer,
    staff: StaffUser,
    when: datetime,
    card: PunchCard | None = None,
) -> CheckIn:
    checkin = CheckIn(
        customer_id=customer.id,
        checked_in_at=when,
        method=CheckInMethod.MANUAL,
        staff_user_id=staff.id,
        punch_card_id=None if card is None else card.id,
    )
    db.add(checkin)
    db.flush()
    return checkin


def cancel(db: Session, checkin: CheckIn, staff: StaffUser) -> None:
    """``staff`` cancels ``checkin`` (requested change 7)."""
    db.add(CheckInCancellation(checkin_id=checkin.id, staff_user_id=staff.id))
    db.flush()


def use_up(
    db: Session, customer: Customer, staff: StaffUser, card: PunchCard, month: Month
) -> None:
    """All of ``card``'s entries, one a minute from midday on ``month``'s
    2nd."""
    for minute in range(CARD_ENTRIES):
        visit(db, customer, staff, at(month, 2) + timedelta(minutes=minute), card)


def only_row(report: MonthReport) -> ReportRow:
    assert len(report.rows) == 1
    return report.rows[0]


# --- Each plan -----------------------------------------------------------


def test_monthly_pays_its_price_and_ends_on_the_months_last_day(db: Session) -> None:
    noa = add_customer(db)
    choose(db, noa, Plan.MONTHLY, NOV, MONTHLY)

    row = only_row(calculate(db, NOV))

    assert row == ReportRow(
        customer_id=noa.id,
        first_name="Noa",
        last_name="Levi",
        plans=(Plan.MONTHLY,),
        payment_agorot=MONTHLY,
        ends_on=date(2026, 11, 30),
    )


def test_monthly_is_charged_without_any_visit(db: Session) -> None:
    choose(db, add_customer(db), Plan.MONTHLY, NOV, MONTHLY)

    assert only_row(calculate(db, NOV)).payment_agorot == MONTHLY


def test_monthly_covers_its_own_month_only(db: Session) -> None:
    choose(db, add_customer(db), Plan.MONTHLY, NOV, MONTHLY)

    assert only_row(calculate(db, NOV)).ends_on == date(2026, 11, 30)
    assert calculate(db, OCT).rows == ()
    assert calculate(db, DEC).rows == ()


def test_single_entry_charges_each_visit_in_the_month(
    db: Session, staff: StaffUser
) -> None:
    noa = add_customer(db)
    choose(db, noa, Plan.SINGLE_ENTRY, NOV, SINGLE)
    for day in (3, 10, 24):
        visit(db, noa, staff, at(NOV, day))
    visit(db, noa, staff, at(OCT, 20))
    visit(db, noa, staff, at(DEC, 2))

    row = only_row(calculate(db, NOV))

    assert row.payment_agorot == 3 * SINGLE
    assert row.ends_on is None
    assert row.plans == (Plan.SINGLE_ENTRY,)


def test_single_entry_without_visits_shows_zero(db: Session) -> None:
    choose(db, add_customer(db), Plan.SINGLE_ENTRY, NOV, SINGLE)

    assert only_row(calculate(db, NOV)).payment_agorot == 0


def test_the_month_starts_at_israel_midnight_not_utc(
    db: Session, staff: StaffUser
) -> None:
    noa = add_customer(db)
    choose(db, noa, Plan.SINGLE_ENTRY, OCT, SINGLE)
    choose(db, noa, Plan.SINGLE_ENTRY, NOV, SINGLE)
    # 22:30 UTC on 31 October is 00:30 on 1 November in Israel (UTC+2).
    visit(db, noa, staff, datetime(2026, 10, 31, 22, 30, tzinfo=UTC))
    # 21:30 UTC on 31 October is 23:30 the same day in Israel.
    visit(db, noa, staff, datetime(2026, 10, 31, 21, 30, tzinfo=UTC))

    assert only_row(calculate(db, OCT)).payment_agorot == SINGLE
    assert only_row(calculate(db, NOV)).payment_agorot == SINGLE


def test_the_price_on_the_choice_is_charged_not_the_price_table(db: Session) -> None:
    choose(db, add_customer(db), Plan.MONTHLY, NOV, MONTHLY)
    db.add(Price(plan=Plan.MONTHLY, amount_agorot=99900, valid_from_month=NOV))
    db.flush()

    assert only_row(calculate(db, NOV)).payment_agorot == MONTHLY


# --- Punch cards ---------------------------------------------------------


def test_a_card_is_paid_in_the_month_it_was_bought_ending_on_its_last_valid_day(
    db: Session,
) -> None:
    noa = add_customer(db)
    buy(db, noa, NOV, day=28)

    row = only_row(calculate(db, NOV))

    assert row.plans == (Plan.PUNCH_CARD,)
    assert row.payment_agorot == CARD
    # Valid through the end of the second month after (decision 0059).
    assert row.ends_on == date(2027, 1, 31)


def test_a_card_with_entries_left_shows_zero_in_each_of_the_next_two_months(
    db: Session, staff: StaffUser
) -> None:
    noa = add_customer(db)
    card = buy(db, noa, NOV)
    visit(db, noa, staff, at(NOV, 5), card)

    for month in (DEC, JAN):
        row = only_row(calculate(db, month))
        assert (row.plans, row.payment_agorot, row.ends_on) == (
            (Plan.PUNCH_CARD,),
            0,
            date(2027, 1, 31),
        )
    # Expired on 1 February.
    assert calculate(db, Month(2027, 2)).rows == ()


def test_a_pilot_card_has_no_row_in_the_launch_month(
    db: Session, staff: StaffUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Bought in December 2026 before a January 2027 launch (decision 0060),
    # with entries left at the year's end.
    use_launch_month(monkeypatch, "2027-01")
    db.add(Price(plan=Plan.PUNCH_CARD, amount_agorot=CARD, valid_from_month=OCT))
    noa = add_customer(db)
    card = buy_card(db, noa, DEC, date(2026, 12, 9), by=None)
    visit(db, noa, staff, at(DEC, 10), card)

    assert card.bought_month == OCT
    assert calculate(db, JAN).rows == ()


def test_a_card_used_up_in_the_next_month_has_no_row_after_it(
    db: Session, staff: StaffUser
) -> None:
    noa = add_customer(db)
    card = buy(db, noa, NOV)
    visit(db, noa, staff, at(NOV, 5), card)
    for minute in range(CARD_ENTRIES - 1):
        visit(db, noa, staff, at(DEC, 10) + timedelta(minutes=minute), card)

    assert only_row(calculate(db, DEC)).payment_agorot == 0
    assert calculate(db, JAN).rows == ()


def test_a_card_used_up_last_month_has_no_row_this_month(
    db: Session, staff: StaffUser
) -> None:
    noa = add_customer(db)
    use_up(db, noa, staff, buy(db, noa, NOV), NOV)

    assert calculate(db, DEC).rows == ()


def test_a_card_used_up_on_this_months_first_still_counts_as_covering_it(
    db: Session, staff: StaffUser
) -> None:
    noa = add_customer(db)
    card = buy(db, noa, NOV)
    for minute in range(CARD_ENTRIES - 1):
        visit(db, noa, staff, at(NOV, 2) + timedelta(minutes=minute), card)
    visit(db, noa, staff, at(DEC, 1), card)

    assert only_row(calculate(db, DEC)).payment_agorot == 0


# --- Cards entered from paper (requested change 8) ------------------------


def enter_paper_card(
    db: Session, customer: Customer, staff: StaffUser, month: Month, entries: int
) -> PunchCard:
    card = PunchCard(
        customer_id=customer.id,
        price_agorot=0,
        bought_month=month,
        expires_on=expiry_for(month),
        bought_at=at(month, 1),
        bought_by=ChosenBy.STAFF,
        staff_user_id=staff.id,
        entries=entries,
        from_paper=True,
    )
    db.add(card)
    db.flush()
    return card


def cancel_card(db: Session, card: PunchCard, staff: StaffUser, when: datetime) -> None:
    db.add(PunchCardCancellation(card=card, staff_user_id=staff.id, created_at=when))
    db.flush()


def test_a_paper_card_is_free_while_it_has_entries(
    db: Session, staff: StaffUser
) -> None:
    noa = add_customer(db)
    card = enter_paper_card(db, noa, staff, NOV, entries=2)
    visit(db, noa, staff, at(NOV, 5), card)

    november = only_row(calculate(db, NOV))
    assert (november.plans, november.payment_agorot) == ((Plan.PUNCH_CARD,), 0)
    assert november.ends_on == date(2027, 1, 31)

    # One entry left on 1 December: a row. None left on 1 January: no row.
    visit(db, noa, staff, at(DEC, 5), card)
    assert only_row(calculate(db, DEC)).payment_agorot == 0
    assert calculate(db, JAN).rows == ()


def test_a_paper_card_cancelled_in_the_month_leaves_only_its_replacement(
    db: Session, staff: StaffUser
) -> None:
    noa = add_customer(db)
    wrong = enter_paper_card(db, noa, staff, NOV, entries=9)
    visit(db, noa, staff, at(NOV, 5), wrong)
    cancel_card(db, wrong, staff, at(NOV, 6))
    enter_paper_card(db, noa, staff, NOV, entries=5)

    assert only_row(calculate(db, NOV)).plans == (Plan.PUNCH_CARD,)


def test_a_later_cancellation_leaves_the_past_month_as_it_was(
    db: Session, staff: StaffUser
) -> None:
    noa, partner = add_customer(db), add_customer(db, "Dan", "Cohen")
    card = enter_paper_card(db, noa, staff, NOV, entries=9)
    db.add(
        PunchCardPartner(
            punch_card_id=card.id, customer_id=partner.id, staff_user_id=staff.id
        )
    )
    db.flush()
    visit(db, partner, staff, at(NOV, 5), card)
    visit(db, partner, staff, at(DEC, 2), card)
    before = calculate(db, NOV)
    assert len(before.rows) == 2

    cancel_card(db, card, staff, at(DEC, 3))

    assert calculate(db, NOV) == before
    # From the month it was cancelled in, neither of them has a row.
    assert calculate(db, DEC).rows == ()


def test_card_check_ins_are_never_single_entries(db: Session, staff: StaffUser) -> None:
    noa = add_customer(db)
    card = buy(db, noa, NOV, day=1)
    use_up(db, noa, staff, card, NOV)
    choose(db, noa, Plan.SINGLE_ENTRY, NOV, SINGLE, when=at(NOV, 20))
    visit(db, noa, staff, at(NOV, 20))
    visit(db, noa, staff, at(NOV, 25))

    row = only_row(calculate(db, NOV))

    assert row.plans == (Plan.PUNCH_CARD, Plan.SINGLE_ENTRY)
    assert row.payment_agorot == CARD + 2 * SINGLE
    assert row.ends_on is None


def test_a_card_then_monthly_in_one_month_charges_both_and_ends_with_the_month(
    db: Session, staff: StaffUser
) -> None:
    noa = add_customer(db)
    use_up(db, noa, staff, buy(db, noa, NOV), NOV)
    choose(db, noa, Plan.MONTHLY, NOV, MONTHLY, when=at(NOV, 20))

    row = only_row(calculate(db, NOV))

    assert row.plans == (Plan.PUNCH_CARD, Plan.MONTHLY)
    assert row.payment_agorot == CARD + MONTHLY
    assert row.ends_on == date(2026, 11, 30)


def test_last_months_card_running_out_then_a_new_card(
    db: Session, staff: StaffUser
) -> None:
    noa = add_customer(db)
    old = buy(db, noa, NOV, day=20)
    for minute in range(CARD_ENTRIES):
        when = at(NOV, 25) if minute < 10 else at(DEC, 3)
        visit(db, noa, staff, when + timedelta(minutes=minute), old)
    buy(db, noa, DEC, day=10)

    row = only_row(calculate(db, DEC))

    assert row.plans == (Plan.PUNCH_CARD, Plan.PUNCH_CARD)
    assert row.payment_agorot == CARD
    assert row.ends_on == date(2027, 2, 28)


def test_the_cards_own_price_is_charged(db: Session) -> None:
    buy(db, add_customer(db), NOV, price=42000)

    assert only_row(calculate(db, NOV)).payment_agorot == 42000


# --- Corrections and who appears -----------------------------------------


def test_a_corrected_choice_charges_only_the_replacement(
    db: Session, staff: StaffUser
) -> None:
    noa = add_customer(db)
    single = choose(db, noa, Plan.SINGLE_ENTRY, NOV, SINGLE)
    visit(db, noa, staff, at(NOV, 3))
    choose(db, noa, Plan.MONTHLY, NOV, MONTHLY, when=at(NOV, 4), replaces=single)

    row = only_row(calculate(db, NOV))

    assert row.plans == (Plan.MONTHLY,)
    assert row.payment_agorot == MONTHLY


def test_a_cleared_choice_has_no_row(db: Session) -> None:
    noa = add_customer(db)
    monthly = choose(db, noa, Plan.MONTHLY, NOV, MONTHLY)
    choose(db, noa, None, NOV, None, when=at(NOV, 2), replaces=monthly)

    assert calculate(db, NOV).rows == ()


def test_customers_without_a_plan_or_card_dont_appear(
    db: Session, staff: StaffUser
) -> None:
    visit(db, add_customer(db), staff, at(NOV, 3))

    assert calculate(db, NOV).rows == ()


def test_a_deactivated_customer_still_appears_for_their_month(db: Session) -> None:
    noa = add_customer(db)
    choose(db, noa, Plan.MONTHLY, NOV, MONTHLY)
    noa.active = False
    db.flush()

    assert only_row(calculate(db, NOV)).customer_id == noa.id


# --- The whole report ----------------------------------------------------


def test_rows_are_sorted_by_last_then_first_name_and_totalled(db: Session) -> None:
    choose(db, add_customer(db, "Yossi", "Cohen"), Plan.MONTHLY, NOV, MONTHLY)
    choose(db, add_customer(db, "Avi", "Levi"), Plan.MONTHLY, NOV, MONTHLY)
    buy(db, add_customer(db, "Maya", "Katz"), NOV)
    choose(db, add_customer(db, "Dana", "Cohen"), Plan.MONTHLY, NOV, MONTHLY)

    report = calculate(db, NOV)

    names = [(row.last_name, row.first_name) for row in report.rows]
    assert names == [
        ("Cohen", "Dana"),
        ("Cohen", "Yossi"),
        ("Katz", "Maya"),
        ("Levi", "Avi"),
    ]
    assert report.total_agorot == 3 * MONTHLY + CARD


# --- Special groups ------------------------------------------------------


def add_group(db: Session, name: str) -> CustomerGroup:
    group = CustomerGroup(name=name)
    db.add(group)
    db.flush()
    return group


def move(
    db: Session,
    customer: Customer,
    group: CustomerGroup | None,
    staff: StaffUser,
    when: datetime,
) -> None:
    """Put ``customer`` in ``group`` (or in none) at ``when``."""
    db.add(
        CustomerGroupChange(
            customer_id=customer.id,
            group_id=None if group is None else group.id,
            staff_user_id=staff.id,
            created_at=when,
        )
    )
    db.flush()


def groups_in(db: Session, month: Month) -> dict[str, str | None]:
    return {row.first_name: row.group for row in calculate(db, month).rows}


def test_groups_come_after_everyone_else_each_in_its_own_section(
    db: Session, staff: StaffUser
) -> None:
    birch, aspen = add_group(db, "Birch"), add_group(db, "Aspen")
    add_group(db, "Cedar")  # nobody in it: no section
    for first, last, group in [
        ("Dana", "Adler", birch),
        ("Yossi", "Cohen", None),
        ("Maya", "Katz", aspen),
        ("Avi", "Amir", None),
        ("Tal", "Bar", aspen),
    ]:
        customer = add_customer(db, first, last)
        choose(db, customer, Plan.MONTHLY, NOV, MONTHLY)
        if group is not None:
            move(db, customer, group, staff, at(NOV, 1))

    report = calculate(db, NOV)

    assert [
        (name, [row.first_name for row in rows]) for name, rows in report.sections
    ] == [(None, ["Avi", "Yossi"]), ("Aspen", ["Tal", "Maya"]), ("Birch", ["Dana"])]
    assert report.total_agorot == 5 * MONTHLY


def test_the_group_is_the_one_at_the_months_end(db: Session, staff: StaffUser) -> None:
    aspen, birch = add_group(db, "Aspen"), add_group(db, "Birch")
    noa = add_customer(db)
    for month in (OCT, NOV, DEC, JAN):
        choose(db, noa, Plan.MONTHLY, month, MONTHLY)
    move(db, noa, aspen, staff, at(NOV, 3))
    move(db, noa, birch, staff, at(NOV, 20))
    move(db, noa, None, staff, at(JAN, 5))

    assert [groups_in(db, month)["Noa"] for month in (OCT, NOV, DEC, JAN)] == [
        None,
        "Birch",
        "Birch",
        None,
    ]


def test_the_months_end_is_midnight_in_israel(db: Session, staff: StaffUser) -> None:
    aspen = add_group(db, "Aspen")
    noa, maya = add_customer(db), add_customer(db, "Maya", "Katz")
    for customer in (noa, maya):
        choose(db, customer, Plan.MONTHLY, NOV, MONTHLY)
    # 1 December 00:00 in Israel is 22:00 UTC the day before.
    midnight = datetime(2026, 11, 30, 22, tzinfo=UTC)
    move(db, noa, aspen, staff, midnight - timedelta(seconds=1))
    move(db, maya, aspen, staff, midnight)

    assert groups_in(db, NOV) == {"Noa": "Aspen", "Maya": None}


def test_changing_a_group_later_leaves_a_past_month_the_same(
    db: Session, staff: StaffUser
) -> None:
    aspen, birch = add_group(db, "Aspen"), add_group(db, "Birch")
    noa, maya = add_customer(db), add_customer(db, "Maya", "Katz")
    for customer in (noa, maya):
        choose(db, customer, Plan.MONTHLY, NOV, MONTHLY)
    move(db, noa, aspen, staff, at(NOV, 2))
    before = calculate(db, NOV)

    move(db, noa, birch, staff, at(DEC, 2))
    move(db, maya, aspen, staff, at(DEC, 2))

    assert calculate(db, NOV) == before


def test_a_shared_cards_two_customers_each_stay_in_their_own_section(
    db: Session, staff: StaffUser
) -> None:
    maya, noa = add_customer(db, "Maya", "Katz"), add_customer(db)
    move(db, maya, add_group(db, "Aspen"), staff, at(NOV, 1))
    card = buy(db, maya, NOV)
    share(db, card, noa, staff)
    visit(db, noa, staff, at(NOV, 5), card=card)

    assert groups_in(db, NOV) == {"Noa": None, "Maya": "Aspen"}


def test_an_empty_month_totals_zero(db: Session) -> None:
    report = calculate(db, NOV)

    assert report == MonthReport(NOV, ())
    assert report.total_agorot == 0


def test_a_past_month_comes_out_the_same_after_later_activity(
    db: Session, staff: StaffUser
) -> None:
    noa = add_customer(db)
    choose(db, noa, Plan.SINGLE_ENTRY, NOV, SINGLE)
    visit(db, noa, staff, at(NOV, 3))
    buy(db, add_customer(db, "Maya", "Katz"), NOV)
    before = calculate(db, NOV)

    choose(db, noa, Plan.MONTHLY, DEC, MONTHLY)
    visit(db, noa, staff, at(DEC, 2))
    db.add(Price(plan=Plan.SINGLE_ENTRY, amount_agorot=1, valid_from_month=NOV))
    db.flush()

    assert calculate(db, NOV) == before


# --- A shared card's partner (decision 0057) ----------------------------


def share(
    db: Session, card: PunchCard, partner: Customer, staff: StaffUser
) -> PunchCardPartner:
    link = PunchCardPartner(
        punch_card_id=card.id, customer_id=partner.id, staff_user_id=staff.id
    )
    db.add(link)
    db.flush()
    return link


def test_a_partner_who_used_the_card_gets_a_zero_row_naming_the_buyer(
    db: Session, staff: StaffUser
) -> None:
    maya = add_customer(db, "Maya", "Katz")
    noa = add_customer(db, "Noa", "Friedman")
    card = buy(db, maya, DEC, day=3)
    share(db, card, noa, staff)
    visit(db, noa, staff, at(DEC, 5), card)
    visit(db, noa, staff, at(DEC, 9), card)

    report = calculate(db, DEC)

    shared, bought = report.rows
    assert shared == ReportRow(
        customer_id=noa.id,
        first_name="Noa",
        last_name="Friedman",
        plans=(Plan.PUNCH_CARD,),
        payment_agorot=0,
        ends_on=date(2027, 2, 28),
        shared_card_of=("Maya Katz",),
    )
    assert bought.customer_id == maya.id
    assert bought.payment_agorot == CARD
    assert bought.shared_card_of == ()
    assert report.total_agorot == CARD


def test_a_partner_appears_only_in_months_they_used_the_card(
    db: Session, staff: StaffUser
) -> None:
    maya = add_customer(db, "Maya", "Katz")
    noa = add_customer(db, "Noa", "Friedman")
    card = buy(db, maya, NOV)
    share(db, card, noa, staff)
    visit(db, noa, staff, at(DEC, 5), card)

    assert [row.customer_id for row in calculate(db, NOV).rows] == [maya.id]
    assert {row.customer_id for row in calculate(db, DEC).rows} == {maya.id, noa.id}
    assert [row.customer_id for row in calculate(db, JAN).rows] == [maya.id]


def test_a_linked_partner_who_never_used_the_card_has_no_row(
    db: Session, staff: StaffUser
) -> None:
    maya = add_customer(db, "Maya", "Katz")
    share(db, buy(db, maya, DEC), add_customer(db, "Noa", "Friedman"), staff)

    assert [row.customer_id for row in calculate(db, DEC).rows] == [maya.id]


def test_single_entry_then_the_shared_card_in_one_month(
    db: Session, staff: StaffUser
) -> None:
    maya = add_customer(db, "Maya", "Katz")
    noa = add_customer(db, "Noa", "Friedman")
    choose(db, noa, Plan.SINGLE_ENTRY, DEC, SINGLE, when=at(DEC, 2))
    visit(db, noa, staff, at(DEC, 2), None)
    visit(db, noa, staff, at(DEC, 4), None)
    card = buy(db, maya, DEC, day=6)
    share(db, card, noa, staff)
    visit(db, noa, staff, at(DEC, 8), card)

    row = next(r for r in calculate(db, DEC).rows if r.customer_id == noa.id)

    assert row.plans == (Plan.SINGLE_ENTRY, Plan.PUNCH_CARD)
    assert row.shared_card_of == (None, "Maya Katz")
    # The two visits before the link, and 0 for the card.
    assert row.payment_agorot == 2 * SINGLE
    assert row.ends_on == date(2027, 2, 28)


def test_the_buyers_own_visits_never_make_a_partner_row(
    db: Session, staff: StaffUser
) -> None:
    maya = add_customer(db, "Maya", "Katz")
    card = buy(db, maya, DEC)
    visit(db, maya, staff, at(DEC, 5), card)

    assert only_row(calculate(db, DEC)).shared_card_of == ()


# --- Cancelled check-ins (requested change 7) ------------------------------


def test_a_cancelled_visit_isnt_a_single_entry(db: Session, staff: StaffUser) -> None:
    noa = add_customer(db)
    choose(db, noa, Plan.SINGLE_ENTRY, NOV, SINGLE)
    visit(db, noa, staff, at(NOV, 3))
    cancel(db, visit(db, noa, staff, at(NOV, 10)), staff)

    assert only_row(calculate(db, NOV)).payment_agorot == SINGLE


def test_a_cancelled_entry_leaves_the_card_covering_next_month(
    db: Session, staff: StaffUser
) -> None:
    noa = add_customer(db)
    card = buy(db, noa, NOV)
    use_up(db, noa, staff, card, NOV)
    # Its last entry was a mistake.
    cancel(db, visit_on_card(db, noa, staff, card), staff)

    row = only_row(calculate(db, DEC))

    assert (row.plans, row.payment_agorot) == ((Plan.PUNCH_CARD,), 0)


def visit_on_card(
    db: Session, customer: Customer, staff: StaffUser, card: PunchCard
) -> CheckIn:
    """The card's newest check-in."""
    newest = (
        db.query(CheckIn)
        .filter_by(punch_card_id=card.id)
        .order_by(CheckIn.checked_in_at.desc(), CheckIn.id.desc())
        .first()
    )
    assert newest is not None and newest.customer_id == customer.id
    return newest


def test_a_partners_cancelled_visit_makes_no_shared_card_row(
    db: Session, staff: StaffUser
) -> None:
    noa = add_customer(db, "Noa", "Levi")
    dan = add_customer(db, "Dan", "Cohen")
    card = buy(db, noa, NOV)
    share(db, card, dan, staff)
    cancel(db, visit(db, dan, staff, at(NOV, 6), card), staff)

    report = calculate(db, NOV)

    assert [row.customer_id for row in report.rows] == [noa.id]
