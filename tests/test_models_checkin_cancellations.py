"""The checkin_cancellations table model: a check-in is cancelled at most
once, rows can't be changed or deleted, and the triggers exist. Names and
numbers are made up."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.db import get_engine
from app.core.models import CheckIn, CheckInCancellation

FAKE_PIN_HASH = "$argon2id$v=19$m=65536,t=3,p=4$fake"


@pytest.fixture
def db(migrated_db: Path) -> Iterator[Session]:
    with Session(get_engine()) as db_session:
        db_session.execute(
            text(
                "INSERT INTO customers (first_name, last_name, phone,"
                " date_of_birth, notes, created_at, active) VALUES"
                " ('Dana', 'Levi', '+972501234567', '1990-05-01', '',"
                " '2026-10-30 09:00:00.000000', 1)"
            )
        )
        db_session.execute(
            text(
                "INSERT INTO staff_users (display_name, role, pin_hash,"
                " failed_attempts, active, created_at) VALUES ('Noa', 'manager',"
                " :hash, 0, 1, '2026-10-30 09:00:00.000000')"
            ),
            {"hash": FAKE_PIN_HASH},
        )
        # Two manual check-ins by customer 1.
        for hour in ("09", "18"):
            db_session.execute(
                text(
                    "INSERT INTO checkins (customer_id, checked_in_at, method,"
                    " staff_user_id) VALUES (1, :at, 'manual', 1)"
                ),
                {"at": f"2026-11-05 {hour}:00:00.000000"},
            )
        db_session.commit()
        yield db_session


def insert(db: Session, **values: object) -> None:
    """A cancellation with plain SQL, past the model's own types: check-in
    1, by staff member 1, by default."""
    row = {
        "checkin_id": 1,
        "staff_user_id": 1,
        "created_at": "2026-11-05 10:00:00.000000",
        **values,
    }
    db.execute(
        text(
            "INSERT INTO checkin_cancellations (checkin_id, staff_user_id,"
            " created_at) VALUES (:checkin_id, :staff_user_id, :created_at)"
        ),
        row,
    )


def test_a_row_reads_back_with_its_timestamp(db: Session) -> None:
    db.add(CheckInCancellation(checkin_id=1, staff_user_id=1))
    db.commit()
    db.expire_all()

    row = db.query(CheckInCancellation).one()
    assert row.created_at.tzinfo is not None
    assert row.staff.id == 1
    checkin = db.get(CheckIn, 1)
    assert checkin is not None and checkin.cancellation is row
    other = db.get(CheckIn, 2)
    assert other is not None and other.cancellation is None


def test_a_check_in_is_cancelled_at_most_once(db: Session) -> None:
    insert(db)
    db.commit()
    with pytest.raises(IntegrityError):
        insert(db)
    db.rollback()
    # Another check-in may still be cancelled.
    insert(db, checkin_id=2)
    db.commit()


@pytest.mark.parametrize(
    "bad",
    [
        {"checkin_id": 99},
        {"checkin_id": None},
        {"staff_user_id": 99},
        {"staff_user_id": None},
        {"created_at": None},
    ],
)
def test_the_database_refuses_bad_rows(db: Session, bad: dict[str, object]) -> None:
    with pytest.raises(IntegrityError):
        insert(db, **bad)


def test_rows_cannot_be_updated_or_deleted(db: Session) -> None:
    insert(db)
    db.commit()

    with pytest.raises(IntegrityError, match="append-only"):
        db.execute(text("UPDATE checkin_cancellations SET checkin_id = 2"))
    db.rollback()
    with pytest.raises(IntegrityError, match="append-only"):
        db.execute(text("DELETE FROM checkin_cancellations"))
    db.rollback()
    assert db.query(CheckInCancellation).count() == 1


def test_the_triggers_exist_at_head(db: Session) -> None:
    triggers = db.scalars(
        text(
            "SELECT name FROM sqlite_master"
            " WHERE type = 'trigger' AND tbl_name = 'checkin_cancellations'"
        )
    ).all()
    assert sorted(triggers) == [
        "checkin_cancellations_no_delete",
        "checkin_cancellations_no_update",
    ]
