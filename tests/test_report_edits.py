"""A manager's edits to a month's report: applied over the calculated
amounts at each generation. Names and amounts are made up."""

import io
from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from openpyxl import load_workbook
from sqlalchemy.orm import Session

from app.core import months
from app.core.db import get_engine
from app.core.models import (
    ChosenBy,
    Customer,
    Plan,
    PlanChoice,
    ReportEdit,
    StaffUser,
)
from app.core.months import Month
from app.core.permissions import Role
from app.core.report_edits import apply_edits
from app.core.report_generation import EXCEL, file_path, generate, latest
from app.core.reports import MonthReport, ReportRow, RowEdit, calculate

NOV = Month(2026, 11)
OCT = Month(2026, 10)
MONTHLY = 25000
FAKE_PIN_HASH = "$argon2id$v=19$m=65536,t=3,p=4$fake"
# Midday on 3 December 2026: November is over.
NOW = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def december(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(months, "utc_now", lambda: NOW)


@pytest.fixture
def db(migrated_db: Path) -> Iterator[Session]:
    with Session(get_engine()) as session:
        yield session


@pytest.fixture
def manager(db: Session) -> StaffUser:
    member = StaffUser(display_name="Dana", role=Role.MANAGER, pin_hash=FAKE_PIN_HASH)
    db.add(member)
    db.commit()
    return member


def add_monthly(db: Session, first: str, last: str, phone: str) -> Customer:
    """A customer on the monthly plan in November."""
    customer = Customer(
        first_name=first, last_name=last, phone=phone, date_of_birth=date(1990, 5, 1)
    )
    db.add(customer)
    db.flush()
    db.add(
        PlanChoice(
            customer_id=customer.id,
            plan=Plan.MONTHLY,
            start_month=NOV,
            end_month=NOV,
            unit_price_agorot=MONTHLY,
            chosen_at=datetime(2026, 11, 2, 10, tzinfo=UTC),
            chosen_by=ChosenBy.CUSTOMER,
        )
    )
    db.commit()
    return customer


@pytest.fixture
def noa(db: Session) -> Customer:
    return add_monthly(db, "Noa", "Levi", "+972501234567")


@pytest.fixture
def yossi(db: Session) -> Customer:
    return add_monthly(db, "Yossi", "Cohen", "+972501234568")


def add_edit(
    db: Session,
    customer: Customer,
    manager: StaffUser,
    amount: int | None,
    *,
    month: Month = NOV,
    calculated: int = MONTHLY,
    reason: str = "Half a month",
) -> None:
    db.rollback()
    db.add(
        ReportEdit(
            month=month,
            customer_id=customer.id,
            amount_agorot=amount,
            calculated_agorot=calculated,
            reason=None if amount is None else reason,
            staff_user_id=manager.id,
        )
    )
    db.commit()


def rows(db: Session) -> dict[str, ReportRow]:
    report = apply_edits(db, calculate(db, NOV))
    return {row.first_name: row for row in report.rows}


def saved_rows(db: Session) -> dict[str, ReportRow]:
    db.rollback()
    saved = latest(db, NOV)
    assert saved is not None
    return {row.first_name: row for row in saved.report.rows}


# --- Applying -------------------------------------------------------------


def test_an_edit_replaces_only_its_customers_amount_and_keeps_the_calculated(
    db: Session, manager: StaffUser, noa: Customer, yossi: Customer
) -> None:
    add_edit(db, noa, manager, 12500)

    result = rows(db)

    assert result["Noa"].payment_agorot == 12500
    assert result["Noa"].edit == RowEdit(MONTHLY, "Half a month", "Dana", False)
    # The rest of the row is as calculated.
    assert result["Noa"].plans == (Plan.MONTHLY,)
    assert result["Noa"].ends_on == date(2026, 11, 30)
    assert result["Yossi"].payment_agorot == MONTHLY
    assert result["Yossi"].edit is None


def test_an_edit_to_nothing_to_pay_counts(
    db: Session, manager: StaffUser, noa: Customer
) -> None:
    add_edit(db, noa, manager, 0)

    row = rows(db)["Noa"]

    assert row.payment_agorot == 0
    assert row.edit is not None


def test_the_newest_edit_wins(db: Session, manager: StaffUser, noa: Customer) -> None:
    add_edit(db, noa, manager, 12500)
    add_edit(db, noa, manager, 20000, reason="A week off")

    row = rows(db)["Noa"]

    assert row.payment_agorot == 20000
    assert row.edit is not None and row.edit.reason == "A week off"


def test_going_back_to_the_calculated_amount_leaves_no_edit(
    db: Session, manager: StaffUser, noa: Customer
) -> None:
    add_edit(db, noa, manager, 12500)
    add_edit(db, noa, manager, None)

    assert apply_edits(db, calculate(db, NOV)) == calculate(db, NOV)


def test_another_months_edit_doesnt_count(
    db: Session, manager: StaffUser, noa: Customer
) -> None:
    add_edit(db, noa, manager, 12500, month=OCT)

    assert rows(db)["Noa"].edit is None


def test_the_edit_wins_over_a_calculated_amount_that_changed_and_says_so(
    db: Session, manager: StaffUser, noa: Customer
) -> None:
    # Made when the report had calculated ₪300.
    add_edit(db, noa, manager, 12500, calculated=30000)

    row = rows(db)["Noa"]

    assert row.payment_agorot == 12500
    assert row.edit is not None
    assert row.edit.calculated_agorot == MONTHLY
    assert row.edit.calculated_changed


def test_an_edit_without_a_row_adds_none(
    db: Session, manager: StaffUser, noa: Customer
) -> None:
    add_edit(db, noa, manager, 12500)

    assert apply_edits(db, MonthReport(NOV, ())) == MonthReport(NOV, ())


# --- In a generation ------------------------------------------------------


def test_the_snapshot_and_the_files_hold_the_edited_amount(
    db: Session, manager: StaffUser, noa: Customer
) -> None:
    add_edit(db, noa, manager, 12550)

    generate(NOV, by=manager)

    row = saved_rows(db)["Noa"]
    assert row.payment_agorot == 12550
    assert row.edit == RowEdit(MONTHLY, "Half a month", "Dana", False)
    book = load_workbook(io.BytesIO(file_path(NOV, EXCEL).read_bytes()))
    sheet = book.active
    assert sheet["D4"].value == 125.5
    # The recipients see only the final amount: no original, no reason.
    cells = [cell for line in sheet.iter_rows(values_only=True) for cell in line]
    assert MONTHLY / 100 not in cells
    assert not any("Half a month" in str(cell) for cell in cells)


def test_an_edit_survives_regenerating(
    db: Session, manager: StaffUser, noa: Customer
) -> None:
    add_edit(db, noa, manager, 12500)

    generate(NOV, by=manager)
    first = saved_rows(db)
    generate(NOV, by=manager)

    assert saved_rows(db) == first
    assert first["Noa"].payment_agorot == 12500
