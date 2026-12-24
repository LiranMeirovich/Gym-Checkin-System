"""The dashboard's list routes on the real admin app: today's check-ins,
health forms waiting for the manager's review or expiring, and the newest
customers.
Who may read them and what each answer holds; the rules behind each list
are tested in ``test_dashboard_lists``. Names and numbers are made up."""

from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from argon2 import PasswordHasher
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.admin.api import checkins as checkins_routes
from app.admin.main import app
from app.core import clock, pins
from app.core.db import get_engine
from app.core.models import (
    CheckIn,
    CheckInCancellation,
    CheckInMethod,
    Customer,
    HealthForm,
    OpeningHours,
    Shift,
    StaffUser,
)
from app.core.permissions import Role
from app.core.staff import create_owner, create_staff_user

ORIGIN = "http://127.0.0.1:8000"
SAME_ORIGIN = {"Origin": ORIGIN, "Sec-Fetch-Site": "same-origin"}
PIN = "482913"
# Midday on 15 November 2026, UTC (14:00 in Israel, UTC+2).
NOW = datetime(2026, 11, 15, 12, 0, tzinfo=UTC)
TODAY = date(2026, 11, 15)
# Israel's 15 November starts at 22:00 UTC on the 14th.
DAY_START = datetime(2026, 11, 14, 22, 0, tzinfo=UTC)

LISTS = [
    "/api/checkins/today",
    "/api/health-forms/needing-note",
    "/api/health-forms/expiring",
    "/api/customers/latest",
]
# The forms waiting for review are the manager's (decision 0041).
INSTRUCTOR_LISTS = [path for path in LISTS if path != "/api/health-forms/needing-note"]


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    # "Today" for every list comes from clock.local_today().
    monkeypatch.setattr(clock, "utc_now", lambda: NOW)


@pytest.fixture(autouse=True)
def fast_hashing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        pins, "_hasher", PasswordHasher(time_cost=1, memory_cost=1024, parallelism=1)
    )


@pytest.fixture
def client(migrated_db: Path) -> Iterator[TestClient]:
    with TestClient(app, base_url=ORIGIN, follow_redirects=False) as client:
        yield client


@pytest.fixture
def db(client: TestClient) -> Iterator[Session]:
    with Session(get_engine(), expire_on_commit=False) as session:
        yield session


@pytest.fixture
def instructor(db: Session) -> StaffUser:
    manager = create_owner(db, "מנהלת", PIN)
    staff = create_staff_user(db, "מדריך", Role.INSTRUCTOR, PIN, by=manager)
    db.commit()
    return staff


def log_in(client: TestClient, member: StaffUser) -> TestClient:
    answer = client.post(
        "/api/login",
        json={"staff_id": member.id, "pin": PIN},
        headers=SAME_ORIGIN,
    )
    assert answer.status_code == 200
    return client


@pytest.fixture
def as_instructor(client: TestClient, instructor: StaffUser) -> TestClient:
    return log_in(client, instructor)


_numbers = iter(range(1_000_000))


def add_customer(
    db: Session,
    first_name: str,
    *,
    created_at: datetime = DAY_START - timedelta(days=100),
) -> Customer:
    customer = Customer(
        first_name=first_name,
        last_name="Levi",
        phone=f"+97250{next(_numbers):07d}",
        date_of_birth=date(1990, 5, 1),
        created_at=created_at,
    )
    db.add(customer)
    db.commit()
    return customer


def add_form(
    db: Session,
    customer: Customer,
    *,
    signed_on: date,
    expires_on: date,
    needs_doctor_note: bool = False,
) -> None:
    db.add(
        HealthForm(
            customer_id=customer.id,
            form_version="test",
            answers_json="{}",
            needs_doctor_note=needs_doctor_note,
            signer_name="Noa Levi",
            signed_by_guardian=False,
            signed_on=signed_on,
            expires_on=expires_on,
            document=b"%PDF-1.7 made up",
        )
    )
    db.commit()


def add_check_in(db: Session, customer: Customer, at: datetime, by: StaffUser) -> None:
    db.add(
        CheckIn(
            customer_id=customer.id,
            checked_in_at=at,
            method=CheckInMethod.MANUAL,
            staff_user_id=by.id,
        )
    )
    db.commit()


@pytest.mark.parametrize("path", LISTS)
def test_not_logged_in_gets_401(client: TestClient, path: str) -> None:
    answer = client.get(path)

    assert answer.status_code == 401


@pytest.mark.parametrize("path", INSTRUCTOR_LISTS)
def test_an_instructor_may_read_every_other_list(
    as_instructor: TestClient, path: str
) -> None:
    answer = as_instructor.get(path)

    assert answer.status_code == 200


def test_an_instructor_cant_read_the_forms_to_review(
    as_instructor: TestClient,
) -> None:
    assert as_instructor.get("/api/health-forms/needing-note").status_code == 403


