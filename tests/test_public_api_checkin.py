"""The public app's check-in route: each answer, choosing a plan with the
check-in, and refreshing the gym_device cookie. The rules themselves are
tested in test_checkins.py. Names, numbers and amounts are made up."""

from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import checkins, health_forms, months, phone_links, punch_cards
from app.core.db import get_engine
from app.core.groups import add_group, set_group
from app.core.guest_hosts import host_of
from app.core.health_forms import expires_on
from app.core.models import (
    CheckIn,
    ChosenBy,
    Customer,
    DeviceSession,
    HealthForm,
    OpeningHours,
    Plan,
    PlanChoice,
    Price,
    PunchCard,
    Shift,
    StaffUser,
)
from app.core.months import Month
from app.core.permissions import Role
from app.core.phone_links import issue_link_code
from app.core.staff_sessions import hash_token
from app.public.device import DEVICE_COOKIE
from app.public.main import app as public_app
from tests.conftest import (
    THROUGH_THE_TUNNEL,
    use_card_sales_from,
    use_launch_month,
)

FAKE_PIN_HASH = "$argon2id$v=19$m=65536,t=3,p=4$fake"
ORIGIN = "https://checkin.example.com"
SAME_ORIGIN = {"Origin": ORIGIN, "Sec-Fetch-Site": "same-origin"}
# Long before any month the tests run in.
EARLY_MONTH = Month(2020, 1)
FAKE_PDF = b"%PDF-1.4 made up"
# Midday on 15 November 2026, UTC (14:00 in Israel): far from any day or
# month boundary, so a slow run can't cross one.
NOW = datetime(2026, 11, 15, 12, 0, tzinfo=UTC)
TODAY = date(2026, 11, 15)
THIS_MONTH = Month(2026, 11)


@pytest.fixture(autouse=True)
def fixed_now(monkeypatch: pytest.MonkeyPatch) -> None:
    for module in (checkins, health_forms, months, phone_links, punch_cards):
        monkeypatch.setattr(module, "utc_now", lambda: NOW)


@pytest.fixture
def db(migrated_db: Path) -> Iterator[Session]:
    with Session(get_engine(), expire_on_commit=False) as session:
        yield session


@pytest.fixture
def client(db: Session) -> Iterator[TestClient]:
    with TestClient(public_app, **THROUGH_THE_TUNNEL) as client:
        yield client


@pytest.fixture
def customer(db: Session) -> Customer:
    customer = Customer(
        first_name="Noa",
        last_name="Levi",
        phone="+972501234567",
        date_of_birth=date(1995, 5, 17),
    )
    db.add(customer)
    db.commit()
    return customer


@pytest.fixture
def linked(client: TestClient, db: Session, customer: Customer) -> TestClient:
    """The client, as a phone linked to ``customer``."""
    staff = StaffUser(display_name="Dana", role=Role.INSTRUCTOR, pin_hash=FAKE_PIN_HASH)
    db.add(staff)
    db.commit()
    code = issue_link_code(db, customer, by=staff).code
    db.commit()
    response = client.post(
        "/api/link",
        json={"phone": "0501234567", "code": code},
        headers=SAME_ORIGIN,
    )
    assert response.status_code == 200
    return client


@pytest.fixture
def valid_form(db: Session, customer: Customer) -> None:
    add_form(db, customer)


@pytest.fixture
def prices(db: Session) -> None:
    amounts = {Plan.MONTHLY: 25000, Plan.SINGLE_ENTRY: 4000}
    for plan, amount in amounts.items():
        db.add(Price(plan=plan, amount_agorot=amount, valid_from_month=EARLY_MONTH))
    db.commit()


def add_form(db: Session, customer: Customer, *, needs_doctor_note: bool = False):
    today = TODAY
    db.add(
        HealthForm(
            customer_id=customer.id,
            form_version="test",
            answers_json="{}",
            needs_doctor_note=needs_doctor_note,
            signer_name="Noa Levi",
            signed_by_guardian=False,
            signed_on=today,
            expires_on=expires_on(today),
            document=FAKE_PDF,
        )
    )
    db.commit()


