"""Opening hours (requested change 6): when a check-in counts, the next
opening, and the command's changes with their checks and log entries.
Names and hours are made up.

Times are Israel time (UTC+2 in winter, UTC+3 in summer). 2027-01-03 is
a Sunday.
"""

import json
from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import opening_hours as hours_module
from app.core.activity_log import Action
from app.core.db import get_engine
from app.core.models import ActivityLogEntry, Shift, StaffUser
from app.core.opening_hours import (
    Hours,
    InvalidHoursError,
    clear_date,
    day_shifts,
    hours_in_force,
    hours_on,
    is_open,
    next_opening,
    set_date,
    set_regular,
    weekday_number,
)
from app.core.permissions import Role

FAKE_HASH = "$argon2id$v=19$m=65536,t=3,p=4$fake"
ISRAEL = ZoneInfo("Asia/Jerusalem")
SUNDAY = date(2027, 1, 3)
MORNING = Hours.parse("06:00-12:00")
EVENING = Hours.parse("16:00-22:00")


def at(day: date, clock: str) -> datetime:
    """``clock`` ("HH:MM") on ``day``, Israel time, as UTC."""
    hour, minute = (int(part) for part in clock.split(":"))
    local = datetime(day.year, day.month, day.day, hour, minute, tzinfo=ISRAEL)
    return local.astimezone(UTC)


@pytest.fixture
def db(migrated_db: Path) -> Iterator[Session]:
    with Session(get_engine()) as session:
        yield session


@pytest.fixture
def owner(db: Session) -> StaffUser:
    owner = StaffUser(display_name="Noa", role=Role.OWNER, pin_hash=FAKE_HASH)
    db.add(owner)
    db.flush()
    return owner


@pytest.fixture
def week(db: Session, owner: StaffUser) -> None:
    """Sunday to Friday 06:00-12:00 and 16:00-22:00; Friday evening and
    Saturday closed, Saturday evening 18:00-21:00."""
    for name in ("sunday", "monday", "tuesday", "wednesday", "thursday"):
        set_regular(
            db,
            weekday_number(name),
            {Shift.MORNING: MORNING, Shift.EVENING: EVENING},
            by=owner,
        )
    set_regular(db, weekday_number("friday"), {Shift.MORNING: MORNING}, by=owner)
    set_regular(
        db,
        weekday_number("saturday"),
        {Shift.EVENING: Hours.parse("18:00-21:00")},
        by=owner,
    )


def logs(db: Session, action: Action) -> list[ActivityLogEntry]:
    return list(
        db.scalars(
            select(ActivityLogEntry)
            .where(ActivityLogEntry.action == action)
            .order_by(ActivityLogEntry.id)
        )
    )


# Parsing


@pytest.mark.parametrize(
    ("text", "opens", "closes"),
    [
        ("06:00-12:00", 360, 720),
        ("6:30-9:15", 390, 555),
        (" 20:00-24:00 ", 1200, 1440),
    ],
)
def test_hours_are_read_from_text(text: str, opens: int, closes: int) -> None:
    assert Hours.parse(text) == Hours(opens, closes)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "06:00",
        "6-12",
        "06:00-25:00",
        "06:60-12:00",
        "24:00-24:00",
        "12:00-06:00",
        "10:00-10:00",
        "20:00-24:30",
    ],
)
def test_hours_that_make_no_sense_are_refused(text: str) -> None:
    with pytest.raises(InvalidHoursError):
        Hours.parse(text)


def test_hours_read_back_as_text() -> None:
    assert str(Hours.parse("6:05-24:00")) == "06:05-24:00"


def test_weekdays_are_named_in_english() -> None:
    assert weekday_number("Sunday") == SUNDAY.weekday()
    with pytest.raises(InvalidHoursError):
        weekday_number("funday")


# Open or closed


def test_without_regular_hours_a_check_in_always_counts(db: Session) -> None:
    assert not hours_in_force(db)
    assert is_open(db, at(SUNDAY, "03:00"))
    assert next_opening(db, at(SUNDAY, "03:00")) is None


@pytest.mark.usefixtures("week")
@pytest.mark.parametrize(
    ("clock", "open_"),
    [
        ("05:44", False),
        ("05:45", True),  # 15 minutes early counts
        ("06:00", True),
        ("11:59", True),
        ("12:00", False),  # closed at closing time
        ("15:45", True),
        ("21:59", True),
        ("22:00", False),
        ("23:30", False),
    ],
)
def test_a_check_in_counts_from_15_minutes_before_opening_until_closing(
    db: Session, clock: str, open_: bool
) -> None:
    assert is_open(db, at(SUNDAY, clock)) is open_


