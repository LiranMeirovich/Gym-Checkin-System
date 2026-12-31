"""The manual check-in route of the admin JSON API, on the real admin app:
each answer, the instructor's single-entry fallback, the manager's plan,
who may do what, and what's recorded. Names and amounts are made up."""

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from argon2 import PasswordHasher
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.admin.main import app
from app.core import checkins, months, pins, punch_cards
from app.core.db import get_engine
from app.core.groups import add_group, set_group
from app.core.guest_hosts import host_of
from app.core.models import (
    CheckIn,
    CheckInCancellation,
    CheckInMethod,
    ChosenBy,
    Customer,
    HealthForm,
    OpeningHours,
    Plan,
    PlanChoice,
    Price,
    PunchCard,
    Report,
    Shift,
    StaffUser,
)
from app.core.months import Month
from app.core.permissions import Role
from app.core.staff import create_owner, create_staff_user
from tests.conftest import use_card_sales_from, use_launch_month

ORIGIN = "http://127.0.0.1:8000"
SAME_ORIGIN = {"Origin": ORIGIN, "Sec-Fetch-Site": "same-origin"}
PIN = "482913"
# Midday on 15 November 2026, UTC (14:00 in Israel).
NOW = datetime(2026, 11, 15, 12, 0, tzinfo=UTC)


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture(autouse=True)
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    clock = Clock()
    monkeypatch.setattr(checkins, "utc_now", clock)
    monkeypatch.setattr(months, "utc_now", clock)
    monkeypatch.setattr(punch_cards, "utc_now", clock)
    return clock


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
def manager(db: Session) -> StaffUser:
    staff = create_owner(db, "מנהלת", PIN)
    db.commit()
    return staff


@pytest.fixture
def instructor(db: Session, manager: StaffUser) -> StaffUser:
    staff = create_staff_user(db, "מדריך", Role.INSTRUCTOR, PIN, by=manager)
    db.commit()
    return staff


@pytest.fixture
def customer(db: Session) -> Customer:
    customer = Customer(
        first_name="Noa",
        last_name="Levi",
        phone="+972501234567",
        date_of_birth=date(1990, 5, 1),
    )
    db.add(customer)
    db.commit()
    return customer


@pytest.fixture
def valid_form(db: Session, customer: Customer) -> None:
    add_form(db, customer)


@pytest.fixture
def prices(db: Session) -> None:
    """Every price, set from before this month."""
    for plan, amount in {
        Plan.MONTHLY: 25000,
        Plan.SINGLE_ENTRY: 4000,
    }.items():
        db.add(
            Price(
                plan=plan,
                amount_agorot=amount,
                valid_from_month=Month(2026, 1),
            )
        )
    db.commit()


def add_form(db: Session, customer: Customer, *, yes: bool = False) -> None:
    db.add(
        HealthForm(
            customer_id=customer.id,
            form_version="test",
            answers_json="{}",
            needs_doctor_note=yes,
            signer_name="Noa Levi",
            signed_by_guardian=False,
            signed_on=date(2026, 3, 1),
            expires_on=date(2027, 2, 28),
            document=b"%PDF-1.7 made up",
        )
    )
    db.commit()


class Staff:
    """A logged-in browser: sends the CSRF token on every write."""

    def __init__(self, client: TestClient, member: StaffUser) -> None:
        self.client = client
        answer = client.post(
            "/api/login",
            json={"staff_id": member.id, "pin": PIN},
            headers=SAME_ORIGIN,
        )
        assert answer.status_code == 200
        self.headers = {**SAME_ORIGIN, "X-CSRF-Token": answer.json()["csrf_token"]}

    def check_in(self, customer_id: int, body: object = None, *, csrf: bool = True):
        return self.client.post(
            f"/api/customers/{customer_id}/check-in",
            json={} if body is None else body,
            headers=self.headers if csrf else SAME_ORIGIN,
        )

    def cancel(self, checkin_id: int, *, csrf: bool = True):
        return self.client.post(
            f"/api/checkins/{checkin_id}/cancel",
            headers=self.headers if csrf else SAME_ORIGIN,
        )


