"""The opening hours tables: the checks the database itself enforces.
Names are made up."""

from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.db import get_engine
from app.core.models import (
    OpeningHours,
    OpeningHoursChange,
    OpeningHoursPicture,
    Shift,
    StaffUser,
)
from app.core.permissions import Role

FAKE_HASH = "$argon2id$v=19$m=65536,t=3,p=4$fake"
# The opening bytes of a JPEG; the table checks no more than that.
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 16
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16


@pytest.fixture
def db(migrated_db: Path) -> Iterator[Session]:
    with Session(get_engine()) as session:
        yield session


@pytest.fixture
def staff(db: Session) -> StaffUser:
    staff = StaffUser(display_name="Dana", role=Role.MANAGER, pin_hash=FAKE_HASH)
    db.add(staff)
    db.commit()
    return staff


def test_regular_hours_are_saved(db: Session) -> None:
    db.add(
        OpeningHours(
            weekday=6, shift=Shift.MORNING, opens_minute=360, closes_minute=720
        )
    )
    db.commit()

    row = db.get(OpeningHours, (6, Shift.MORNING))
    assert row is not None
    assert (row.opens_minute, row.closes_minute) == (360, 720)


@pytest.mark.parametrize(
    ("weekday", "opens", "closes"),
    [
        (7, 360, 720),  # no such weekday
        (-1, 360, 720),
        (0, 720, 720),  # closes when it opens
        (0, 720, 360),  # closes before it opens
        (0, -1, 360),
        (0, 1200, 1441),  # past midnight
    ],
)
def test_the_database_refuses_regular_hours_that_make_no_sense(
    db: Session, weekday: int, opens: int, closes: int
) -> None:
    db.add(
        OpeningHours(
            weekday=weekday,
            shift=Shift.EVENING,
            opens_minute=opens,
            closes_minute=closes,
        )
    )
    with pytest.raises(IntegrityError):
        db.commit()


def test_one_row_per_weekday_and_shift(db: Session) -> None:
    db.add(
        OpeningHours(
            weekday=1, shift=Shift.MORNING, opens_minute=360, closes_minute=720
        )
    )
    db.commit()
    with pytest.raises(IntegrityError):
        db.execute(
            text(
                "INSERT INTO opening_hours (weekday, shift, opens_minute, closes_minute)"
                " VALUES (1, 'morning', 400, 700)"
            )
        )


def test_the_database_refuses_an_unknown_shift(db: Session) -> None:
    with pytest.raises(IntegrityError):
        db.execute(
            text(
                "INSERT INTO opening_hours (weekday, shift, opens_minute, closes_minute)"
                " VALUES (1, 'night', 0, 60)"
            )
        )


def test_a_change_may_close_a_shift_or_set_its_times(db: Session) -> None:
    day = date(2027, 4, 12)
    db.add(OpeningHoursChange(day=day, shift=Shift.MORNING))
    db.add(
        OpeningHoursChange(
            day=day, shift=Shift.EVENING, opens_minute=960, closes_minute=1140
        )
    )
    db.commit()

    closed = db.get(OpeningHoursChange, (day, Shift.MORNING))
    assert closed is not None
    assert closed.opens_minute is None


@pytest.mark.parametrize(
    ("opens", "closes"), [(960, None), (None, 1140), (1140, 960), (960, 1500)]
)
def test_the_database_refuses_a_change_that_makes_no_sense(
    db: Session, opens: int | None, closes: int | None
) -> None:
    db.add(
        OpeningHoursChange(
            day=date(2027, 4, 12),
            shift=Shift.EVENING,
            opens_minute=opens,
            closes_minute=closes,
        )
    )
    with pytest.raises(IntegrityError):
        db.commit()


def test_one_picture_at_most(db: Session, staff: StaffUser) -> None:
    db.add(OpeningHoursPicture(id=1, image=JPEG, staff_user_id=staff.id))
    db.commit()
    db.add(OpeningHoursPicture(id=2, image=JPEG, staff_user_id=staff.id))
    with pytest.raises(IntegrityError):
        db.commit()


@pytest.mark.parametrize("image", [PNG, b"", b"not an image"])
def test_the_picture_is_always_a_jpeg(
    db: Session, staff: StaffUser, image: bytes
) -> None:
    db.add(OpeningHoursPicture(id=1, image=image, staff_user_id=staff.id))
    with pytest.raises(IntegrityError):
        db.commit()