@pytest.mark.usefixtures("week")
def test_a_closed_shift_refuses_check_ins(db: Session) -> None:
    friday, saturday = date(2027, 1, 8), date(2027, 1, 9)
    assert not is_open(db, at(friday, "17:00"))
    assert not is_open(db, at(saturday, "08:00"))
    assert is_open(db, at(saturday, "19:00"))


@pytest.mark.usefixtures("week")
def test_the_local_day_decides_not_utc(db: Session) -> None:
    # 04:00 UTC on Sunday is 06:00 in Israel, when the morning opens;
    # 03:00 UTC is 05:00 there, before the 15 minutes early.
    assert is_open(db, datetime(2027, 1, 3, 4, 0, tzinfo=UTC))
    assert not is_open(db, datetime(2027, 1, 3, 3, 0, tzinfo=UTC))


@pytest.mark.usefixtures("week")
def test_summer_time_keeps_the_written_hours(db: Session) -> None:
    summer_sunday = date(2027, 6, 6)
    assert is_open(db, at(summer_sunday, "06:00"))
    assert not is_open(db, at(summer_sunday, "05:30"))


@pytest.mark.usefixtures("week")
def test_a_change_for_the_date_comes_before_the_regular_hours(
    db: Session, owner: StaffUser
) -> None:
    set_date(
        db,
        SUNDAY,
        {Shift.MORNING: None, Shift.EVENING: Hours.parse("16:00-19:00")},
        today=SUNDAY,
        by=owner,
    )

    assert not is_open(db, at(SUNDAY, "08:00"))
    assert is_open(db, at(SUNDAY, "18:00"))
    assert not is_open(db, at(SUNDAY, "20:00"))
    # The next Sunday is regular again by itself.
    assert is_open(db, at(date(2027, 1, 10), "08:00"))


@pytest.mark.usefixtures("week")
def test_a_change_to_one_shift_leaves_the_other_regular(
    db: Session, owner: StaffUser
) -> None:
    set_date(db, SUNDAY, {Shift.EVENING: None}, today=SUNDAY, by=owner)

    assert hours_on(db, SUNDAY) == {Shift.MORNING: MORNING, Shift.EVENING: None}


@pytest.mark.usefixtures("week")
def test_a_change_may_open_a_regularly_closed_shift(
    db: Session, owner: StaffUser
) -> None:
    saturday = date(2027, 1, 9)
    set_date(
        db,
        saturday,
        {Shift.MORNING: Hours.parse("08:00-11:00")},
        today=SUNDAY,
        by=owner,
    )

    assert is_open(db, at(saturday, "09:00"))


# Next opening


@pytest.mark.usefixtures("week")
@pytest.mark.parametrize(
    ("when", "opens"),
    [
        (at(SUNDAY, "03:00"), datetime(2027, 1, 3, 6, 0, tzinfo=ISRAEL)),
        (at(SUNDAY, "13:00"), datetime(2027, 1, 3, 16, 0, tzinfo=ISRAEL)),
        (at(SUNDAY, "23:00"), datetime(2027, 1, 4, 6, 0, tzinfo=ISRAEL)),
        # Friday afternoon: Saturday's only shift is the evening.
        (at(date(2027, 1, 8), "13:00"), datetime(2027, 1, 9, 18, 0, tzinfo=ISRAEL)),
    ],
)
def test_the_next_opening_is_the_next_shift(
    db: Session, when: datetime, opens: datetime
) -> None:
    assert next_opening(db, when) == opens


@pytest.mark.usefixtures("week")
def test_the_next_opening_follows_a_change(db: Session, owner: StaffUser) -> None:
    monday = date(2027, 1, 4)
    set_date(db, monday, {Shift.MORNING: None}, today=SUNDAY, by=owner)

    assert next_opening(db, at(SUNDAY, "23:00")) == datetime(
        2027, 1, 4, 16, 0, tzinfo=ISRAEL
    )


