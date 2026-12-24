"""The gym's opening hours: when a check-in may happen (requested change 6).

The hours are two shifts a day, morning and evening, each open from one
time to another or closed:

- **Regular hours** for each weekday, Sunday to Saturday.
- **Changes for a date** (a holiday, a shorter evening), one shift at a
  time. A shift with a change on the day follows it; every other shift
  follows the regular hours. Nothing has to be reset after the date.

A check-in counts from ``EARLY_ENTRY`` before a shift opens until it
closes, in the gym's time zone (``is_open()``); outside that, phone and
desk check-ins are both refused, with the next opening shown
(``next_opening()``). **Until regular hours are entered, check-ins aren't
limited** (``hours_in_force()``): a new install, the demo data and the
tests work as before.

The dashboard's list of a day's check-ins is split into the same two
shifts (``day_shifts()``).

**The week's hours as a picture:** staff upload one in the admin app
(``save_picture()``); a new upload replaces the old one. The phone shows
it on the "closed" screen and from a link on its pages. It's kept in the
database, so it's encrypted and backed up with everything else, and it's
always a clean JPEG (checked and re-encoded as doctor's notes are).

The hours are entered by a server command (``app/opening_hours.py``), not
a screen; its changes come through ``set_regular()``, ``set_date()`` and
``clear_date()``, which check the hours make sense and write to the
activity log. A shift never runs past midnight.

Every function works inside the caller's transaction and never commits.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from sqlalchemy import delete, exists, select
from sqlalchemy.orm import Session

from app.core.activity_log import Action, Target, record
from app.core.clock import to_local, utc_now
from app.core.config import get_settings
from app.core.doctor_notes import check_note_image
from app.core.models import (
    OpeningHours,
    OpeningHoursChange,
    OpeningHoursPicture,
    Shift,
    StaffUser,
)
from app.core.models.opening_hours import MINUTES_IN_A_DAY

# How early a check-in counts before a shift opens.
EARLY_ENTRY = timedelta(minutes=15)
# How far ahead next_opening() looks.
LOOK_AHEAD_DAYS = 14
# The shifts in the order they happen in a day.
SHIFTS = (Shift.MORNING, Shift.EVENING)
# Weekday names, by Python's date.weekday() (0 is Monday): what the command
# takes and the activity log shows.
WEEKDAYS = (
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
)
# How a closed shift reads in the log and the command's answers.
CLOSED = "closed"

_HOURS = re.compile(r"(\d{1,2}):(\d{2})-(\d{1,2}):(\d{2})")


class InvalidHoursError(ValueError):
    """Hours that make no sense: a time that doesn't exist, closing before
    opening, the morning ending after the evening starts, or a date that
    has passed. Nothing was changed. The message says which."""


@dataclass(frozen=True)
class Hours:
    """One shift's hours, in minutes after midnight."""

    opens: int
    closes: int

    def __post_init__(self) -> None:
        if not 0 <= self.opens < self.closes <= MINUTES_IN_A_DAY:
            raise InvalidHoursError(
                f"{self} doesn't make sense: a shift opens before it closes,"
                " within one day"
            )

    @classmethod
    def parse(cls, text: str) -> "Hours":
        """``"06:00-12:00"`` as hours; ``24:00`` is the end of the day."""
        match = _HOURS.fullmatch(text.strip())
        if match is None:
            raise InvalidHoursError(f"{text!r} isn't hours like 06:00-12:00")
        oh, om, ch, cm = (int(part) for part in match.groups())
        if om > 59 or cm > 59 or oh > 23 or ch > 24 or (ch == 24 and cm):
            raise InvalidHoursError(f"{text!r} has a time that doesn't exist")
        return cls(oh * 60 + om, ch * 60 + cm)

    def __str__(self) -> str:
        return f"{_clock(self.opens)}-{_clock(self.closes)}"


# A day's hours: each shift's, or None when it's closed.
DayHours = dict[Shift, Hours | None]


def weekday_number(name: str) -> int:
    """A weekday's number (Python's: 0 is Monday) from its English name."""
    try:
        return WEEKDAYS.index(name.strip().lower())
    except ValueError:
        raise InvalidHoursError(
            f"{name!r} isn't a weekday (one of: {', '.join(WEEKDAYS)})"
        ) from None


def hours_in_force(db: Session) -> bool:
    """Whether any regular hours have been entered. Until they are,
    check-ins aren't limited."""
    return db.scalar(select(exists().select_from(OpeningHours))) is True


def regular_hours(db: Session) -> dict[int, DayHours]:
    """Every weekday's regular hours, by Python's weekday number."""
    week: dict[int, DayHours] = {
        day: dict.fromkeys(SHIFTS) for day in range(len(WEEKDAYS))
    }
    for row in db.scalars(select(OpeningHours)):
        week[row.weekday][row.shift] = Hours(row.opens_minute, row.closes_minute)
    return week