@pytest.fixture
def as_manager(client: TestClient, manager: StaffUser) -> Staff:
    return Staff(client, manager)


@pytest.fixture
def as_instructor(client: TestClient, instructor: StaffUser) -> Staff:
    return Staff(client, instructor)


def recorded(db: Session) -> list[CheckIn]:
    db.rollback()
    return list(db.scalars(select(CheckIn).order_by(CheckIn.id)))


def choices(db: Session) -> list[PlanChoice]:
    db.rollback()
    return list(db.scalars(select(PlanChoice).order_by(PlanChoice.id)))


def test_not_logged_in_gets_401(client: TestClient, customer: Customer) -> None:
    response = client.post(
        f"/api/customers/{customer.id}/check-in", json={}, headers=SAME_ORIGIN
    )

    assert response.status_code == 401


def test_a_check_in_needs_the_csrf_token(
    as_instructor: Staff, db: Session, customer: Customer, valid_form: None
) -> None:
    assert as_instructor.check_in(customer.id, csrf=False).status_code == 403
    assert recorded(db) == []


def test_an_unknown_customer_is_404(as_instructor: Staff) -> None:
    assert as_instructor.check_in(999).status_code == 404


def test_an_instructor_checks_in_a_customer_with_no_plan_as_single_entry(
    as_instructor: Staff,
    db: Session,
    instructor: StaffUser,
    customer: Customer,
    valid_form: None,
    prices: None,
) -> None:
    response = as_instructor.check_in(customer.id)

    assert response.status_code == 200
    assert response.json() == {
        "outcome": "checked_in",
        "checked_in_at": "2026-11-15T14:00:00+02:00",
        "plan": {
            "plan": "single_entry",
            "start_month": "2026-11",
            "end_month": "2026-11",
        },
        "punch_card": None,
    }
    [row] = recorded(db)
    assert row.method is CheckInMethod.MANUAL
    assert row.staff_user_id == instructor.id
    [choice] = choices(db)
    assert choice.staff_user_id == instructor.id


@pytest.mark.parametrize(
    ("role", "body"),
    [
        (Role.INSTRUCTOR, {"host_name": " Yossi  Cohen "}),
        (Role.OWNER, {"plan": "single_entry", "host_name": "Yossi Cohen"}),
    ],
)
def test_the_desk_records_a_guests_host(
    client: TestClient,
    db: Session,
    manager: StaffUser,
    instructor: StaffUser,
    customer: Customer,
    valid_form: None,
    prices: None,
    role: Role,
    body: dict[str, str],
) -> None:
    member = instructor if role is Role.INSTRUCTOR else manager

    response = Staff(client, member).check_in(customer.id, body)

    assert response.status_code == 200
    assert response.json()["plan"]["plan"] == "single_entry"
    [choice] = choices(db)
    assert host_of(db, choice) == "Yossi Cohen"


@pytest.mark.parametrize(
    "body",
    [
        {"plan": "monthly", "host_name": "Yossi Cohen"},
        {"plan": "punch_card", "host_name": "Yossi Cohen"},
        {"plan": "single_entry", "host_name": " "},
        {"plan": "single_entry", "host_name": "x" * 61},
    ],
)
def test_a_bad_host_at_the_desk_is_refused_and_nothing_is_recorded(
    as_manager: Staff,
    db: Session,
    customer: Customer,
    valid_form: None,
    prices: None,
    body: dict[str, str],
) -> None:
    assert as_manager.check_in(customer.id, body).status_code == 422
    assert recorded(db) == []
    assert choices(db) == []


def test_a_host_alone_doesnt_choose_a_plan_for_the_manager(
    as_manager: Staff, db: Session, customer: Customer, valid_form: None, prices: None
) -> None:
    response = as_manager.check_in(customer.id, {"host_name": "Yossi Cohen"})

    assert response.status_code == 409
    assert response.json()["error"] == "plan_required"
    assert choices(db) == []