def test_no_next_opening_when_nothing_opens_ahead(
    db: Session, owner: StaffUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    set_regular(db, weekday_number("sunday"), {Shift.MORNING: MORNING}, by=owner)
    monkeypatch.setattr(hours_module, "LOOK_AHEAD_DAYS", 3)

    assert next_opening(db, at(date(2027, 1, 4), "08:00")) is None


# The command's changes


def test_regular_hours_are_logged_with_before_and_after(
    db: Session, owner: StaffUser
) -> None:
    sunday = weekday_number("sunday")
    set_regular(db, sunday, {Shift.MORNING: MORNING}, by=owner)
    set_regular(db, sunday, {Shift.MORNING: None, Shift.EVENING: EVENING}, by=owner)

    first, second = logs(db, Action.OPENING_HOURS_SET_REGULAR)
    assert first.staff_user_id == owner.id
    assert json.loads(first.before_json) == {
        "weekday": "sunday",
        "morning": "closed",
        "evening": "closed",
    }
    assert json.loads(first.after_json) == {
        "weekday": "sunday",
        "morning": "06:00-12:00",
        "evening": "closed",
    }
    assert json.loads(second.after_json) == {
        "weekday": "sunday",
        "morning": "closed",
        "evening": "16:00-22:00",
    }
    assert hours_on(db, SUNDAY) == {Shift.MORNING: None, Shift.EVENING: EVENING}


def test_a_shift_not_named_keeps_its_regular_hours(
    db: Session, owner: StaffUser
) -> None:
    sunday = weekday_number("sunday")
    set_regular(db, sunday, {Shift.MORNING: MORNING, Shift.EVENING: EVENING}, by=owner)
    set_regular(db, sunday, {Shift.EVENING: Hours.parse("17:00-21:00")}, by=owner)

    assert hours_on(db, SUNDAY)[Shift.MORNING] == MORNING


def test_the_morning_may_not_end_after_the_evening_starts(
    db: Session, owner: StaffUser
) -> None:
    sunday = weekday_number("sunday")
    set_regular(db, sunday, {Shift.EVENING: EVENING}, by=owner)

    with pytest.raises(InvalidHoursError, match="morning"):
        set_regular(db, sunday, {Shift.MORNING: Hours.parse("06:00-17:00")}, by=owner)
    assert hours_on(db, SUNDAY)[Shift.MORNING] is None
    assert len(logs(db, Action.OPENING_HOURS_SET_REGULAR)) == 1


@pytest.mark.usefixtures("week")
def test_a_date_change_is_checked_against_the_days_other_shift(
    db: Session, owner: StaffUser
) -> None:
    with pytest.raises(InvalidHoursError):
        set_date(
            db,
            SUNDAY,
            {Shift.EVENING: Hours.parse("11:00-20:00")},
            today=SUNDAY,
            by=owner,
        )


@pytest.mark.usefixtures("week")
def test_a_date_that_has_passed_cant_be_changed(db: Session, owner: StaffUser) -> None:
    with pytest.raises(InvalidHoursError, match="passed"):
        set_date(db, SUNDAY, {Shift.MORNING: None}, today=date(2027, 1, 4), by=owner)
    with pytest.raises(InvalidHoursError, match="passed"):
        clear_date(db, SUNDAY, today=date(2027, 1, 4), by=owner)


@pytest.mark.usefixtures("week")
def test_a_date_change_needs_a_shift(db: Session, owner: StaffUser) -> None:
    with pytest.raises(InvalidHoursError):
        set_date(db, SUNDAY, {}, today=SUNDAY, by=owner)


@pytest.mark.usefixtures("week")
def test_a_date_change_is_logged_and_updated_in_place(
    db: Session, owner: StaffUser
) -> None:
    set_date(db, SUNDAY, {Shift.EVENING: None}, today=SUNDAY, by=owner)
    set_date(
        db, SUNDAY, {Shift.EVENING: Hours.parse("16:00-19:00")}, today=SUNDAY, by=owner
    )

    first, second = logs(db, Action.OPENING_HOURS_SET_DATE)
    assert json.loads(first.before_json) == {
        "day": "2027-01-03",
        "morning": None,
        "evening": None,
    }
    assert json.loads(first.after_json) == {
        "day": "2027-01-03",
        "morning": None,
        "evening": "closed",
    }
    assert json.loads(second.before_json) == json.loads(first.after_json)
    assert json.loads(second.after_json) == {
        "day": "2027-01-03",
        "morning": None,
        "evening": "16:00-19:00",
    }


@pytest.mark.usefixtures("week")
def test_clearing_a_date_brings_back_its_regular_hours(
    db: Session, owner: StaffUser
) -> None:
    set_date(db, SUNDAY, {Shift.MORNING: None}, today=SUNDAY, by=owner)

    assert clear_date(db, SUNDAY, today=SUNDAY, by=owner)
    assert hours_on(db, SUNDAY) == {Shift.MORNING: MORNING, Shift.EVENING: EVENING}
    (entry,) = logs(db, Action.OPENING_HOURS_CLEAR_DATE)
    assert json.loads(entry.before_json) == {
        "day": "2027-01-03",
        "morning": "closed",
        "evening": None,
    }
    assert json.loads(entry.after_json) == {
        "day": "2027-01-03",
        "morning": None,
        "evening": None,
    }


@pytest.mark.usefixtures("week")
def test_clearing_a_date_without_changes_does_nothing(
    db: Session, owner: StaffUser
) -> None:
    assert not clear_date(db, SUNDAY, today=SUNDAY, by=owner)
    assert logs(db, Action.OPENING_HOURS_CLEAR_DATE) == []


# ── A day's check-ins, split into morning and evening ───────────────────


def split(db: Session, day: date, clock: str) -> Shift:
    shifts = day_shifts(db, day)
    assert shifts is not None
    return shifts.of(at(day, clock))


@pytest.mark.usefixtures("week")
@pytest.mark.parametrize(
    ("clock", "shift"),
    [
        ("00:00", Shift.MORNING),
        ("06:00", Shift.MORNING),
        # Between the shifts still counts as the morning.
        ("13:30", Shift.MORNING),
        ("15:44", Shift.MORNING),
        # The first check-ins the evening lets in.
        ("15:45", Shift.EVENING),
        ("16:00", Shift.EVENING),
        ("23:59", Shift.EVENING),
    ],
)
def test_the_evening_starts_15_minutes_before_it_opens(
    db: Session, clock: str, shift: Shift
) -> None:
    assert split(db, SUNDAY, clock) is shift


@pytest.mark.usefixtures("week")
def test_the_split_keeps_the_written_hours_in_summer_time(db: Session) -> None:
    summer_sunday = date(2027, 7, 4)

    assert split(db, summer_sunday, "15:44") is Shift.MORNING
    assert split(db, summer_sunday, "15:45") is Shift.EVENING


@pytest.mark.usefixtures("week")
def test_a_change_for_the_date_moves_the_split(db: Session, owner: StaffUser) -> None:
    set_date(
        db,
        SUNDAY,
        {Shift.EVENING: Hours.parse("18:00-20:00")},
        today=SUNDAY,
        by=owner,
    )

    assert split(db, SUNDAY, "17:44") is Shift.MORNING
    assert split(db, SUNDAY, "17:45") is Shift.EVENING
    assert split(db, date(2027, 1, 10), "15:45") is Shift.EVENING


@pytest.mark.usefixtures("week")
def test_a_day_without_both_shifts_isnt_split(db: Session, owner: StaffUser) -> None:
    friday, saturday, monday = date(2027, 1, 8), date(2027, 1, 9), date(2027, 1, 4)
    for closed in ({Shift.EVENING: None}, {Shift.MORNING: None}):
        set_date(db, SUNDAY, closed, today=SUNDAY, by=owner)
        assert day_shifts(db, SUNDAY) is None

    assert day_shifts(db, friday) is None  # the morning only
    assert day_shifts(db, saturday) is None  # the evening only
    assert day_shifts(db, monday) is not None


def test_without_regular_hours_no_day_is_split(db: Session, owner: StaffUser) -> None:
    assert day_shifts(db, SUNDAY) is None

    # Even with both shifts entered for the date: hours aren't in force yet.
    set_date(
        db,
        SUNDAY,
        {Shift.MORNING: MORNING, Shift.EVENING: EVENING},
        today=SUNDAY,
        by=owner,
    )
    assert day_shifts(db, SUNDAY) is None


@pytest.mark.usefixtures("week")
@pytest.mark.parametrize(
    ("now", "shown"),
    [
        (at(SUNDAY, "15:44"), Shift.MORNING),
        (at(SUNDAY, "15:45"), Shift.EVENING),
        # The next day, Sunday is an earlier day: it opens on the morning.
        (at(date(2027, 1, 4), "00:00"), Shift.MORNING),
        (at(date(2027, 1, 4), "20:00"), Shift.MORNING),
    ],
)
def test_today_opens_on_the_current_shift_and_an_earlier_day_on_the_morning(
    db: Session, now: datetime, shown: Shift
) -> None:
    shifts = day_shifts(db, SUNDAY)
    assert shifts is not None

    assert shifts.to_show(now) is shown