def add_monthly(db: Session, customer: Customer) -> None:
    month = THIS_MONTH
    db.add(
        PlanChoice(
            customer_id=customer.id,
            plan=Plan.MONTHLY,
            start_month=month,
            end_month=month,
            unit_price_agorot=25000,
            chosen_by=ChosenBy.CUSTOMER,
        )
    )
    db.commit()


def check_in(client: TestClient, plan: str | None = None):
    body = {} if plan is None else {"plan": plan}
    return client.post("/api/check-in", json=body, headers=SAME_ORIGIN)


def visits(db: Session) -> list[CheckIn]:
    return list(db.scalars(select(CheckIn)))


def test_a_covered_month_checks_in(
    linked: TestClient, db: Session, customer: Customer, valid_form: None
) -> None:
    add_monthly(db, customer)

    response = check_in(linked)

    assert response.status_code == 200
    answer = response.json()
    assert answer["outcome"] == "checked_in"
    month = "2026-11"
    assert answer["plan"] == {
        "plan": "monthly",
        "start_month": month,
        "end_month": month,
    }
    assert answer["punch_card"] is None
    [visit] = visits(db)
    assert visit.customer_id == customer.id
    assert visit.method == "phone"


def test_a_check_in_refreshes_the_device_cookie(
    linked: TestClient, db: Session, customer: Customer, valid_form: None
) -> None:
    add_monthly(db, customer)
    token = linked.cookies[DEVICE_COOKIE]

    response = check_in(linked)

    cookie = response.headers["set-cookie"]
    assert cookie.startswith(f"{DEVICE_COOKIE}={token};")
    flags = {part.strip().lower() for part in cookie.split(";")[1:]}
    assert {"httponly", "secure", "samesite=lax", "path=/"} <= flags
    assert "max-age=31536000" in flags
    # The same session, still the one in use.
    device = db.scalar(
        select(DeviceSession).where(DeviceSession.token_hash == hash_token(token))
    )
    assert device is not None and device.revoked_at is None


def test_a_second_check_in_is_already_checked_in(
    linked: TestClient, db: Session, customer: Customer, valid_form: None
) -> None:
    add_monthly(db, customer)
    first = check_in(linked).json()

    again = check_in(linked)

    assert again.status_code == 200
    assert again.json()["outcome"] == "already_checked_in"
    assert again.json()["checked_in_at"] == first["checked_in_at"]
    assert len(visits(db)) == 1


def test_an_unlinked_phone_is_not_linked(client: TestClient, db: Session) -> None:
    response = check_in(client)

    assert response.status_code == 401
    assert response.json() == {"detail": "not_linked"}
    assert visits(db) == []


def test_a_dead_cookie_is_dropped(client: TestClient) -> None:
    client.cookies.set(DEVICE_COOKIE, "not-a-real-token", domain="127.0.0.1")

    response = check_in(client)

    assert response.status_code == 401
    assert f'{DEVICE_COOKIE}=""' in response.headers["set-cookie"]


def test_no_form_is_health_form_required(
    linked: TestClient, db: Session, customer: Customer
) -> None:
    add_monthly(db, customer)

    response = check_in(linked)

    assert response.status_code == 409
    assert response.json() == {
        "detail": "health_form_required",
        "health_form": {"state": "missing", "valid_until": None},
    }
    assert "set-cookie" not in response.headers
    assert visits(db) == []


def test_a_form_needing_a_doctors_note_checks_in_like_any_other(
    linked: TestClient, db: Session, customer: Customer
) -> None:
    # The phone shows plain success; the manager reviews the form
    # (decision 0041). Nor does the phone hear that it's waiting.
    add_monthly(db, customer)
    add_form(db, customer, needs_doctor_note=True)

    response = check_in(linked)

    assert response.status_code == 200
    assert response.json()["outcome"] == "checked_in"
    assert len(visits(db)) == 1
    assert linked.get("/api/me").json()["health_form"]["state"] == "valid"


