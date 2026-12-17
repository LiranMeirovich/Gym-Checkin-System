"""The week's opening hours as a picture (requested change 6): uploading
and replacing it in the admin app (owner and managers, logged), and the
phone getting it without a login. Names and images are made up."""

import base64
import io
import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from argon2 import PasswordHasher
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.admin.main import app as admin_app
from app.core import pins
from app.core.activity_log import Action
from app.core.db import get_engine
from app.core.models import ActivityLogEntry, OpeningHoursPicture, StaffUser
from app.core.permissions import Role
from app.core.staff import create_owner, create_staff_user
from app.public.main import app as public_app
from tests.conftest import THROUGH_THE_TUNNEL

ORIGIN = "http://127.0.0.1:8000"
SAME_ORIGIN = {"Origin": ORIGIN, "Sec-Fetch-Site": "same-origin"}
PIN = "482913"


def image(fmt: str = "PNG", size: tuple[int, int] = (800, 600)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, (200, 180, 160)).save(out, format=fmt)
    return out.getvalue()


def data_url(data: bytes, kind: str = "png") -> str:
    return f"data:image/{kind};base64," + base64.b64encode(data).decode()


@pytest.fixture(autouse=True)
def fast_hashing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        pins, "_hasher", PasswordHasher(time_cost=1, memory_cost=1024, parallelism=1)
    )


@pytest.fixture
def client(migrated_db: Path) -> Iterator[TestClient]:
    with TestClient(admin_app, base_url=ORIGIN, follow_redirects=False) as client:
        yield client


@pytest.fixture
def phone(migrated_db: Path) -> Iterator[TestClient]:
    with TestClient(public_app, **THROUGH_THE_TUNNEL) as client:
        yield client


@pytest.fixture
def db(migrated_db: Path) -> Iterator[Session]:
    with Session(get_engine(), expire_on_commit=False) as session:
        yield session


@pytest.fixture
def owner(db: Session) -> StaffUser:
    owner = create_owner(db, "Noa", PIN)
    db.commit()
    return owner


@pytest.fixture
def manager(db: Session, owner: StaffUser) -> StaffUser:
    member = create_staff_user(db, "Ron", Role.MANAGER, PIN, by=owner)
    db.commit()
    return member


@pytest.fixture
def instructor(db: Session, owner: StaffUser) -> StaffUser:
    member = create_staff_user(db, "Dana", Role.INSTRUCTOR, PIN, by=owner)
    db.commit()
    return member


def log_in(client: TestClient, member: StaffUser) -> dict[str, str]:
    answer = client.post(
        "/api/login", json={"staff_id": member.id, "pin": PIN}, headers=SAME_ORIGIN
    )
    assert answer.status_code == 200
    return {**SAME_ORIGIN, "X-CSRF-Token": answer.json()["csrf_token"]}


def upload(client: TestClient, headers: dict[str, str], url: str):
    return client.put(
        "/api/opening-hours/picture", json={"image": url}, headers=headers
    )


def uploads_logged(db: Session) -> list[ActivityLogEntry]:
    db.expire_all()
    return list(
        db.scalars(
            select(ActivityLogEntry)
            .where(ActivityLogEntry.action == Action.OPENING_HOURS_UPLOAD_PICTURE)
            .order_by(ActivityLogEntry.id)
        )
    )


def test_before_an_upload_there_is_no_picture(
    client: TestClient, phone: TestClient, manager: StaffUser
) -> None:
    headers = log_in(client, manager)

    assert client.get("/api/opening-hours", headers=headers).json() == {
        "uploaded_at": None
    }
    assert client.get("/api/opening-hours/picture", headers=headers).status_code == 404
    assert phone.get("/api/opening-hours/picture").status_code == 404
    assert phone.get("/api/branding").json()["has_hours_picture"] is False


@pytest.mark.parametrize("member", ["owner", "manager"])
def test_the_owner_and_managers_upload_a_picture_the_phone_then_shows(
    client: TestClient,
    phone: TestClient,
    db: Session,
    member: str,
    request: pytest.FixtureRequest,
) -> None:
    staff: StaffUser = request.getfixturevalue(member)
    headers = log_in(client, staff)

    answer = upload(client, headers, data_url(image("PNG")))

    assert answer.status_code == 200
    uploaded_at = answer.json()["uploaded_at"]
    assert uploaded_at.endswith(("+02:00", "+03:00"))
    assert client.get("/api/opening-hours", headers=headers).json() == {
        "uploaded_at": uploaded_at
    }
    # Stored as a clean JPEG, whatever was sent.
    shown = phone.get("/api/opening-hours/picture")
    assert shown.status_code == 200
    assert shown.headers["content-type"] == "image/jpeg"
    assert shown.content.startswith(b"\xff\xd8\xff")
    assert shown.headers["cache-control"] == "no-store"
    assert phone.get("/api/branding").json()["has_hours_picture"] is True
    (entry,) = uploads_logged(db)
    assert entry.staff_user_id == staff.id
    assert json.loads(entry.before_json) == {"picture": False}
    assert json.loads(entry.after_json) == {"picture": True}


def test_a_new_upload_replaces_the_old_picture(
    client: TestClient, phone: TestClient, db: Session, manager: StaffUser
) -> None:
    headers = log_in(client, manager)
    upload(client, headers, data_url(image("PNG", (800, 600))))
    first = phone.get("/api/opening-hours/picture").content

    upload(client, headers, data_url(image("JPEG", (600, 900)), "jpeg"))

    second = phone.get("/api/opening-hours/picture").content
    assert second != first
    with Image.open(io.BytesIO(second)) as shown:
        assert shown.size == (600, 900)
    db.expire_all()
    assert len(list(db.scalars(select(OpeningHoursPicture)))) == 1
    assert json.loads(uploads_logged(db)[1].before_json) == {"picture": True}


@pytest.mark.parametrize(
    "url",
    [
        "not a data url",
        "data:image/gif;base64," + base64.b64encode(b"GIF89a").decode(),
        data_url(b"not really a png"),
        data_url(image("PNG", (100, 100))),  # too small to read
    ],
)
def test_an_image_that_isnt_usable_is_refused(
    client: TestClient, db: Session, manager: StaffUser, url: str
) -> None:
    headers = log_in(client, manager)

    answer = upload(client, headers, url)

    assert answer.status_code == 400
    assert answer.json() == {"error": "invalid_image"}
    assert uploads_logged(db) == []


def test_an_instructor_may_not_upload_or_view_it(
    client: TestClient, instructor: StaffUser
) -> None:
    headers = log_in(client, instructor)

    assert upload(client, headers, data_url(image())).status_code == 403
    assert client.get("/api/opening-hours", headers=headers).status_code == 403
    assert client.get("/api/opening-hours/picture", headers=headers).status_code == 403


def test_an_upload_needs_the_csrf_token(
    client: TestClient, db: Session, manager: StaffUser
) -> None:
    log_in(client, manager)

    assert upload(client, SAME_ORIGIN, data_url(image())).status_code == 403
    assert uploads_logged(db) == []