def changes_from(db: Session, day: date) -> dict[date, dict[Shift, Hours | None]]:
    """The changes saved for ``day`` and later, by date, each with only the
    shifts it changes (None: closed that day)."""
    changes: dict[date, dict[Shift, Hours | None]] = {}
    for row in db.scalars(
        select(OpeningHoursChange)
        .where(OpeningHoursChange.day >= day)
        .order_by(OpeningHoursChange.day)
    ):
        changes.setdefault(row.day, {})[row.shift] = _change_hours(row)
    return changes


def hours_on(db: Session, day: date) -> DayHours:
    """The hours on ``day``: each shift's change for the date if it has
    one, else its regular hours."""
    hours = regular_hours(db)[day.weekday()]
    for row in db.scalars(
        select(OpeningHoursChange).where(OpeningHoursChange.day == day)
    ):
        hours[row.shift] = _change_hours(row)
    return hours


def is_open(db: Session, now: datetime) -> bool:
    """Whether a check-in at ``now`` counts: from ``EARLY_ENTRY`` before a
    shift opens until it closes, on the gym's local day. Always true until
    regular hours are entered."""
    if not hours_in_force(db):
        return True
    local_now = to_local(now)
    for hours in hours_on(db, local_now.date()).values():
        if hours is None:
            continue
        opens = _at(local_now.date(), hours.opens) - EARLY_ENTRY
        if opens <= local_now < _at(local_now.date(), hours.closes):
            return True
    return False


def next_opening(db: Session, now: datetime) -> datetime | None:
    """When the next shift opens after ``now`` (its opening time, in the
    gym's time zone), looking ``LOOK_AHEAD_DAYS`` ahead; None if nothing
    opens in that time, or before regular hours are entered."""
    if not hours_in_force(db):
        return None
    local_now = to_local(now)
    for offset in range(LOOK_AHEAD_DAYS + 1):
        day = local_now.date() + timedelta(days=offset)
        day_hours = hours_on(db, day)
        for shift in SHIFTS:
            hours = day_hours[shift]
            if hours is None:
                continue
            opens = _at(day, hours.opens)
            if opens - EARLY_ENTRY > local_now:
                return opens
    return None


@dataclass(frozen=True)
class DayShifts:
    """A day with both shifts, and the moment its check-ins start counting
    as the evening's."""

    evening_from: datetime

    def of(self, moment: datetime) -> Shift:
        """The shift a check-in at ``moment`` belongs to. Everything before
        the evening's start is the morning's, the hours between the shifts
        included."""
        return Shift.EVENING if moment >= self.evening_from else Shift.MORNING

    def to_show(self, now: datetime) -> Shift:
        """The shift the day's list opens on: the current one today, the
        morning on an earlier day."""
        if to_local(now).date() != self.evening_from.date():
            return Shift.MORNING
        return self.of(now)


def day_shifts(db: Session, day: date) -> DayShifts | None:
    """How ``day``'s check-ins split into morning and evening: the evening
    starts ``EARLY_ENTRY`` before its shift opens, when its first check-ins
    are let in. None when there's nothing to split: no regular hours
    entered, or a shift is closed that day.

    An earlier day is split by its date's changes and today's regular
    hours; past regular hours aren't kept."""
    if not hours_in_force(db):
        return None
    hours = hours_on(db, day)
    evening = hours[Shift.EVENING]
    if hours[Shift.MORNING] is None or evening is None:
        return None
    return DayShifts(evening_from=_at(day, evening.opens) - EARLY_ENTRY)


def set_regular(
    db: Session,
    weekday: int,
    shifts: Mapping[Shift, Hours | None],
    *,
    by: StaffUser,
) -> None:
    """Set ``weekday``'s regular hours for the shifts in ``shifts`` (None
    closes one); a shift not in it keeps its hours. Logged by ``by``.

    Raises ``InvalidHoursError`` if the morning would end after the evening
    starts; nothing is changed then. Hours the weekday already has change
    nothing and aren't logged."""
    current = regular_hours(db)[weekday]
    new = {**current, **shifts}
    _check_order(new)
    if new == current:
        return
    for shift, hours in shifts.items():
        row = db.get(OpeningHours, (weekday, shift))
        if hours is None:
            if row is not None:
                db.delete(row)
        elif row is None:
            db.add(
                OpeningHours(
                    weekday=weekday,
                    shift=shift,
                    opens_minute=hours.opens,
                    closes_minute=hours.closes,
                )
            )
        else:
            row.opens_minute, row.closes_minute = hours.opens, hours.closes
    db.flush()
    record(
        db,
        by,
        Action.OPENING_HOURS_SET_REGULAR,
        Target.OPENING_HOURS,
        before={"weekday": WEEKDAYS[weekday], **_day_log(current)},
        after={"weekday": WEEKDAYS[weekday], **_day_log(new)},
    )