def test_no_plan_is_plan_required_with_the_options(
    linked: TestClient, db: Session, valid_form: None
) -> None:
    # Only the monthly price is set.
    db.add(
        Price(
            plan=Plan.MONTHLY,
            amount_agorot=25000,
            valid_from_month=EARLY_MONTH,
        )
    )
    db.commit()

    response = check_in(linked)

    assert response.status_code == 409
    assert response.json() == {
        "detail": "plan_required",
        "month": "2026-11",
        "options": [
            {
                "plan": "monthly",
                "price_agorot": 25000,
                "entries": None,
                "valid_until": None,
            },
            {
                "plan": "single_entry",
                "price_agorot": None,
                "entries": None,
                "valid_until": None,
            },
            {
                "plan": "punch_card",
                "price_agorot": None,
                "entries": 15,
                "valid_until": "2027-01-31",
            },
        ],
    }
    assert visits(db) == []


def test_before_launch_the_plan_page_promises_the_card_until_the_31st(
    linked: TestClient,
    db: Session,
    valid_form: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The pre-launch pilot (decision 0060): bought in November 2026, a card
    # counts only until the end of December.
    use_launch_month(monkeypatch, "2027-01")

    response = check_in(linked)

    assert response.status_code == 409
    assert response.json()["options"][-1]["valid_until"] == "2026-12-31"


def test_choosing_a_plan_checks_in_with_it(
    linked: TestClient, db: Session, valid_form: None, prices: None
) -> None:
    response = check_in(linked, "monthly")

    assert response.status_code == 200
    answer = response.json()
    assert answer["outcome"] == "checked_in"
    assert answer["plan"]["plan"] == "monthly"
    assert answer["plan"]["end_month"] == "2026-11"
    [choice] = db.scalars(select(PlanChoice)).all()
    assert choice.chosen_by is ChosenBy.CUSTOMER
    assert len(visits(db)) == 1


def test_a_guest_checks_in_with_their_hosts_name(
    linked: TestClient, db: Session, valid_form: None, prices: None
) -> None:
    answer = linked.post(
        "/api/check-in",
        json={"plan": "single_entry", "host_name": "  ישראל   ישראלי "},
        headers=SAME_ORIGIN,
    )

    assert answer.status_code == 200
    assert answer.json()["plan"]["plan"] == "single_entry"
    choice = db.scalars(select(PlanChoice)).one()
    assert choice.unit_price_agorot == 4000
    assert host_of(db, choice) == "ישראל ישראלי"


@pytest.mark.parametrize(
    "body",
    [
        {"plan": "single_entry", "host_name": "  "},
        {"plan": "single_entry", "host_name": "x" * 61},
        # Only a single entry has a host.
        {"plan": "monthly", "host_name": "Yossi Cohen"},
        {"plan": "punch_card", "host_name": "Yossi Cohen"},
        {"host_name": "Yossi Cohen"},
    ],
)
def test_a_bad_host_name_is_refused_and_nothing_is_recorded(
    linked: TestClient,
    db: Session,
    valid_form: None,
    prices: None,
    body: dict[str, str],
) -> None:
    answer = linked.post("/api/check-in", json=body, headers=SAME_ORIGIN)

    assert answer.status_code == 422
    assert db.scalars(select(CheckIn)).all() == []
    assert db.scalars(select(PlanChoice)).all() == []


def test_tri_monthly_is_no_longer_a_plan(
    linked: TestClient, db: Session, valid_form: None, prices: None
) -> None:
    # Removed (decision 0058): refused as malformed, and no visit recorded.
    assert check_in(linked, "tri_monthly").status_code == 422
    assert visits(db) == []


def test_a_plan_without_a_price_is_price_not_set(
    linked: TestClient, db: Session, valid_form: None
) -> None:
    response = check_in(linked, "single_entry")

    assert response.status_code == 409
    assert response.json() == {"detail": "price_not_set"}
    assert db.scalars(select(PlanChoice)).all() == []
    assert visits(db) == []


def test_buying_a_punch_card_checks_in_with_its_first_entry(
    linked: TestClient, db: Session, customer: Customer, valid_form: None
) -> None:
    db.add(
        Price(plan=Plan.PUNCH_CARD, amount_agorot=50000, valid_from_month=EARLY_MONTH)
    )
    db.commit()

    response = check_in(linked, "punch_card")

    assert response.status_code == 200
    answer = response.json()
    assert answer["outcome"] == "checked_in"
    assert answer["plan"] is None
    # Valid to the end of December: the card no longer counts on 1 January.
    assert answer["punch_card"] == {
        "entries_left": 14,
        "expires_on": "2027-02-01",
        "valid_until": "2027-01-31",
    }
    [card] = db.scalars(select(PunchCard)).all()
    assert card.customer_id == customer.id
    assert card.bought_by is ChosenBy.CUSTOMER
    [visit] = visits(db)
    assert visit.punch_card_id == card.id
    assert db.scalars(select(PlanChoice)).all() == []

    # A repeat within 4 hours shows the card again, no entry used.
    again = check_in(linked)
    assert again.json()["outcome"] == "already_checked_in"
    assert again.json()["punch_card"] == answer["punch_card"]
    assert len(visits(db)) == 1


def test_a_punch_card_without_a_price_is_price_not_set(
    linked: TestClient, db: Session, valid_form: None, prices: None
) -> None:
    response = check_in(linked, "punch_card")

    assert response.status_code == 409
    assert response.json() == {"detail": "price_not_set"}
    assert db.scalars(select(PunchCard)).all() == []
    assert visits(db) == []


@pytest.mark.parametrize("plan", ["weekly", 1, ""])
def test_an_unknown_plan_is_refused(
    linked: TestClient, db: Session, valid_form: None, plan: object
) -> None:
    response = linked.post("/api/check-in", json={"plan": plan}, headers=SAME_ORIGIN)

    assert response.status_code == 422
    assert visits(db) == []


def test_another_sites_post_is_refused(
    linked: TestClient, db: Session, customer: Customer, valid_form: None
) -> None:
    add_monthly(db, customer)

    response = linked.post(
        "/api/check-in",
        json={},
        headers={"Origin": "https://evil.example.com", "Sec-Fetch-Site": "cross-site"},
    )

    assert response.status_code == 403
    assert visits(db) == []


def test_a_get_never_checks_in(
    linked: TestClient, db: Session, customer: Customer, valid_form: None
) -> None:
    add_monthly(db, customer)

    # The SPA catch-all answers any other /api path with a 404.
    assert linked.get("/api/check-in").status_code == 404
    assert visits(db) == []


def test_a_check_in_while_closed_is_gym_closed_with_the_next_opening(
    linked: TestClient, db: Session, customer: Customer, valid_form: None
) -> None:
    # Sunday 06:00-12:00 and 16:00-22:00: NOW, 14:00, is between them.
    for shift, opens, closes in ((Shift.MORNING, 360, 720), (Shift.EVENING, 960, 1320)):
        db.add(
            OpeningHours(
                weekday=TODAY.weekday(),
                shift=shift,
                opens_minute=opens,
                closes_minute=closes,
            )
        )
    db.commit()
    add_monthly(db, customer)

    response = check_in(linked)

    assert response.status_code == 409
    assert response.json() == {
        "detail": "gym_closed",
        "next_opening": "2026-11-15T16:00:00+02:00",
    }
    assert visits(db) == []


# A special group's member


def join_group(db: Session, customer: Customer) -> None:
    """Put the customer in a group, with the groups' monthly price set."""
    staff = StaffUser(display_name="Dan", role=Role.MANAGER, pin_hash=FAKE_PIN_HASH)
    db.add(staff)
    db.flush()
    set_group(db, customer, add_group(db, "Made-up group", by=staff), by=staff)
    db.add(
        Price(
            plan=Plan.MONTHLY,
            for_groups=True,
            amount_agorot=15000,
            valid_from_month=Month(2026, 1),
        )
    )
    db.commit()


def test_a_members_plan_page_has_the_groups_prices_and_no_single_entry(
    linked: TestClient, db: Session, customer: Customer, valid_form: None, prices: None
) -> None:
    join_group(db, customer)

    for body in ({}, {"plan": "single_entry"}):
        asked = linked.post("/api/check-in", json=body, headers=SAME_ORIGIN)
        assert asked.status_code == 409
        assert asked.json()["detail"] == "plan_required"
        assert [(o["plan"], o["price_agorot"]) for o in asked.json()["options"]] == [
            ("monthly", 15000),
            ("punch_card", None),
        ]
    # The phone isn't told why: not the group, nor its name.
    assert "group" not in asked.text.lower()
    assert visits(db) == []

    chosen = linked.post("/api/check-in", json={"plan": "monthly"}, headers=SAME_ORIGIN)
    assert chosen.status_code == 200


# Punch card sales start in a set month (GYM_CARD_SALES_FROM)


def add_card_price(db: Session, *, for_groups: bool = False) -> None:
    db.add(
        Price(
            plan=Plan.PUNCH_CARD,
            for_groups=for_groups,
            amount_agorot=50000,
            valid_from_month=EARLY_MONTH,
        )
    )
    db.commit()


def test_before_card_sales_start_the_phone_cant_buy_one(
    linked: TestClient,
    db: Session,
    valid_form: None,
    prices: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    add_card_price(db)
    use_card_sales_from(monkeypatch, "2026-12")

    # The second is a plan page left open since before the setting.
    for plan in (None, "punch_card"):
        response = check_in(linked, plan)
        assert response.status_code == 409
        assert response.json()["detail"] == "plan_required"
        assert [o["plan"] for o in response.json()["options"]] == [
            "monthly",
            "single_entry",
        ]
    assert db.scalars(select(PunchCard)).all() == []
    assert db.scalars(select(PlanChoice)).all() == []
    assert visits(db) == []

    assert check_in(linked, "monthly").status_code == 200


@pytest.mark.parametrize("sales_from", ["2026-11", "2026-10"])
def test_once_card_sales_start_the_phone_buys_one(
    sales_from: str,
    linked: TestClient,
    db: Session,
    valid_form: None,
    prices: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    add_card_price(db)
    use_card_sales_from(monkeypatch, sales_from)

    assert check_in(linked).json()["options"][-1]["plan"] == "punch_card"
    response = check_in(linked, "punch_card")

    assert response.status_code == 200
    assert response.json()["punch_card"]["entries_left"] == 14


def test_before_card_sales_start_a_member_is_offered_only_monthly(
    linked: TestClient,
    db: Session,
    customer: Customer,
    valid_form: None,
    prices: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    join_group(db, customer)
    add_card_price(db, for_groups=True)
    use_card_sales_from(monkeypatch, "2026-12")

    for plan in (None, "punch_card"):
        response = check_in(linked, plan)
        assert response.status_code == 409
        assert [o["plan"] for o in response.json()["options"]] == ["monthly"]
    assert db.scalars(select(PunchCard)).all() == []
    assert visits(db) == []


def test_before_card_sales_start_an_active_card_still_pays(
    linked: TestClient,
    db: Session,
    customer: Customer,
    valid_form: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    card = PunchCard(
        customer_id=customer.id,
        price_agorot=50000,
        bought_month=THIS_MONTH,
        expires_on=date(2027, 2, 1),
        bought_by=ChosenBy.CUSTOMER,
    )
    db.add(card)
    db.commit()
    use_card_sales_from(monkeypatch, "2026-12")

    response = check_in(linked)

    assert response.status_code == 200
    assert response.json()["punch_card"]["entries_left"] == 14
    [visit] = visits(db)
    assert visit.punch_card_id == card.id
