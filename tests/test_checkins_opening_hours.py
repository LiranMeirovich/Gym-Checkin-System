"""Check-ins and the opening hours (requested change 6): outside them,
phone and desk check-ins are refused with the next opening, before any
other check, and nothing is recorded or logged. The hours themselves are
tested in test_opening_hours.py. Names and numbers are made up."""

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import checkins, months
from app.core.checkins import (
    GymClosedError,
    Outcome,
    check_in_by_phone,
    check_in_manually,
)
from app.core.db import get_engine
from app.core.models import (
    ActivityLogEntry,
    CheckIn,
    Customer,
    DeviceSession,
    HealthForm,
    OpeningHours,
    Plan,
    Price,
    Shift,
    StaffUser,
)
from app.core.months import Month
from app.core.permissions import Role

FAKE_HASH = "$argon2id$v=19$m=65536,t=3,p=4$fake"
FAKE_PDF = b"%PDF-1.4 made up"
ISRAEL = ZoneInfo("Asia/Jerusalem")
# Sunday 15 November 2026, 14:00 in Israel: between the shifts.
BETWEEN_SHIFTS = datetime(2026, 11, 15, 12, 0, tzinfo=UTC)
EVENING_OPENS = datetime(2026, 11, 15, 16, 0, tzinfo=ISRAEL)


class Clock:
    def __init__(self) -> None:
        self.now = BETWEEN_SHIFTS

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture(autouse=True)
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    clock = Clock()
    monkeypatch.setattr(checkins, "utc_now", clock)
    monkeypatch.setattr(months, "utc_now", clock)
    return clock


@pytest.fixture
def db(migrated_db: Path) -> Iterator[Session]:
    with Session(get_engine()) as session:
        yield session


@pytest.fixture
def hours(db: Session) -> None:
    """Sunday 06:00-12:00 and 16:00-22:00."""
    sunday = date(2026, 11, 15).weekday()
    db.add(
        OpeningHours(
            weekday=sunday, shift=Shift.MORNING, opens_minute=360, closes_minute=720
        )
    )
    db.add(
        OpeningHours(
            weekday=sunday, shift=Shift.EVENING, opens_minute=960, closes_minute=1320
        )
    )
    db.flush()


@pytest.fixture
def customer(db: Session) -> Customer:
    customer = Customer(
        first_name="Noa",
        last_name="Levi",
        phone="+972501234567",
        date_of_birth=date(1990, 5, 1),
    )
    db.add(customer)
    db.flush()
    return customer


@pytest.fixture
def phone(db: Session, customer: Customer) -> DeviceSession:
    device = DeviceSession(
        customer_id=customer.id,
        token_hash="a" * 64,
        created_at=BETWEEN_SHIFTS - timedelta(days=30),
        last_seen_at=BETWEEN_SHIFTS - timedelta(days=30),
    )
    db.add(device)
    db.flush()
    return device


@pytest.fixture
def valid_form(db: Session, customer: Customer) -> None:
    db.add(
        HealthForm(
            customer_id=customer.id,
            form_version="test",
            answers_json="{}",
            needs_doctor_note=False,
            signer_name="Noa Levi",
            signed_by_guardian=False,
            signed_on=date(2026, 3, 1),
            expires_on=date(2026, 12, 31),
            document=FAKE_PDF,
        )
    )
    db.flush()


@pytest.fixture
def single_entry_price(db: Session) -> None:
    db.add(
        Price(
            plan=Plan.SINGLE_ENTRY, amount_agorot=4000, valid_from_month=Month(2026, 1)
        )
    )
    db.flush()


@pytest.fixture
def instructor(db: Session) -> StaffUser:
    member = StaffUser(display_name="Dana", role=Role.INSTRUCTOR, pin_hash=FAKE_HASH)
    db.add(member)
    db.flush()
    return member


def nothing_recorded(db: Session) -> bool:
    return (
        db.scalar(select(CheckIn)) is None
        and db.scalar(select(ActivityLogEntry)) is None
    )


@pytest.mark.usefixtures("hours", "valid_form")
def test_a_phone_check_in_while_closed_is_refused_with_the_next_opening(
    db: Session, phone: DeviceSession
) -> None:
    with pytest.raises(GymClosedError) as refused:
        check_in_by_phone(db, phone, Plan.SINGLE_ENTRY)

    assert refused.value.next_opening == EVENING_OPENS
    assert nothing_recorded(db)
    # The phone doesn't count as used.
    assert phone.last_seen_at == BETWEEN_SHIFTS - timedelta(days=30)


@pytest.mark.usefixtures("hours", "valid_form", "single_entry_price")
def test_a_desk_check_in_while_closed_is_refused_with_no_override(
    db: Session, customer: Customer, instructor: StaffUser
) -> None:
    with pytest.raises(GymClosedError):
        check_in_manually(db, customer, by=instructor)

    assert nothing_recorded(db)


@pytest.mark.usefixtures("hours")
def test_closed_comes_before_the_health_form(db: Session, phone: DeviceSession) -> None:
    # No form: still "closed", not the form.
    with pytest.raises(GymClosedError):
        check_in_by_phone(db, phone)


@pytest.mark.usefixtures("hours", "valid_form", "single_entry_price")
def test_15_minutes_before_opening_checks_in(
    db: Session, phone: DeviceSession, clock: Clock
) -> None:
    clock.now = EVENING_OPENS.astimezone(UTC) - timedelta(minutes=15)

    result = check_in_by_phone(db, phone, Plan.SINGLE_ENTRY)

    assert result.outcome is Outcome.CHECKED_IN


@pytest.mark.usefixtures("valid_form", "single_entry_price")
def test_without_opening_hours_any_time_checks_in(
    db: Session, phone: DeviceSession, clock: Clock
) -> None:
    clock.now = datetime(2026, 11, 15, 1, 0, tzinfo=UTC)  # 03:00 in Israel

    result = check_in_by_phone(db, phone, Plan.SINGLE_ENTRY)

    assert result.outcome is Outcome.CHECKED_IN