def test_todays_check_ins_newest_first_with_who(
    db: Session, instructor: StaffUser, as_instructor: TestClient
) -> None:
    noa = add_customer(db, "Noa")
    dan = add_customer(db, "Dan")
    add_check_in(db, noa, DAY_START - timedelta(minutes=1), instructor)  # yesterday
    add_check_in(db, noa, DAY_START + timedelta(hours=8), instructor)
    add_check_in(db, dan, DAY_START + timedelta(hours=10), instructor)

    answer = as_instructor.get("/api/checkins/today").json()

    assert [
        (row["customer"]["first_name"], row["checked_in_at"])
        for row in answer["checkins"]
    ] == [
        ("Dan", "2026-11-15T10:00:00+02:00"),
        ("Noa", "2026-11-15T08:00:00+02:00"),
    ]
    assert answer["checkins"][0]["customer"] == {
        "id": dan.id,
        "first_name": "Dan",
        "last_name": "Levi",
    }
    assert answer["checkins"][0]["method"] == "manual"
    # The gym's day, so the screen never asks the PC's clock.
    assert answer["day"] == "2026-11-15"


# ── An earlier day's check-ins (owner and managers) ─────────────────────


@pytest.fixture
def as_manager(
    db: Session, client: TestClient, instructor: StaffUser
) -> Callable[[Role], TestClient]:
    """Logs in as the owner or as another manager."""

    def log_in_as(role: Role) -> TestClient:
        owner = db.scalars(select(StaffUser).where(StaffUser.role == Role.OWNER)).one()
        if role is Role.OWNER:
            return log_in(client, owner)
        manager = create_staff_user(db, "מנהל נוסף", role, PIN, by=owner)
        db.commit()
        return log_in(client, manager)

    return log_in_as


@pytest.mark.parametrize("role", [Role.OWNER, Role.MANAGER])
def test_an_earlier_days_check_ins(
    db: Session,
    instructor: StaffUser,
    as_manager: Callable[[Role], TestClient],
    role: Role,
) -> None:
    noa, dan = add_customer(db, "Noa"), add_customer(db, "Dan")
    yesterday = DAY_START - timedelta(days=1)
    add_check_in(db, noa, yesterday - timedelta(minutes=1), instructor)
    add_check_in(db, noa, yesterday, instructor)
    add_check_in(db, dan, DAY_START - timedelta(minutes=1), instructor)
    add_check_in(db, noa, DAY_START, instructor)

    answer = as_manager(role).get("/api/checkins", params={"day": "2026-11-14"})

    assert answer.status_code == 200
    assert answer.json()["day"] == "2026-11-14"
    assert [
        (row["customer"]["first_name"], row["checked_in_at"])
        for row in answer.json()["checkins"]
    ] == [
        ("Dan", "2026-11-14T23:59:00+02:00"),
        ("Noa", "2026-11-14T00:00:00+02:00"),
    ]


def test_a_cancelled_check_in_stays_in_its_day_marked(
    db: Session, instructor: StaffUser, as_manager: Callable[[Role], TestClient]
) -> None:
    add_check_in(
        db, add_customer(db, "Noa"), DAY_START - timedelta(hours=5), instructor
    )
    checkin = db.scalars(select(CheckIn)).one()
    db.add(CheckInCancellation(checkin=checkin, staff_user_id=instructor.id))
    db.commit()

    answer = as_manager(Role.OWNER).get("/api/checkins", params={"day": "2026-11-14"})

    (row,) = answer.json()["checkins"]
    assert row["cancelled_at"] is not None


def test_today_by_date_is_the_same_list(
    db: Session, instructor: StaffUser, as_manager: Callable[[Role], TestClient]
) -> None:
    add_check_in(db, add_customer(db, "Noa"), DAY_START, instructor)
    client = as_manager(Role.OWNER)

    by_date = client.get("/api/checkins", params={"day": "2026-11-15"}).json()

    assert len(by_date["checkins"]) == 1
    assert by_date == client.get("/api/checkins/today").json()


# ── The day split into morning and evening ──────────────────────────────


def add_hours(db: Session, day: date, *shifts: Shift) -> None:
    """``day``'s weekday: the morning 06:00-12:00, the evening 16:00-22:00."""
    minutes = {Shift.MORNING: (360, 720), Shift.EVENING: (960, 1320)}
    for shift in shifts:
        opens, closes = minutes[shift]
        db.add(
            OpeningHours(
                weekday=day.weekday(),
                shift=shift,
                opens_minute=opens,
                closes_minute=closes,
            )
        )
    db.commit()