def test_an_instructor_sending_a_plan_is_403(
    as_instructor: Staff, db: Session, customer: Customer, valid_form: None
) -> None:
    response = as_instructor.check_in(customer.id, {"plan": "monthly"})

    assert response.status_code == 403
    assert response.json() == {"error": "plan_not_allowed"}
    assert recorded(db) == []


def test_the_manager_is_asked_for_a_plan_with_the_options(
    as_manager: Staff, db: Session, customer: Customer, valid_form: None, prices: None
) -> None:
    response = as_manager.check_in(customer.id)

    assert response.status_code == 409
    body = response.json()
    assert body["error"] == "plan_required"
    assert body["month"] == "2026-11"
    assert {
        "plan": "monthly",
        "amount_agorot": 25000,
        "entries": None,
        "valid_until": None,
    } in body["options"]
    assert recorded(db) == []


def test_the_manager_checks_in_with_a_plan(
    as_manager: Staff, db: Session, customer: Customer, valid_form: None, prices: None
) -> None:
    response = as_manager.check_in(customer.id, {"plan": "monthly"})

    assert response.status_code == 200
    assert response.json()["plan"] == {
        "plan": "monthly",
        "start_month": "2026-11",
        "end_month": "2026-11",
    }
    assert [choice.plan for choice in choices(db)] == [Plan.MONTHLY]


def test_no_health_form_is_409_with_its_status(
    as_instructor: Staff, db: Session, customer: Customer, prices: None
) -> None:
    response = as_instructor.check_in(customer.id)

    assert response.status_code == 409
    assert response.json() == {
        "error": "health_form_required",
        "health_form": {
            "state": "missing",
            "valid_until": None,
            "allows_check_in": False,
            "parent_request": None,
        },
    }
    assert recorded(db) == []
    assert choices(db) == []


def test_a_form_waiting_for_a_doctors_note_checks_in(
    as_instructor: Staff, db: Session, customer: Customer, prices: None
) -> None:
    add_form(db, customer, yes=True)

    response = as_instructor.check_in(customer.id)

    assert response.status_code == 200
    assert len(recorded(db)) == 1


def test_an_unset_price_is_409(
    as_instructor: Staff, db: Session, customer: Customer, valid_form: None
) -> None:
    response = as_instructor.check_in(customer.id)

    assert response.status_code == 409
    assert response.json() == {"error": "price_not_set"}
    assert recorded(db) == []


def test_an_inactive_customer_is_409(
    as_instructor: Staff, db: Session, customer: Customer, valid_form: None
) -> None:
    customer.active = False
    db.commit()

    response = as_instructor.check_in(customer.id)

    assert response.status_code == 409
    assert response.json() == {"error": "customer_inactive"}


def test_a_second_check_in_within_ten_minutes_is_already_checked_in(
    as_instructor: Staff,
    db: Session,
    customer: Customer,
    valid_form: None,
    prices: None,
    clock: Clock,
) -> None:
    as_instructor.check_in(customer.id)
    clock.now = NOW + timedelta(minutes=4)

    response = as_instructor.check_in(customer.id)

    assert response.status_code == 200
    assert response.json()["outcome"] == "already_checked_in"
    assert response.json()["checked_in_at"] == "2026-11-15T14:00:00+02:00"
    assert len(recorded(db)) == 1


# Punch cards at the desk (decision 0042)


def card_price(db: Session) -> None:
    db.add(
        Price(
            plan=Plan.PUNCH_CARD, amount_agorot=50000, valid_from_month=Month(2026, 1)
        )
    )
    db.commit()