def set_date(
    db: Session,
    day: date,
    shifts: Mapping[Shift, Hours | None],
    *,
    today: date,
    by: StaffUser,
) -> None:
    """Change the hours on ``day`` for the shifts in ``shifts`` (None
    closes one that day); a shift not in it keeps any change it already
    has, or its regular hours. Logged by ``by``.

    Raises ``InvalidHoursError`` for a date before ``today``, or if the
    morning would end after the evening starts that day; nothing is
    changed then. A change the date already has isn't logged again."""
    if day < today:
        raise InvalidHoursError(f"{day.isoformat()} has passed")
    if not shifts:
        raise InvalidHoursError("name at least one shift to change")
    before = changes_from(db, day).get(day, {})
    _check_order({**hours_on(db, day), **shifts})
    if {**before, **shifts} == before:
        return
    for shift, hours in shifts.items():
        row = db.get(OpeningHoursChange, (day, shift))
        if row is None:
            row = OpeningHoursChange(day=day, shift=shift)
            db.add(row)
        row.opens_minute = None if hours is None else hours.opens
        row.closes_minute = None if hours is None else hours.closes
    db.flush()
    record(
        db,
        by,
        Action.OPENING_HOURS_SET_DATE,
        Target.OPENING_HOURS,
        before={"day": day.isoformat(), **_change_log(before)},
        after={"day": day.isoformat(), **_change_log({**before, **shifts})},
    )


def clear_date(db: Session, day: date, *, today: date, by: StaffUser) -> bool:
    """Remove every change saved for ``day``, so its regular hours apply.
    Logged by ``by``; returns False (and logs nothing) if it had none.

    Raises ``InvalidHoursError`` for a date before ``today``."""
    if day < today:
        raise InvalidHoursError(f"{day.isoformat()} has passed")
    before = changes_from(db, day).get(day, {})
    if not before:
        return False
    db.execute(delete(OpeningHoursChange).where(OpeningHoursChange.day == day))
    record(
        db,
        by,
        Action.OPENING_HOURS_CLEAR_DATE,
        Target.OPENING_HOURS,
        before={"day": day.isoformat(), **_change_log(before)},
        after={"day": day.isoformat(), **_change_log({})},
    )
    return True


# The picture's only row (the table allows no other).
_PICTURE_ID = 1


def picture_uploaded_at(db: Session) -> datetime | None:
    """When the current picture was uploaded, or None if there isn't one."""
    return db.scalar(
        select(OpeningHoursPicture.uploaded_at).where(
            OpeningHoursPicture.id == _PICTURE_ID
        )
    )


def picture(db: Session) -> bytes | None:
    """The current picture (a JPEG), or None if there isn't one."""
    return db.scalar(
        select(OpeningHoursPicture.image).where(OpeningHoursPicture.id == _PICTURE_ID)
    )


def check_picture(upload: bytes) -> bytes:
    """An uploaded JPEG or PNG as a clean JPEG: upright, shrunk if huge,
    nothing but the pixels. Raises ``InvalidNoteImageError`` (from
    ``app.core.doctor_notes``) for anything else. Needs no database, so a
    route calls it before taking the write lock."""
    return check_note_image(upload).data


def save_picture(db: Session, jpeg: bytes, *, by: StaffUser) -> datetime:
    """Make ``jpeg`` (from ``check_picture()``) the week's picture,
    replacing any earlier one, and log it by ``by``. Returns when it was
    uploaded."""
    row = db.get(OpeningHoursPicture, _PICTURE_ID)
    had_one = row is not None
    if row is None:
        row = OpeningHoursPicture(id=_PICTURE_ID)
        db.add(row)
    row.image = jpeg
    row.staff_user_id = by.id
    row.uploaded_at = utc_now()
    db.flush()
    record(
        db,
        by,
        Action.OPENING_HOURS_UPLOAD_PICTURE,
        Target.OPENING_HOURS,
        before={"picture": had_one},
        after={"picture": True},
    )
    return row.uploaded_at


def describe(hours: Hours | None) -> str:
    """A shift's hours as the log and the command show them."""
    return CLOSED if hours is None else str(hours)


def _check_order(day: DayHours) -> None:
    morning, evening = day.get(Shift.MORNING), day.get(Shift.EVENING)
    if morning is not None and evening is not None and morning.closes > evening.opens:
        raise InvalidHoursError(
            f"the morning ({morning}) ends after the evening ({evening}) starts"
        )


def _change_hours(row: OpeningHoursChange) -> Hours | None:
    if row.opens_minute is None or row.closes_minute is None:
        return None
    return Hours(row.opens_minute, row.closes_minute)


def _day_log(day: Mapping[Shift, Hours | None]) -> dict[str, str]:
    return {shift.value: describe(day.get(shift)) for shift in SHIFTS}


def _change_log(changes: Mapping[Shift, Hours | None]) -> dict[str, str | None]:
    """A date's changes for the log: a shift without one is None (its
    regular hours)."""
    return {
        shift.value: describe(changes[shift]) if shift in changes else None
        for shift in SHIFTS
    }


def _at(day: date, minute: int) -> datetime:
    """``minute`` after midnight on the local ``day``, in the gym's time
    zone. Adding to an aware time works on the wall clock, so a
    daylight-saving day still opens at its written hour."""
    midnight = datetime.combine(day, time(), tzinfo=get_settings().tz)
    return midnight + timedelta(minutes=minute)


def _clock(minute: int) -> str:
    return f"{minute // 60:02d}:{minute % 60:02d}"