def test_every_role_gets_todays_check_ins_by_shift(
    db: Session,
    instructor: StaffUser,
    as_instructor: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    add_hours(db, TODAY, Shift.MORNING, Shift.EVENING)
    noa, dan = add_customer(db, "Noa"), add_customer(db, "Dan")
    evening = DAY_START + timedelta(hours=15, minutes=45)
    add_check_in(db, noa, evening - timedelta(minutes=1), instructor)
    add_check_in(db, dan, evening, instructor)

    def answer_at(now: datetime) -> tuple[str, dict[str, str]]:
        monkeypatch.setattr(checkins_routes, "utc_now", lambda: now)
        answer = as_instructor.get("/api/checkins/today").json()
        return answer["current_shift"], {
            row["customer"]["first_name"]: row["shift"] for row in answer["checkins"]
        }

    by_shift = {"Noa": "morning", "Dan": "evening"}
    assert answer_at(evening - timedelta(minutes=1)) == ("morning", by_shift)
    assert answer_at(evening) == ("evening", by_shift)


def test_an_earlier_day_is_split_and_opens_on_the_morning(
    db: Session, instructor: StaffUser, as_manager: Callable[[Role], TestClient]
) -> None:
    yesterday = TODAY - timedelta(days=1)
    add_hours(db, yesterday, Shift.MORNING, Shift.EVENING)
    add_check_in(
        db, add_customer(db, "Noa"), DAY_START - timedelta(hours=5), instructor
    )

    answer = as_manager(Role.MANAGER).get("/api/checkins", params={"day": yesterday})

    assert answer.json()["current_shift"] == "morning"
    assert [row["shift"] for row in answer.json()["checkins"]] == ["evening"]


@pytest.mark.parametrize("shifts", [(), (Shift.MORNING,), (Shift.EVENING,)])
def test_a_day_without_both_shifts_isnt_split(
    db: Session,
    instructor: StaffUser,
    as_instructor: TestClient,
    shifts: tuple[Shift, ...],
) -> None:
    add_hours(db, TODAY, *shifts)
    add_check_in(db, add_customer(db, "Noa"), DAY_START, instructor)

    answer = as_instructor.get("/api/checkins/today").json()

    assert answer["current_shift"] is None
    assert [row["shift"] for row in answer["checkins"]] == [None]


@pytest.mark.parametrize(
    "day", ["2026-11-16", "1999-12-31", "0001-01-01", "9999-12-31"]
)
def test_a_day_that_cant_have_check_ins_is_refused(
    as_manager: Callable[[Role], TestClient], day: str
) -> None:
    answer = as_manager(Role.OWNER).get("/api/checkins", params={"day": day})

    assert answer.status_code == 400
    assert answer.json() == {"error": "invalid_day"}


@pytest.mark.parametrize("day", ["2026-11-14", "2026-11-15"])
def test_an_instructor_cant_ask_for_a_day(as_instructor: TestClient, day: str) -> None:
    answer = as_instructor.get("/api/checkins", params={"day": day})

    assert answer.status_code == 403


def test_forms_to_review_and_expiring(
    db: Session, client: TestClient, instructor: StaffUser
) -> None:
    waiting = add_customer(db, "Noa")
    add_form(
        db,
        waiting,
        signed_on=date(2026, 11, 1),
        expires_on=date(2027, 10, 31),
        needs_doctor_note=True,
    )
    ending = add_customer(db, "Dan")
    add_form(db, ending, signed_on=date(2025, 12, 10), expires_on=date(2026, 12, 9))
    fine = add_customer(db, "Maya")
    add_form(db, fine, signed_on=date(2026, 6, 1), expires_on=date(2027, 5, 31))

    owner = db.scalars(select(StaffUser).where(StaffUser.role == Role.OWNER)).one()
    log_in(client, owner)
    needing = client.get("/api/health-forms/needing-note").json()
    expiring = client.get("/api/health-forms/expiring").json()

    assert needing == {
        "forms": [
            {
                "customer": {
                    "id": waiting.id,
                    "first_name": "Noa",
                    "last_name": "Levi",
                },
                "signed_on": "2026-11-01",
                "valid_until": "2027-10-31",
            }
        ]
    }
    assert expiring == {
        "forms": [
            {
                "customer": {"id": ending.id, "first_name": "Dan", "last_name": "Levi"},
                "signed_on": "2025-12-10",
                "valid_until": "2026-12-09",
            }
        ]
    }


def test_latest_customers_newest_first(db: Session, as_instructor: TestClient) -> None:
    older = add_customer(db, "Noa", created_at=DAY_START - timedelta(days=2))
    newer = add_customer(db, "Dan", created_at=DAY_START + timedelta(hours=9))

    answer = as_instructor.get("/api/customers/latest")

    # "latest" is its own route, not a customer id (that would be a 422).
    assert answer.status_code == 200
    customers = answer.json()["customers"]
    assert [row["id"] for row in customers] == [newer.id, older.id]
    assert customers[0] == {
        "id": newer.id,
        "first_name": "Dan",
        "last_name": "Levi",
        "phone": newer.phone,
        "active": True,
        "created_at": "2026-11-15T09:00:00+02:00",
    }
