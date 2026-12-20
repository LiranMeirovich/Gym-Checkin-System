"""The parent_forms and parent_form_emails table models: types, checks, one
signature per form, and what may change after a row is added. Names and
addresses are made up."""

from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.db import get_engine
from app.core.models import EmailOutcome, ParentForm, ParentFormEmail

# Not a real hash; it only has to look like one to pass the CHECK.
FAKE_PIN_HASH = "$argon2id$v=19$m=65536,t=3,p=4$fake"
NOW = "2026-12-20 09:00:00.000000"


@pytest.fixture
def db(migrated_db: Path) -> Iterator[Session]:
    with Session(get_engine()) as db_session:
        db_session.execute(
            text(
                "INSERT INTO customers (first_name, last_name, phone,"
                " date_of_birth, notes, created_at, active) VALUES"
                " ('Dana', 'Levi', '+972501234567', '2012-05-01', '', :now, 1)"
            ),
            {"now": NOW},
        )
        db_session.execute(
            text(
                "INSERT INTO staff_users (display_name, role, pin_hash,"
                " failed_attempts, active, created_at) VALUES ('Noa', 'manager',"
                " :hash, 0, 1, :now)"
            ),
            {"hash": FAKE_PIN_HASH, "now": NOW},
        )
        for _ in range(2):
            db_session.execute(
                text(
                    "INSERT INTO health_forms (customer_id, form_version,"
                    " answers_json, needs_doctor_note, signer_name,"
                    " signed_by_guardian, signed_on, expires_on, document,"
                    " created_at) VALUES (1, 'test', '{}', 0, 'Avi Levi', 1,"
                    " '2026-12-21', '2026-12-31', :pdf, :now)"
                ),
                {"pdf": b"%PDF-1.4 made up", "now": NOW},
            )
        db_session.commit()
        yield db_session


def insert(db: Session, table: str, row: dict[str, object]) -> int:
    """Insert a row with plain SQL, past the model's own types."""
    columns = ", ".join(row)
    values = ", ".join(f":{name}" for name in row)
    result = db.execute(
        text(f"INSERT INTO {table} ({columns}) VALUES ({values}) RETURNING id"),  # noqa: S608
        row,
    )
    return int(result.scalar_one())


def insert_form(db: Session, **values: object) -> int:
    return insert(
        db,
        "parent_forms",
        {
            "customer_id": 1,
            "form_version": "test",
            "answers_json": "{}",
            "needs_doctor_note": 0,
            "filled_on": "2026-12-20",
            "expires_on": "2026-12-31",
            "created_at": NOW,
            **values,
        },
    )


def insert_email(db: Session, **values: object) -> int:
    return insert(
        db,
        "parent_form_emails",
        {
            "parent_form_id": 1,
            "address": "parent@example.com",
            "token_hash": "a" * 64,
            "staff_user_id": None,
            "created_at": NOW,
            "outcome": None,
            "health_form_id": None,
            **values,
        },
    )


def test_rows_read_back(db: Session) -> None:
    form = ParentForm(
        customer_id=1,
        form_version="test",
        answers_json="{}",
        needs_doctor_note=True,
        filled_on=date(2026, 12, 31),
        # A form filled in on 31 December lasts that one day.
        expires_on=date(2026, 12, 31),
    )
    db.add(
        ParentFormEmail(
            parent_form=form, address="parent@example.com", token_hash="a" * 64
        )
    )
    db.commit()
    db.expire_all()

    email = db.query(ParentFormEmail).one()
    assert email.parent_form.customer.first_name == "Dana"
    assert email.parent_form.needs_doctor_note is True
    assert email.parent_form.created_at.tzinfo is not None
    assert email.created_at.tzinfo is not None
    assert (email.staff, email.outcome, email.health_form) == (None, None, None)


