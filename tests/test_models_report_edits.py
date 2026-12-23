"""The report_edits table model: types, the checks the database itself
enforces, and that an edit can't be changed or deleted. Names and amounts are
made up."""

from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.db import get_engine
from app.core.models import Customer, ReportEdit, StaffUser
from app.core.months import Month

FAKE_PIN_HASH = "$argon2id$v=19$m=65536,t=3,p=4$fake"


@pytest.fixture
def db(migrated_db: Path) -> Iterator[Session]:
    with Session(get_engine()) as db_session:
        db_session.add(
            StaffUser(display_name="Noa", role="manager", pin_hash=FAKE_PIN_HASH)
        )
        db_session.add(
            Customer(
                first_name="Dana",
                last_name="Levi",
                phone="+972501234567",
                date_of_birth=date(1990, 3, 17),
            )
        )
        db_session.commit()
        yield db_session


def insert_edit(db: Session, **values: object) -> None:
    """Insert an edit with plain SQL, past the model's own types."""
    row = {
        "month": "2026-11",
        "customer_id": 1,
        "amount_agorot": 8000,
        "calculated_agorot": 12000,
        "reason": "One visit was a trial",
        "staff_user_id": 1,
        "created_at": "2026-12-01 09:00:00.000000",
        **values,
    }
    db.execute(
        text(
            "INSERT INTO report_edits (month, customer_id, amount_agorot,"
            " calculated_agorot, reason, staff_user_id, created_at) VALUES"
            " (:month, :customer_id, :amount_agorot, :calculated_agorot,"
            " :reason, :staff_user_id, :created_at)"
        ),
        row,
    )


UNDO = {"amount_agorot": None, "reason": None}


def test_a_row_reads_back_with_its_types_and_timestamp(db: Session) -> None:
    db.add(
        ReportEdit(
            month=Month(2026, 11),
            customer_id=1,
            amount_agorot=8000,
            calculated_agorot=12000,
            reason="One visit was a trial",
            staff_user_id=1,
        )
    )
    db.commit()
    db.expire_all()

    row = db.query(ReportEdit).one()
    assert row.month == Month(2026, 11)
    assert (row.amount_agorot, row.calculated_agorot) == (8000, 12000)
    assert row.customer.first_name == "Dana"
    assert row.staff.display_name == "Noa"
    assert row.created_at.tzinfo is not None


@pytest.mark.parametrize(
    "good", [{}, {"amount_agorot": 0}, {"reason": "x" * 200}, UNDO]
)
def test_the_database_accepts_good_rows(db: Session, good: dict[str, object]) -> None:
    insert_edit(db, **good)
    db.commit()


@pytest.mark.parametrize(
    "bad",
    [
        {"month": "2026-13"},
        {"month": None},
        {"amount_agorot": -1},
        {"amount_agorot": 80.5},
        {"calculated_agorot": -1},
        {"calculated_agorot": 80.5},
        {"calculated_agorot": None},
        # An edit has a reason; going back to the calculated amount has none.
        {"reason": None},
        {"reason": ""},
        {"reason": "x" * 201},
        {"amount_agorot": None},
        {"customer_id": 99},
        {"staff_user_id": 99},
        {"staff_user_id": None},
        {"created_at": None},
    ],
)
def test_the_database_refuses_bad_rows(db: Session, bad: dict[str, object]) -> None:
    with pytest.raises(IntegrityError):
        insert_edit(db, **bad)


@pytest.mark.parametrize(
    "statement",
    ["UPDATE report_edits SET amount_agorot = 1", "DELETE FROM report_edits"],
)
def test_an_edit_cant_be_changed_or_deleted(db: Session, statement: str) -> None:
    insert_edit(db)
    db.commit()

    with pytest.raises(IntegrityError, match="report_edits is append-only"):
        db.execute(text(statement))
