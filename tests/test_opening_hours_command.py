"""The opening hours server command (requested change 6). Names and hours
are made up. 2027-01-03 is a Sunday."""

import json
from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest
from argon2 import PasswordHasher
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import opening_hours as command
from app.core import pins, staff
from app.core.activity_log import Action
from app.core.db import get_engine
from app.core.models import ActivityLogEntry, Shift, StaffUser
from app.core.opening_hours import Hours, hours_on

TODAY = date(2027, 1, 3)


@pytest.fixture(autouse=True)
def fast_hashing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        pins, "_hasher", PasswordHasher(time_cost=1, memory_cost=1024, parallelism=1)
    )


@pytest.fixture(autouse=True)
def fixed_today(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(command, "local_today", lambda: TODAY)


@pytest.fixture
def db(migrated_db: Path) -> Iterator[Session]:
    with Session(get_engine(), expire_on_commit=False) as session:
        yield session


@pytest.fixture
def owner(db: Session) -> StaffUser:
    owner = staff.create_owner(db, "Noa", "482913")
    db.commit()
    return owner


def entries(db: Session) -> list[ActivityLogEntry]:
    db.expire_all()
    return list(
        db.scalars(
            select(ActivityLogEntry)
            .where(ActivityLogEntry.action.like("opening_hours.%"))
            .order_by(ActivityLogEntry.id)
        )
    )


def refused(argv: list[str], capsys: pytest.CaptureFixture[str]) -> str:
    with pytest.raises(SystemExit) as stopped:
        command.main(argv)
    return str(stopped.value.code)


@pytest.mark.usefixtures("owner")
def test_regular_hours_are_saved_and_shown(
    db: Session, capsys: pytest.CaptureFixture[str]
) -> None:
    command.main(
        ["regular", "Sunday", "--morning", "06:00-12:00", "--evening", "closed"]
    )

    out = capsys.readouterr().out
    assert "Regular hours for sunday saved." in out
    assert "sunday     morning 06:00-12:00, evening closed" in out
    assert hours_on(db, TODAY) == {
        Shift.MORNING: Hours.parse("06:00-12:00"),
        Shift.EVENING: None,
    }


def test_changes_are_logged_as_the_owner(db: Session, owner: StaffUser) -> None:
    command.main(["regular", "sunday", "--morning", "06:00-12:00"])
    command.main(["date", "2027-01-05", "--evening", "16:00-19:00"])
    command.main(["clear-date", "2027-01-05"])

    logged = entries(db)
    assert [entry.action for entry in logged] == [
        Action.OPENING_HOURS_SET_REGULAR,
        Action.OPENING_HOURS_SET_DATE,
        Action.OPENING_HOURS_CLEAR_DATE,
    ]
    assert {entry.staff_user_id for entry in logged} == {owner.id}
    assert json.loads(logged[1].after_json) == {
        "day": "2027-01-05",
        "morning": None,
        "evening": "16:00-19:00",
    }


@pytest.mark.usefixtures("owner")
def test_show_lists_the_week_and_the_changes_ahead(
    capsys: pytest.CaptureFixture[str],
) -> None:
    command.main(["show"])
    out = capsys.readouterr().out
    assert "No regular hours yet: check-ins aren't limited." in out
    assert "No changes from today." in out

    command.main(["regular", "friday", "--morning", "07:00-13:00"])
    command.main(["date", "2027-01-08", "--morning", "closed"])
    capsys.readouterr()
    command.main(["show"])

    out = capsys.readouterr().out
    assert out.index("sunday") < out.index("saturday")
    assert "friday     morning 07:00-13:00, evening closed" in out
    assert "2027-01-08 (friday): morning closed, evening regular" in out
    assert "aren't limited" not in out


@pytest.mark.usefixtures("owner")
@pytest.mark.parametrize(
    ("argv", "says"),
    [
        (["regular", "funday", "--morning", "closed"], "isn't a weekday"),
        (["regular", "sunday"], "name a shift"),
        (["regular", "sunday", "--morning", "12:00-06:00"], "doesn't make sense"),
        (["regular", "sunday", "--morning", "noon"], "isn't hours"),
        (["date", "2027-13-01", "--morning", "closed"], "isn't a date"),
        (["date", "2027-01-02", "--morning", "closed"], "has passed"),
        (
            [
                "date",
                "2027-01-05",
                "--morning",
                "06:00-17:00",
                "--evening",
                "16:00-22:00",
            ],
            "ends after the evening",
        ),
    ],
)
def test_a_change_that_makes_no_sense_changes_nothing(
    db: Session, argv: list[str], says: str, capsys: pytest.CaptureFixture[str]
) -> None:
    message = refused(argv, capsys)

    assert says in message
    assert "Nothing was changed" in message
    assert entries(db) == []


@pytest.mark.usefixtures("owner")
def test_clearing_a_date_without_changes_says_so(
    db: Session, capsys: pytest.CaptureFixture[str]
) -> None:
    command.main(["clear-date", "2027-01-05"])

    assert "had no changes" in capsys.readouterr().out
    assert entries(db) == []


def test_changes_need_an_owner(
    migrated_db: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    message = refused(["regular", "sunday", "--morning", "closed"], capsys)

    assert "no owner yet" in message


def test_show_works_before_first_run_setup(
    migrated_db: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    command.main(["show"])

    assert "Regular hours:" in capsys.readouterr().out