@pytest.mark.parametrize(
    "bad",
    [
        {"customer_id": None},
        {"customer_id": 99},
        {"form_version": ""},
        {"answers_json": "not json"},
        {"needs_doctor_note": 2},
        {"filled_on": "20/12/2026"},
        {"expires_on": "2026-02-30"},
        {"expires_on": "2026-12-19"},
        {"created_at": None},
    ],
)
def test_the_database_refuses_bad_forms(db: Session, bad: dict[str, object]) -> None:
    with pytest.raises(IntegrityError):
        insert_form(db, **bad)


@pytest.mark.parametrize(
    "bad",
    [
        {"parent_form_id": None},
        {"parent_form_id": 99},
        {"address": ""},
        {"address": "a" * 255},
        {"token_hash": "a-plain-token"},
        {"token_hash": "A" * 64},
        {"staff_user_id": 99},
        {"outcome": "maybe"},
        {"health_form_id": 99},
        {"created_at": None},
    ],
)
def test_the_database_refuses_bad_emails(db: Session, bad: dict[str, object]) -> None:
    insert_form(db)
    with pytest.raises(IntegrityError):
        insert_email(db, **bad)


def test_a_token_belongs_to_one_email(db: Session) -> None:
    insert_form(db)
    insert_email(db)
    with pytest.raises(IntegrityError):
        insert_email(db)


def test_a_form_is_signed_at_most_once(db: Session) -> None:
    insert_form(db)
    insert_email(db, health_form_id=1)
    # Other emails for the same form are fine, unsigned.
    insert_email(db, token_hash="b" * 64)
    insert_email(db, token_hash="c" * 64)

    with pytest.raises(IntegrityError):
        insert_email(db, token_hash="d" * 64, health_form_id=2)


def test_a_signed_form_comes_from_one_email(db: Session) -> None:
    insert_form(db)
    insert_form(db)
    insert_email(db, health_form_id=1)

    with pytest.raises(IntegrityError):
        insert_email(db, parent_form_id=2, token_hash="b" * 64, health_form_id=1)


def test_the_outcome_and_the_signed_form_are_filled_in_once(db: Session) -> None:
    insert_form(db)
    insert_email(db)
    db.commit()
    email = db.query(ParentFormEmail).one()

    email.outcome = EmailOutcome.SENT
    db.commit()
    email.health_form_id = 1
    db.commit()

    for change in (
        "outcome = 'failed'",
        "outcome = NULL",
        "health_form_id = 2",
        "health_form_id = NULL",
    ):
        with pytest.raises(IntegrityError, match="once"):
            db.execute(text(f"UPDATE parent_form_emails SET {change}"))  # noqa: S608
        db.rollback()


@pytest.mark.parametrize(
    "change",
    [
        "id = 5",
        "parent_form_id = 2",
        "address = 'other@example.com'",
        f"token_hash = '{'b' * 64}'",
        "staff_user_id = 1",
        "created_at = '2026-12-21 09:00:00.000000'",
        # Not even along with an allowed change.
        "outcome = 'sent', address = 'other@example.com'",
    ],
)
def test_nothing_else_about_an_email_changes(db: Session, change: str) -> None:
    insert_form(db)
    insert_form(db)
    insert_email(db)
    with pytest.raises(IntegrityError, match="once"):
        db.execute(text(f"UPDATE parent_form_emails SET {change}"))  # noqa: S608


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE parent_forms SET answers_json = '[]'",
        "DELETE FROM parent_form_emails",
        "DELETE FROM parent_forms",
    ],
)
def test_rows_are_append_only(db: Session, statement: str) -> None:
    insert_form(db)
    insert_email(db)
    with pytest.raises(IntegrityError, match="append-only"):
        db.execute(text(statement))


def test_the_triggers_exist_at_head(db: Session) -> None:
    triggers = db.scalars(
        text(
            "SELECT name FROM sqlite_master WHERE type = 'trigger'"
            " AND tbl_name IN ('parent_forms', 'parent_form_emails')"
        )
    ).all()
    assert sorted(triggers) == [
        "parent_form_emails_no_delete",
        "parent_form_emails_set_once",
        "parent_forms_no_delete",
        "parent_forms_no_update",
    ]
