"""Guests: the host's name kept with a single entry, at the check-in and
when a manager changes it later, and what the database itself refuses.
Names and amounts are made up."""

import json
from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core import checkins, months, report_delivery
from app.core.activity_log import Action
from app.core.checkins import check_in_by_phone, check_in_manually
from app.core.db import get_engine
from app.core.guest_host_edits import host_editable, set_host
from app.core.guest_hosts import (
    HostNotAllowedError,
    InvalidHostNameError,
    clean_host_name,
    host_of,
    hosts_of,
)
from app.core.gym_settings import update_gym_settings
from app.core.models import (
    ActivityLogEntry,
    ChosenBy,
    Customer,
    DeliveryKind,
    DeviceSession,
    GuestHost,
    HealthForm,
    Plan,
    PlanChoice,
    Price,
    Report,
    ReportDelivery,
    StaffUser,
)
from app.core.months import Month
from app.core.permissions import Role
from app.core.plans import ChoiceReplacedError, correct_plan, covering_choice
from app.core.report_edits import ReportApprovedError
from app.core.report_generation import generate, latest

NOW = datetime(2026, 11, 15, 12, 0, tzinfo=UTC)
NOV = Month(2026, 11)
OCT = Month(2026, 10)
HOST = "ישראל ישראלי"
FAKE_PIN_HASH = "$argon2id$v=19$m=65536,t=3,p=4$fake"


