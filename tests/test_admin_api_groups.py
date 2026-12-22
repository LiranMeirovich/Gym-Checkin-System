"""The special group routes of the admin JSON API, on the real admin app:
the answers and error codes, what an instructor sees, and that refused
requests save nothing. (That instructors are refused every one of them is in
``test_admin_manager_only_routes.py``.) Names and numbers are made up."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from argon2 import PasswordHasher
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.admin.main import app
from app.core import pins
from app.core.db import get_engine
from app.core.models import StaffUser
from app.core.permissions import Role
from app.core.staff import create_owner, create_staff_user

ORIGIN = "http://127.0.0.1:8000"
SAME_ORIGIN = {"Origin": ORIGIN, "Sec-Fetch-Site": "same-origin"}
PIN = "482913"
NOA = {
    "first_name": "נועה",
    "last_name": "לוי",
    "phone": "050-123 4567",
    "date_of_birth": "2001-05-17",
}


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

    def get(self, path: str, **kwargs):
        return self.client.get(path, **kwargs)

    def send(self, method: str, path: str, json: object = None):
        return self.client.request(method, path, json=json, headers=self.headers)


@pytest.fixture
def as_manager(client: TestClient, manager: StaffUser) -> Staff:
    return Staff(client, manager)


@pytest.fixture
def as_instructor(client: TestClient, instructor: StaffUser) -> Staff:
    return Staff(client, instructor)


@pytest.fixture
def noa_id(as_manager: Staff) -> int:
    answer = as_manager.send("POST", "/api/customers", NOA)
    assert answer.status_code == 201
    return answer.json()["customer"]["id"]


def add(staff: Staff, name: str) -> int:
    """Adds a group; its id."""
    answer = staff.send("POST", "/api/groups", {"name": name})
    assert answer.status_code == 201
    return next(g["id"] for g in answer.json()["groups"] if g["name"] == name)


def test_every_group_route_needs_a_login(
    client: TestClient, manager: StaffUser
) -> None:
    for method, path in [
        ("GET", "/api/groups"),
        ("POST", "/api/groups"),
        ("PUT", "/api/groups/1"),
        ("PUT", "/api/customers/1/group"),
    ]:
        answer = client.request(method, path, json={}, headers=SAME_ORIGIN)
        assert answer.status_code == 401, (method, path)


def test_groups_are_added_renamed_and_listed(as_manager: Staff) -> None:
    assert as_manager.get("/api/groups").json() == {"groups": []}
    drivers = add(as_manager, "נהגים")
    students = add(as_manager, "סטודנטים")

    answer = as_manager.send("PUT", f"/api/groups/{students}", {"name": "חיילים"})

    assert answer.status_code == 200
    listed = {
        "groups": [
            {"id": students, "name": "חיילים"},
            {"id": drivers, "name": "נהגים"},
        ]
    }
    assert answer.json() == listed
    assert as_manager.get("/api/groups").json() == listed


@pytest.mark.parametrize(
    ("name", "error"), [(" ", "invalid_name"), ("נהגים ", "name_taken")]
)
def test_a_refused_name_saves_nothing(as_manager: Staff, name: str, error: str) -> None:
    add(as_manager, "נהגים")
    other = add(as_manager, "סטודנטים")
    before = as_manager.get("/api/groups").json()

    for method, path in [("POST", "/api/groups"), ("PUT", f"/api/groups/{other}")]:
        answer = as_manager.send(method, path, {"name": name})
        assert answer.status_code == 400
        assert answer.json() == {"error": error}
    assert as_manager.get("/api/groups").json() == before


def test_a_customers_group_is_set_and_cleared(as_manager: Staff, noa_id: int) -> None:
    page = f"/api/customers/{noa_id}"
    drivers = add(as_manager, "נהגים")
    assert as_manager.get(page).json()["group"] is None

    answer = as_manager.send("PUT", f"{page}/group", {"group_id": drivers})
    assert answer.status_code == 200
    assert answer.json()["group"] == {"id": drivers, "name": "נהגים"}
    assert as_manager.get(page).json() == answer.json()

    answer = as_manager.send("PUT", f"{page}/group", {"group_id": None})
    assert answer.json()["group"] is None


def test_unknown_ids_and_inactive_customers_are_refused(
    as_manager: Staff, noa_id: int
) -> None:
    drivers = add(as_manager, "נהגים")
    group = {"group_id": drivers}
    page = f"/api/customers/{noa_id}"

    assert (
        as_manager.send("PUT", "/api/groups/999", {"name": "חיילים"}).status_code == 404
    )
    assert as_manager.send("PUT", "/api/customers/999/group", group).status_code == 404
    unknown = as_manager.send("PUT", f"{page}/group", {"group_id": 999})
    assert unknown.status_code == 404
    # Nothing sent isn't "no group".
    assert as_manager.send("PUT", f"{page}/group", {}).status_code == 422

    as_manager.send("POST", f"{page}/deactivate")
    answer = as_manager.send("PUT", f"{page}/group", group)
    assert answer.status_code == 409
    assert answer.json()["error"] == "customer_inactive"
    assert as_manager.get(page).json()["group"] is None


def test_an_instructor_sees_the_group(
    client: TestClient, as_manager: Staff, noa_id: int, instructor: StaffUser
) -> None:
    drivers = add(as_manager, "נהגים")
    as_manager.send("PUT", f"/api/customers/{noa_id}/group", {"group_id": drivers})

    answer = Staff(client, instructor).get(f"/api/customers/{noa_id}")

    assert answer.json()["group"] == {"id": drivers, "name": "נהגים"}
