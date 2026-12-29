"""A manager's edits to a month's report: applied over the calculated
amounts at each generation, saved and undone, refused once the month was
approved, and never missing from a report that gets approved. Names and
amounts are made up."""

import io
import json
from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from openpyxl import load_workbook
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import email, months, report_delivery, report_files, report_generation
from app.core.activity_log import Action, Target
from app.core.db import get_engine
from app.core.gym_settings import update_gym_settings
from app.core.models import (
    ActivityLogEntry,
    ChosenBy,
    Customer,
    DeliveryKind,
    Plan,
    PlanChoice,
    Report,
    ReportDelivery,
    ReportEdit,
    StaffUser,
)
from app.core.months import Month
from app.core.permissions import Role
from app.core.report_edits import (
    MAX_AMOUNT_AGOROT,
    InvalidAmountError,
    InvalidReasonError,
    NothingToUndoError,
    NotInReportError,
    ReportApprovedError,
    SameAmountError,
    edit_payment,
    undo_edit,
)
from app.core.report_generation import EXCEL, file_path, generate, latest
from app.core.reports import MonthReport, ReportRow, RowEdit, apply_edits, calculate

NOV = Month(2026, 11)
OCT = Month(2026, 10)
MONTHLY = 25000
FAKE_PIN_HASH = "$argon2id$v=19$m=65536,t=3,p=4$fake"
# Midday on 3 December 2026: November is over.
NOW = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def december(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(months, "utc_now", lambda: NOW)


@pytest.fixture(autouse=True)
def no_claims() -> Iterator[None]:
    yield
    # A failed test may leave a claim behind; the next test starts clean.
    report_generation._claims.clear()  # noqa: SLF001
    report_delivery._claims.clear()  # noqa: SLF001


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
    # The recipients see the final amount and why, never the calculated one
    # or who changed it.
    assert sheet["F4"].value == "Half a month"
    cells = [cell for line in sheet.iter_rows(values_only=True) for cell in line]
    assert MONTHLY / 100 not in cells
    assert not any("Dana" in str(cell) for cell in cells)


def test_an_edit_survives_regenerating(
    db: Session, manager: StaffUser, noa: Customer
) -> None:
    add_edit(db, noa, manager, 12500)

    generate(NOV, by=manager)
    first = saved_rows(db)
    generate(NOV, by=manager)

    assert saved_rows(db) == first
    assert first["Noa"].payment_agorot == 12500


# --- Saving ---------------------------------------------------------------


@pytest.fixture
def generated(db: Session, manager: StaffUser, noa: Customer) -> int:
    """November's report, generated: its id."""
    generate(NOV, by=manager)
    return newest_id(db)


def newest_id(db: Session) -> int:
    db.rollback()
    report_id = report_delivery.status(db, NOV).report_id
    assert report_id is not None
    return report_id


def edit(
    db: Session,
    noa: Customer,
    manager: StaffUser,
    amount: int = 12500,
    reason: str = "Half a month",
) -> None:
    """Edit Noa's row in the newest generation, as the route does: commit,
    then run the job."""
    report_id = newest_id(db)
    job = edit_payment(db, NOV, report_id, noa.id, amount, reason, by=manager)
    db.commit()
    job()


def undo(db: Session, noa: Customer, manager: StaffUser) -> None:
    job = undo_edit(db, NOV, newest_id(db), noa.id, by=manager)
    db.commit()
    job()


def edits(db: Session) -> list[ReportEdit]:
    db.rollback()
    return list(db.scalars(select(ReportEdit).order_by(ReportEdit.id)))


def edit_logs(db: Session) -> list[ActivityLogEntry]:
    db.rollback()
    return list(
        db.scalars(
            select(ActivityLogEntry)
            .where(ActivityLogEntry.target_type == Target.CUSTOMER)
            .order_by(ActivityLogEntry.id)
        )
    )


def test_saving_an_edit_generates_the_report_again_with_it(
    db: Session, manager: StaffUser, noa: Customer, generated: int
) -> None:
    edit(db, noa, manager, 12500, "  Half a month ")

    assert newest_id(db) != generated
    row = saved_rows(db)["Noa"]
    assert row.payment_agorot == 12500
    assert row.edit == RowEdit(MONTHLY, "Half a month", "Dana", False)
    [saved] = edits(db)
    assert saved.calculated_agorot == MONTHLY
    assert saved.staff_user_id == manager.id
    # The generation it was made on still holds what it held.
    old = db.get_one(Report, generated)
    [old_row] = report_generation.from_json(NOV, old.rows_json).rows
    assert old_row.payment_agorot == MONTHLY


def test_a_second_edit_keeps_the_calculated_amount(
    db: Session, manager: StaffUser, noa: Customer, generated: int
) -> None:
    edit(db, noa, manager, 12500)
    edit(db, noa, manager, 20000)

    row = saved_rows(db)["Noa"]
    assert row.payment_agorot == 20000
    assert row.edit is not None and row.edit.calculated_agorot == MONTHLY
    assert [saved.calculated_agorot for saved in edits(db)] == [MONTHLY, MONTHLY]


def test_undoing_goes_back_to_the_calculated_amount_and_keeps_the_record(
    db: Session, manager: StaffUser, noa: Customer, generated: int
) -> None:
    edit(db, noa, manager)
    undo(db, noa, manager)

    row = saved_rows(db)["Noa"]
    assert (row.payment_agorot, row.edit) == (MONTHLY, None)
    assert [saved.amount_agorot for saved in edits(db)] == [12500, None]


def test_an_edit_and_its_undo_are_logged(
    db: Session, manager: StaffUser, noa: Customer, generated: int
) -> None:
    edit(db, noa, manager)
    undo(db, noa, manager)

    calculated = {"payment_agorot": MONTHLY, "reason": None}
    edited = {"payment_agorot": 12500, "reason": "Half a month"}
    first, second = edit_logs(db)
    assert (first.action, second.action) == (
        Action.REPORT_EDIT_PAYMENT,
        Action.REPORT_UNDO_PAYMENT_EDIT,
    )
    for entry, before, after in (
        (first, calculated, edited),
        (second, edited, calculated),
    ):
        assert (entry.staff_user_id, entry.target_id) == (manager.id, noa.id)
        assert json.loads(entry.before_json or "") == before
        assert json.loads(entry.after_json or "") == {"month": "2026-11", **after}


# --- Refusals -------------------------------------------------------------


@pytest.mark.parametrize("amount", [-1, MAX_AMOUNT_AGOROT + 1, 80.5, True])
def test_a_bad_amount_is_refused(
    db: Session, manager: StaffUser, noa: Customer, generated: int, amount: int
) -> None:
    with pytest.raises(InvalidAmountError):
        edit(db, noa, manager, amount)
    assert edits(db) == []


@pytest.mark.parametrize("reason", ["", "   ", "x" * 201])
def test_a_reason_is_required(
    db: Session, manager: StaffUser, noa: Customer, generated: int, reason: str
) -> None:
    with pytest.raises(InvalidReasonError):
        edit(db, noa, manager, reason=reason)
    assert edits(db) == []


def test_the_calculated_amount_is_refused_even_after_an_edit(
    db: Session, manager: StaffUser, noa: Customer, generated: int
) -> None:
    with pytest.raises(SameAmountError):
        edit(db, noa, manager, MONTHLY)
    edit(db, noa, manager)
    with pytest.raises(SameAmountError):
        edit(db, noa, manager, MONTHLY)


def test_theres_nothing_to_undo_without_an_edit(
    db: Session, manager: StaffUser, noa: Customer, generated: int
) -> None:
    with pytest.raises(NothingToUndoError):
        undo(db, noa, manager)
    edit(db, noa, manager)
    undo(db, noa, manager)
    with pytest.raises(NothingToUndoError):
        undo(db, noa, manager)


def test_a_customer_without_a_row_cant_be_edited(
    db: Session, manager: StaffUser, generated: int, yossi: Customer
) -> None:
    # Yossi was added after the report was generated.
    with pytest.raises(NotInReportError):
        edit_payment(db, NOV, generated, yossi.id, 100, "Trial", by=manager)


def test_an_edit_on_an_older_generation_is_refused(
    db: Session, manager: StaffUser, noa: Customer, generated: int
) -> None:
    generate(NOV, by=manager)
    db.rollback()

    with pytest.raises(report_delivery.ReportChangedError):
        edit_payment(db, NOV, generated, noa.id, 100, "Trial", by=manager)


def test_edits_wait_for_a_running_generation_and_for_an_email(
    db: Session, manager: StaffUser, noa: Customer, generated: int
) -> None:
    job = report_generation.start(NOV, by=manager)
    with pytest.raises(report_delivery.GenerationRunningError):
        edit(db, noa, manager)
    job()

    report_delivery._claim(NOV)  # noqa: SLF001
    with pytest.raises(report_delivery.SendingError):
        edit(db, noa, manager)
    assert edits(db) == []


def test_a_request_that_rolls_back_saves_nothing_and_frees_the_month(
    db: Session, manager: StaffUser, noa: Customer, generated: int
) -> None:
    edit_payment(db, NOV, generated, noa.id, 100, "Trial", by=manager)
    assert report_generation.is_generating(NOV)

    db.rollback()

    assert not report_generation.is_generating(NOV)
    assert edits(db) == []


# --- The lock, and approving ----------------------------------------------


@pytest.fixture
def recipients(db: Session, manager: StaffUser) -> None:
    update_gym_settings(db, {"report_recipients": ["accounts@example.com"]}, by=manager)
    db.commit()


def test_an_approved_month_is_locked_even_after_regenerating(
    db: Session, manager: StaffUser, noa: Customer, generated: int
) -> None:
    edit(db, noa, manager)
    db.add(
        ReportDelivery(
            report_id=newest_id(db),
            kind=DeliveryKind.APPROVAL,
            staff_user_id=manager.id,
        )
    )
    db.commit()
    approved = saved_rows(db)

    for _ in range(2):
        with pytest.raises(ReportApprovedError):
            edit(db, noa, manager, 100)
        with pytest.raises(ReportApprovedError):
            undo(db, noa, manager)
        # The new generation is unapproved, but the month went out.
        generate(NOV, by=manager)

    assert saved_rows(db) == approved
    assert len(edits(db)) == 1


@pytest.mark.usefixtures("recipients")
def test_a_report_missing_an_edit_cant_be_approved(
    db: Session,
    manager: StaffUser,
    noa: Customer,
    generated: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def broken(_: MonthReport) -> bytes:
        raise OSError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr(report_files, "excel", broken)
        with pytest.raises(OSError, match="disk full"):
            edit(db, noa, manager)
    # The edit was saved, but the report still shows the old amount.
    assert newest_id(db) == generated
    assert len(edits(db)) == 1
    with pytest.raises(report_delivery.ReportOutdatedError):
        report_delivery.start_approve_and_send(db, NOV, generated, by=manager)

    generate(NOV, by=manager)

    report_delivery.start_approve_and_send(db, NOV, newest_id(db), by=manager)
    assert saved_rows(db)["Noa"].payment_agorot == 12500


@pytest.mark.usefixtures("recipients")
def test_a_report_still_holding_an_undone_edit_cant_be_approved(
    db: Session, manager: StaffUser, noa: Customer, generated: int
) -> None:
    edit(db, noa, manager)
    # Undone, but never generated again.
    add_edit(db, noa, manager, None)

    with pytest.raises(report_delivery.ReportOutdatedError):
        report_delivery.start_approve_and_send(db, NOV, newest_id(db), by=manager)


@pytest.mark.usefixtures("recipients")
def test_the_recipients_get_the_edited_amount(
    db: Session,
    manager: StaffUser,
    noa: Customer,
    generated: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent: list[email.Attachment] = []
    monkeypatch.setattr(
        email, "send", lambda _to, _subject, _body, attached, **_: sent.extend(attached)
    )
    edit(db, noa, manager, 12550)

    job = report_delivery.start_approve_and_send(db, NOV, newest_id(db), by=manager)
    db.commit()
    job()

    sheet = load_workbook(io.BytesIO(sent[0].data)).active
    assert sheet["D4"].value == 125.5