def test_the_manager_sells_a_punch_card_with_the_check_in(
    as_manager: Staff, db: Session, customer: Customer, valid_form: None, prices: None
) -> None:
    card_price(db)
    refused = as_manager.check_in(customer.id)
    assert refused.status_code == 409
    assert refused.json()["options"][-1] == {
        "plan": "punch_card",
        "amount_agorot": 50000,
        "entries": 15,
        "valid_until": "2027-01-31",
    }

    response = as_manager.check_in(customer.id, {"plan": "punch_card"})

    assert response.status_code == 200
    body = response.json()
    assert body["plan"] is None
    assert body["punch_card"] == {
        "entries_left": 14,
        "expires_on": "2027-02-01",
        "valid_until": "2027-01-31",
    }
    [row] = recorded(db)
    assert row.punch_card_id is not None
    assert choices(db) == []


def test_before_launch_the_desk_sells_a_card_until_the_31st(
    client: TestClient,
    manager: StaffUser,
    db: Session,
    customer: Customer,
    valid_form: None,
    prices: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The pre-launch pilot (decision 0060). Logged in only after it's set:
    # reloading the settings in dev makes a new CSRF signing key.
    use_launch_month(monkeypatch, "2027-01")
    as_manager = Staff(client, manager)
    card_price(db)
    refused = as_manager.check_in(customer.id)
    assert refused.json()["options"][-1]["valid_until"] == "2026-12-31"

    response = as_manager.check_in(customer.id, {"plan": "punch_card"})

    assert response.json()["punch_card"] == {
        "entries_left": 14,
        "expires_on": "2027-01-01",
        "valid_until": "2026-12-31",
    }


def test_an_instructor_uses_the_active_card(
    as_instructor: Staff,
    db: Session,
    customer: Customer,
    valid_form: None,
    prices: None,
) -> None:
    # The customer bought a card on their phone earlier this month.
    db.add(
        PunchCard(
            customer_id=customer.id,
            price_agorot=50000,
            bought_month=Month(2026, 11),
            expires_on=date(2027, 2, 1),
            bought_by=ChosenBy.CUSTOMER,
        )
    )
    db.commit()

    response = as_instructor.check_in(customer.id)

    assert response.status_code == 200
    assert response.json()["plan"] is None
    assert response.json()["punch_card"] == {
        "entries_left": 14,
        "expires_on": "2027-02-01",
        "valid_until": "2027-01-31",
    }
    # Not single entry: the card paid.
    assert choices(db) == []


def add_sunday_hours(db: Session) -> None:
    """Sunday 06:00-12:00 and 16:00-22:00: NOW, 14:00, is between them."""
    for shift, opens, closes in ((Shift.MORNING, 360, 720), (Shift.EVENING, 960, 1320)):
        db.add(
            OpeningHours(
                weekday=NOW.date().weekday(),
                shift=shift,
                opens_minute=opens,
                closes_minute=closes,
            )
        )
    db.commit()


def test_a_check_in_while_closed_is_409_with_the_next_opening(
    as_manager: Staff, db: Session, customer: Customer, valid_form: None, prices: None
) -> None:
    add_sunday_hours(db)

    response = as_manager.check_in(customer.id, {"plan": "single_entry"})

    assert response.status_code == 409
    assert response.json() == {
        "error": "gym_closed",
        "next_opening": "2026-11-15T16:00:00+02:00",
    }
    assert recorded(db) == []
    assert choices(db) == []


# --- Cancelling a check-in (requested change 7) ---------------------------


def desk_checkin(db: Session, customer: Customer, by: StaffUser, at: datetime) -> int:
    checkin = CheckIn(
        customer_id=customer.id,
        checked_in_at=at,
        method=CheckInMethod.MANUAL,
        staff_user_id=by.id,
    )
    db.add(checkin)
    db.commit()
    return checkin.id


def cancellations(db: Session) -> list[CheckInCancellation]:
    db.rollback()
    return list(db.scalars(select(CheckInCancellation)))


def test_cancelling_needs_a_login(
    client: TestClient, db: Session, customer: Customer, manager: StaffUser
) -> None:
    checkin_id = desk_checkin(db, customer, manager, NOW)

    response = client.post(f"/api/checkins/{checkin_id}/cancel", headers=SAME_ORIGIN)

    assert response.status_code == 401
    assert cancellations(db) == []


def test_cancelling_needs_the_csrf_token(
    as_manager: Staff, db: Session, customer: Customer, manager: StaffUser
) -> None:
    checkin_id = desk_checkin(db, customer, manager, NOW)

    assert as_manager.cancel(checkin_id, csrf=False).status_code == 403
    assert cancellations(db) == []


def test_an_instructor_may_not_cancel(
    as_instructor: Staff, db: Session, customer: Customer, instructor: StaffUser
) -> None:
    checkin_id = desk_checkin(db, customer, instructor, NOW)

    assert as_instructor.cancel(checkin_id).status_code == 403
    assert cancellations(db) == []


def test_an_unknown_check_in_is_404(as_manager: Staff) -> None:
    assert as_manager.cancel(999).status_code == 404


def test_the_manager_cancels_and_the_lists_show_it(
    as_manager: Staff, db: Session, customer: Customer, manager: StaffUser
) -> None:
    checkin_id = desk_checkin(db, customer, manager, NOW)

    response = as_manager.cancel(checkin_id)

    assert response.status_code == 200
    answer = response.json()
    assert answer["checkin"]["id"] == checkin_id
    assert answer["checkin"]["cancelled_at"] is not None
    assert answer["report_to_regenerate"] is None
    [cancellation] = cancellations(db)
    assert cancellation.staff_user_id == manager.id
    history = as_manager.client.get(f"/api/customers/{customer.id}/checkins").json()
    assert history["checkins"][0]["cancelled_at"] is not None


def test_a_second_cancel_is_409(
    as_manager: Staff, db: Session, customer: Customer, manager: StaffUser
) -> None:
    checkin_id = desk_checkin(db, customer, manager, NOW)
    as_manager.cancel(checkin_id)

    response = as_manager.cancel(checkin_id)

    assert response.status_code == 409
    assert response.json() == {"error": "already_cancelled"}


def test_an_old_check_in_is_409(
    as_manager: Staff, db: Session, customer: Customer, manager: StaffUser
) -> None:
    checkin_id = desk_checkin(db, customer, manager, NOW - timedelta(days=60))

    response = as_manager.cancel(checkin_id)

    assert response.status_code == 409
    assert response.json() == {"error": "too_old"}
    assert cancellations(db) == []


def test_a_generated_report_is_named_to_make_again(
    as_manager: Staff, db: Session, customer: Customer, manager: StaffUser
) -> None:
    db.add(Report(month=Month(2026, 10), rows_json="[]"))
    db.commit()
    # 14:00 on 31 October in Israel.
    checkin_id = desk_checkin(
        db, customer, manager, datetime(2026, 10, 31, 12, tzinfo=UTC)
    )

    answer = as_manager.cancel(checkin_id).json()

    assert answer["report_to_regenerate"] == "2026-10"


def history(staff: Staff, customer: Customer) -> dict[int, bool]:
    answer = staff.client.get(f"/api/customers/{customer.id}/checkins").json()
    return {row["id"]: row["cancellable"] for row in answer["checkins"]}


def test_the_history_says_which_check_ins_the_manager_may_cancel(
    as_manager: Staff, db: Session, customer: Customer, manager: StaffUser
) -> None:
    now = desk_checkin(db, customer, manager, NOW)
    old = desk_checkin(db, customer, manager, NOW - timedelta(days=60))
    cancelled = desk_checkin(db, customer, manager, NOW - timedelta(hours=5))
    as_manager.cancel(cancelled)

    assert history(as_manager, customer) == {now: True, old: False, cancelled: False}


def test_an_instructor_may_cancel_none(
    as_instructor: Staff, db: Session, customer: Customer, instructor: StaffUser
) -> None:
    now = desk_checkin(db, customer, instructor, NOW)

    assert history(as_instructor, customer) == {now: False}


# A special group's member


def join_group(db: Session, customer: Customer, by: StaffUser) -> None:
    """Put the customer in a group, with the groups' monthly price set."""
    set_group(db, customer, add_group(db, "Made-up group", by=by), by=by)
    db.add(
        Price(
            plan=Plan.MONTHLY,
            for_groups=True,
            amount_agorot=15000,
            valid_from_month=Month(2026, 1),
        )
    )
    db.commit()


def test_an_instructor_picks_for_a_special_groups_member(
    as_instructor: Staff,
    db: Session,
    manager: StaffUser,
    customer: Customer,
    valid_form: None,
    prices: None,
) -> None:
    join_group(db, customer, by=manager)

    asked = as_instructor.check_in(customer.id)

    assert asked.status_code == 409
    assert asked.json()["error"] == "plan_required"
    assert [(o["plan"], o["amount_agorot"]) for o in asked.json()["options"]] == [
        ("monthly", 15000),
        ("punch_card", None),
    ]
    assert recorded(db) == []

    unset = as_instructor.check_in(customer.id, {"plan": "punch_card"})
    assert (unset.status_code, unset.json()) == (409, {"error": "price_not_set"})

    picked = as_instructor.check_in(customer.id, {"plan": "monthly"})
    assert picked.status_code == 200
    assert [choice.unit_price_agorot for choice in choices(db)] == [15000]


# Punch card sales start in a set month (GYM_CARD_SALES_FROM). Staff log in
# only after it's set, as in the pilot test above.


def test_before_card_sales_start_the_desk_cant_sell_one(
    client: TestClient,
    manager: StaffUser,
    db: Session,
    customer: Customer,
    valid_form: None,
    prices: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    card_price(db)
    use_card_sales_from(monkeypatch, "2026-12")
    # The owner, who may do everything else.
    as_owner = Staff(client, manager)

    page = client.get(f"/api/customers/{customer.id}/plan").json()
    assert [o["plan"] for o in page["check_in_options"]] == ["monthly", "single_entry"]
    for body in ({}, {"plan": "punch_card"}):
        refused = as_owner.check_in(customer.id, body)
        assert refused.status_code == 409
        assert refused.json()["error"] == "plan_required"
        assert [o["plan"] for o in refused.json()["options"]] == [
            "monthly",
            "single_entry",
        ]
    assert recorded(db) == []
    assert choices(db) == []
    assert db.scalars(select(PunchCard)).all() == []


def test_once_card_sales_start_the_desk_sells_one(
    client: TestClient,
    clock: Clock,
    manager: StaffUser,
    db: Session,
    customer: Customer,
    valid_form: None,
    prices: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    card_price(db)
    use_card_sales_from(monkeypatch, "2026-12")
    # Midnight in Israel on 1 December, still November in UTC.
    clock.now = datetime(2026, 11, 30, 22, 0, tzinfo=UTC)
    as_owner = Staff(client, manager)

    offered = as_owner.check_in(customer.id)
    assert offered.json()["options"][-1]["plan"] == "punch_card"
    sold = as_owner.check_in(customer.id, {"plan": "punch_card"})

    assert sold.status_code == 200
    assert sold.json()["punch_card"]["entries_left"] == 14


def test_before_card_sales_start_an_instructor_gives_a_member_only_monthly(
    client: TestClient,
    instructor: StaffUser,
    manager: StaffUser,
    db: Session,
    customer: Customer,
    valid_form: None,
    prices: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    join_group(db, customer, by=manager)
    use_card_sales_from(monkeypatch, "2026-12")
    as_instructor = Staff(client, instructor)

    for body in ({}, {"plan": "punch_card"}):
        asked = as_instructor.check_in(customer.id, body)
        assert asked.status_code == 409
        assert [o["plan"] for o in asked.json()["options"]] == ["monthly"]
    assert recorded(db) == []

    assert as_instructor.check_in(customer.id, {"plan": "monthly"}).status_code == 200