@pytest.fixture(autouse=True)
def november(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(checkins, "utc_now", lambda: NOW)
    monkeypatch.setattr(months, "utc_now", lambda: NOW)


@pytest.fixture
def db(migrated_db: Path) -> Iterator[Session]:
    with Session(get_engine()) as session:
        for plan, amount in (
            (Plan.MONTHLY, 25000),
            (Plan.SINGLE_ENTRY, 4000),
            (Plan.PUNCH_CARD, 50000),
        ):
            session.add(
                Price(plan=plan, amount_agorot=amount, valid_from_month=Month(2026, 1))
            )
        session.flush()
        yield session


@pytest.fixture
def customer(db: Session) -> Customer:
    guest = Customer(
        first_name="Noa",
        last_name="Levi",
        phone="+972501234567",
        date_of_birth=date(1990, 5, 1),
    )
    db.add(guest)
    db.flush()
    db.add(
        HealthForm(
            customer_id=guest.id,
            form_version="test",
            answers_json="{}",
            signer_name="Noa Levi",
            signed_by_guardian=False,
            needs_doctor_note=False,
            signed_on=date(2026, 3, 1),
            document=b"%PDF-1.4 made up",
            expires_on=date(2026, 12, 31),
        )
    )
    db.flush()
    return guest


@pytest.fixture
def phone(db: Session, customer: Customer) -> DeviceSession:
    device = DeviceSession(
        customer_id=customer.id, token_hash="a" * 64, created_at=NOW, last_seen_at=NOW
    )
    db.add(device)
    db.flush()
    return device


def add_staff(db: Session, role: Role) -> StaffUser:
    member = StaffUser(display_name=role.value, role=role, pin_hash=FAKE_PIN_HASH)
    db.add(member)
    db.flush()
    return member


@pytest.fixture
def manager(db: Session) -> StaffUser:
    return add_staff(db, Role.MANAGER)


@pytest.fixture
def instructor(db: Session) -> StaffUser:
    return add_staff(db, Role.INSTRUCTOR)


def add_choice(
    db: Session,
    customer: Customer,
    plan: Plan = Plan.SINGLE_ENTRY,
    month: Month = NOV,
) -> PlanChoice:
    choice = PlanChoice(
        customer_id=customer.id,
        plan=plan,
        start_month=month,
        end_month=month,
        unit_price_agorot=4000,
        chosen_by=ChosenBy.CUSTOMER,
    )
    db.add(choice)
    db.flush()
    return choice


def add_report(db: Session, month: Month, *, approved_by: StaffUser | None) -> None:
    report = Report(month=month, rows_json="[]", generated_at=NOW)
    db.add(report)
    db.flush()
    if approved_by is not None:
        db.add(
            ReportDelivery(
                report_id=report.id,
                kind=DeliveryKind.APPROVAL,
                staff_user_id=approved_by.id,
            )
        )
        db.flush()


def logged(db: Session) -> list[tuple[str, dict[str, object], dict[str, object]]]:
    return [
        (row.action, json.loads(row.before_json or "{}"), json.loads(row.after_json))
        for row in db.scalars(select(ActivityLogEntry).order_by(ActivityLogEntry.id))
        if row.after_json is not None
    ]


# --- The name ---


@pytest.mark.parametrize(
    ("typed", "stored"),
    [
        ("  Yossi   Cohen ", "Yossi Cohen"),
        ("Yossi\nCohen", "Yossi Cohen"),
        # A direction mark some phone keyboards add, and a control character.
        ("\u200fישראל\u200e ישראלי\x07", HOST),
        ("x" * 60, "x" * 60),
    ],
)
def test_a_host_name_is_stored_as_one_clean_line(typed: str, stored: str) -> None:
    assert clean_host_name(typed) == stored


@pytest.mark.parametrize("typed", ["", "   ", "\u200f", "x" * 61])
def test_an_empty_or_long_host_name_is_refused(typed: str) -> None:
    with pytest.raises(InvalidHostNameError):
        clean_host_name(typed)


# --- With the check-in ---


def test_a_guest_on_the_phone_gets_a_single_entry_with_the_host(
    db: Session, phone: DeviceSession
) -> None:
    result = check_in_by_phone(db, phone, Plan.SINGLE_ENTRY, host=HOST)

    assert result.plan is not None
    assert result.plan.plan is Plan.SINGLE_ENTRY
    assert result.plan.unit_price_agorot == 4000
    assert host_of(db, result.plan) == HOST
    row = db.scalars(select(GuestHost)).one()
    assert row.staff is None
    # The customer's own choice isn't a staff change.
    assert logged(db) == []


def test_a_single_entry_without_a_host_has_none(
    db: Session, phone: DeviceSession
) -> None:
    result = check_in_by_phone(db, phone, Plan.SINGLE_ENTRY)

    assert result.plan is not None
    assert host_of(db, result.plan) is None


def test_a_host_is_ignored_when_the_month_is_covered(
    db: Session, customer: Customer, phone: DeviceSession
) -> None:
    add_choice(db, customer, Plan.MONTHLY)

    result = check_in_by_phone(db, phone, Plan.SINGLE_ENTRY, host=HOST)

    assert result.plan is not None
    assert result.plan.plan is Plan.MONTHLY
    assert db.scalars(select(GuestHost)).all() == []


@pytest.mark.parametrize("plan", [Plan.MONTHLY, Plan.PUNCH_CARD])
def test_a_host_goes_only_with_a_single_entry(
    db: Session, phone: DeviceSession, plan: Plan
) -> None:
    with pytest.raises(HostNotAllowedError):
        check_in_by_phone(db, phone, plan, host=HOST)


def test_an_instructor_records_a_guest_at_the_desk(
    db: Session, customer: Customer, instructor: StaffUser
) -> None:
    result = check_in_manually(db, customer, by=instructor, host=f" {HOST} ")

    assert result.plan is not None
    assert host_of(db, result.plan) == HOST
    assert db.scalars(select(GuestHost)).one().staff is instructor
    action, _, after = logged(db)[0]
    assert (action, after["host_name"]) == (Action.PLAN_CHOOSE, HOST)


def test_a_manager_records_a_guest_at_the_desk(
    db: Session, customer: Customer, manager: StaffUser
) -> None:
    result = check_in_manually(
        db, customer, by=manager, plan=Plan.SINGLE_ENTRY, host=HOST
    )

    assert result.plan is not None
    assert host_of(db, result.plan) == HOST


# --- Changing it later ---


def test_a_manager_adds_changes_and_removes_a_host(
    db: Session, customer: Customer, manager: StaffUser
) -> None:
    choice = add_choice(db, customer)

    for name in (HOST, "Maya Katz", None):
        assert set_host(db, choice, name, by=manager) is None
        assert host_of(db, choice) == name

    where = {"customer_id": customer.id, "month": "2026-11"}
    assert logged(db) == [
        (Action.PLAN_SET_HOST, {"host_name": None}, {**where, "host_name": HOST}),
        (
            Action.PLAN_SET_HOST,
            {"host_name": HOST},
            {**where, "host_name": "Maya Katz"},
        ),
        (
            Action.PLAN_SET_HOST,
            {"host_name": "Maya Katz"},
            {**where, "host_name": None},
        ),
    ]
    assert hosts_of(db, [choice.id]) == {}


def test_setting_the_same_host_saves_nothing(
    db: Session, customer: Customer, manager: StaffUser
) -> None:
    choice = add_choice(db, customer)
    set_host(db, choice, HOST, by=manager)
    set_host(db, choice, f"{HOST} ", by=manager)

    assert len(db.scalars(select(GuestHost)).all()) == 1
    assert len(logged(db)) == 1


def test_a_host_needs_a_single_entry_in_force(
    db: Session, customer: Customer, manager: StaffUser
) -> None:
    single = add_choice(db, customer)
    monthly = correct_plan(db, customer, single, Plan.MONTHLY, by=manager)

    with pytest.raises(HostNotAllowedError):
        set_host(db, monthly, HOST, by=manager)
    with pytest.raises(ChoiceReplacedError):
        set_host(db, single, HOST, by=manager)
    assert host_editable(db, [monthly, single]) == set()


def test_a_generated_month_says_to_generate_again(
    db: Session, customer: Customer, manager: StaffUser
) -> None:
    choice = add_choice(db, customer, month=OCT)
    add_report(db, OCT, approved_by=None)

    assert host_editable(db, [choice]) == {choice.id}
    assert set_host(db, choice, HOST, by=manager) == OCT


def test_an_approved_month_is_locked(
    db: Session, customer: Customer, manager: StaffUser
) -> None:
    october = add_choice(db, customer, month=OCT)
    november = add_choice(db, customer)
    add_report(db, OCT, approved_by=manager)

    with pytest.raises(ReportApprovedError):
        set_host(db, october, HOST, by=manager)
    assert host_editable(db, [november, october]) == {november.id}


# --- Correcting the plan ---


def test_a_guest_changed_to_monthly_loses_the_host(
    db: Session, customer: Customer, manager: StaffUser
) -> None:
    single = add_choice(db, customer)
    set_host(db, single, HOST, by=manager)

    monthly = correct_plan(db, customer, single, Plan.MONTHLY, by=manager)
    back = correct_plan(db, customer, monthly, Plan.SINGLE_ENTRY, by=manager)

    # Kept in the history only.
    assert hosts_of(db, [single.id, monthly.id, back.id]) == {single.id: HOST}


def test_a_new_single_entry_price_keeps_the_host(
    db: Session, customer: Customer, manager: StaffUser
) -> None:
    single = add_choice(db, customer)
    set_host(db, single, HOST, by=manager)
    db.add(Price(plan=Plan.SINGLE_ENTRY, amount_agorot=4500, valid_from_month=NOV))
    db.flush()

    correct_plan(db, customer, single, Plan.SINGLE_ENTRY, by=manager)

    covering = covering_choice(db, customer, NOV)
    assert covering is not None
    assert (covering.unit_price_agorot, host_of(db, covering)) == (4500, HOST)
    assert logged(db)[-1][2]["host_name"] == HOST


# --- The database itself ---


@pytest.mark.parametrize("name", ["", "x" * 61])
def test_the_database_refuses_a_bad_name(
    db: Session, customer: Customer, name: str
) -> None:
    db.add(GuestHost(plan_choice_id=add_choice(db, customer).id, host_name=name))
    with pytest.raises(IntegrityError):
        db.flush()


def test_the_database_refuses_a_host_on_another_plan(
    db: Session, customer: Customer
) -> None:
    monthly = add_choice(db, customer, Plan.MONTHLY)
    db.add(GuestHost(plan_choice_id=monthly.id, host_name=HOST))
    with pytest.raises(IntegrityError, match="only a single entry has a host"):
        db.flush()


@pytest.mark.parametrize(
    "statement", ["UPDATE guest_hosts SET host_name = 'x'", "DELETE FROM guest_hosts"]
)
def test_a_host_row_cant_be_changed_or_deleted(
    db: Session, customer: Customer, statement: str
) -> None:
    db.add(GuestHost(plan_choice_id=add_choice(db, customer).id, host_name=HOST))
    db.flush()
    with pytest.raises(IntegrityError, match="guest_hosts is append-only"):
        db.execute(text(statement))


@pytest.mark.parametrize("name", [HOST, None])
def test_a_report_with_an_old_host_cant_be_approved_until_generated_again(
    db: Session, customer: Customer, manager: StaffUser, name: str | None
) -> None:
    update_gym_settings(db, {"report_recipients": ["accounts@example.com"]}, by=manager)
    choice = add_choice(db, customer, month=OCT)
    set_host(db, choice, "Dana Katz", by=manager)
    db.commit()
    generate(OCT, by=manager)
    outdated = newest_report(db)

    assert set_host(db, choice, name, by=manager) == OCT
    db.commit()
    with pytest.raises(report_delivery.ReportOutdatedError):
        report_delivery.start_approve_and_send(db, OCT, outdated, by=manager)

    generate(OCT, by=manager)
    report_delivery.start_approve_and_send(db, OCT, newest_report(db), by=manager)
    saved = latest(db, OCT)
    assert saved is not None
    assert [row.host for row in saved.report.rows] == [name]
    # Lets go of the month's claim, as a refused request does.
    db.rollback()


def newest_report(db: Session) -> int:
    db.rollback()
    report_id = report_delivery.status(db, OCT).report_id
    assert report_id is not None
    return report_id
