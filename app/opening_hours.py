"""Enter the gym's opening hours from the server (requested change 6).

    uv run python -m app.opening_hours show
    uv run python -m app.opening_hours regular sunday --morning 06:00-12:00 --evening 16:00-22:00
    uv run python -m app.opening_hours regular saturday --morning closed
    uv run python -m app.opening_hours date 2027-04-12 --evening 16:00-19:00
    uv run python -m app.opening_hours clear-date 2027-04-12

(In Docker: ``docker compose exec admin python -m app.opening_hours ...``.)

- ``show``: the regular week and the changes from today on.
- ``regular <weekday>``: a weekday's regular hours. Each shift named is
  set to hours (``06:00-12:00``) or ``closed``; a shift not named keeps
  its hours.
- ``date <YYYY-MM-DD>``: the hours for one date (a holiday, a shorter
  evening), for the shifts named; the others keep their hours. After the
  date the regular hours apply again by themselves.
- ``clear-date <YYYY-MM-DD>``: removes a date's changes.

A check-in counts from 15 minutes before a shift opens until it closes.
Until regular hours are entered for some weekday, check-ins aren't
limited; once they are, a weekday without them is closed, so enter the
whole week.

Hours that make no sense are refused and nothing changes. Every change is
one short transaction, written to the activity log as done by the owner
(as the owner's PIN reset is): the apps may keep running.
"""

import argparse
import sys
from collections.abc import Sequence
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import opening_hours as hours
from app.core.clock import local_today
from app.core.db import IMMEDIATE, get_engine
from app.core.models import Shift, StaffUser
from app.core.opening_hours import CLOSED, Hours, InvalidHoursError
from app.core.permissions import Role
from app.core.startup import DatabaseNotReadyError, check_database_is_current

# The order show lists the week in: the gym's week starts on Sunday.
_WEEK_ORDER = (
    "sunday",
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
)


class NoOwnerError(RuntimeError):
    """The database has no owner yet (first-run setup hasn't been done)."""


def run(argv: Sequence[str]) -> list[str]:
    """Do what ``argv`` asks, in one transaction, and return the lines to
    print. Raises ``InvalidHoursError`` (or ``NoOwnerError`` before
    first-run setup) for a change; nothing is changed then."""
    args = _parser().parse_args(argv)
    engine = get_engine()
    if args.command != "show":
        # A change takes the write lock at once, as a request does.
        engine = engine.execution_options(**{IMMEDIATE: True})
    with Session(engine) as db, db.begin():
        today = local_today()
        if args.command == "show":
            return _show(db, today)
        owner = _owner(db)
        if args.command == "regular":
            weekday = hours.weekday_number(args.weekday)
            hours.set_regular(db, weekday, _shifts(args), by=owner)
            return [
                f"Regular hours for {hours.WEEKDAYS[weekday]} saved.",
                *_show(db, today),
            ]
        day = _date(args.day)
        if args.command == "date":
            hours.set_date(db, day, _shifts(args), today=today, by=owner)
            return [f"Hours for {day.isoformat()} saved.", *_show(db, today)]
        if hours.clear_date(db, day, today=today, by=owner):
            return [
                f"The changes for {day.isoformat()} are removed.",
                *_show(db, today),
            ]
        return [f"{day.isoformat()} had no changes. Nothing was changed."]


def main(argv: Sequence[str] | None = None) -> None:
    try:
        check_database_is_current()
    except DatabaseNotReadyError as error:
        raise SystemExit(f"Not changed: {error}.") from error
    try:
        lines = run(sys.argv[1:] if argv is None else argv)
    except (InvalidHoursError, NoOwnerError) as error:
        raise SystemExit(f"Not changed: {error}. Nothing was changed.") from error
    print("\n".join(lines))


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.opening_hours",
        description="The gym's opening hours: when a check-in counts.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("show", help="the regular week and the changes ahead")
    regular = commands.add_parser("regular", help="set a weekday's regular hours")
    regular.add_argument("weekday", help="sunday, monday, ... saturday")
    date_ = commands.add_parser("date", help="set the hours for one date")
    date_.add_argument("day", help="the date, YYYY-MM-DD")
    for sub in (regular, date_):
        for shift in Shift:
            sub.add_argument(
                f"--{shift.value}",
                metavar="HH:MM-HH:MM|closed",
                help=f"the {shift.value} shift's hours, or closed",
            )
    clear = commands.add_parser("clear-date", help="remove a date's changes")
    clear.add_argument("day", help="the date, YYYY-MM-DD")
    return parser


def _shifts(args: argparse.Namespace) -> dict[Shift, Hours | None]:
    """The shifts named on the command line: hours, or None for closed."""
    shifts: dict[Shift, Hours | None] = {}
    for shift in Shift:
        text = getattr(args, shift.value)
        if text is None:
            continue
        shifts[shift] = None if text.strip().lower() == CLOSED else Hours.parse(text)
    if not shifts:
        raise InvalidHoursError("name a shift: --morning and/or --evening")
    return shifts


def _date(text: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise InvalidHoursError(f"{text!r} isn't a date like 2027-04-12") from None


def _owner(db: Session) -> StaffUser:
    owner = db.scalars(
        select(StaffUser).where(StaffUser.role == Role.OWNER)
    ).one_or_none()
    if owner is None:
        raise NoOwnerError(
            "there is no owner yet: first-run setup in the admin app makes one"
        )
    return owner


def _show(db: Session, today: date) -> list[str]:
    lines = ["Regular hours:"]
    week = hours.regular_hours(db)
    for name in _WEEK_ORDER:
        day = week[hours.weekday_number(name)]
        lines.append(f"  {name:<10} {_day(day)}")
    if not hours.hours_in_force(db):
        lines.append("No regular hours yet: check-ins aren't limited.")
    changes = hours.changes_from(db, today)
    if changes:
        lines.append("Changes from today:")
        for day, shifts in changes.items():
            parts = [
                f"{shift.value} "
                + (hours.describe(shifts[shift]) if shift in shifts else "regular")
                for shift in hours.SHIFTS
            ]
            weekday = hours.WEEKDAYS[day.weekday()]
            lines.append(f"  {day.isoformat()} ({weekday}): {', '.join(parts)}")
    else:
        lines.append("No changes from today.")
    return lines


def _day(day: dict[Shift, Hours | None]) -> str:
    return ", ".join(
        f"{shift.value} {hours.describe(day[shift])}" for shift in hours.SHIFTS
    )


if __name__ == "__main__":
    main()
