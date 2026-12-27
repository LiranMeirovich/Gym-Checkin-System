"""An under-18's health form over the public API: the child sends it to a
parent, the parent reads and signs it from the emailed link, and the child
is reminded after 2 days. Names, addresses and answers are made up."""

import email
import re
from datetime import UTC, date, datetime, timedelta
from email.policy import default
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import health_forms, parent_approvals
from app.core.config import get_settings
from app.core.models import (
    Customer,
    EmailOutcome,
    HealthForm,
    ParentForm,
    ParentFormEmail,
)
from tests.conftest import use_launch_month
from tests.test_public_api_health_form import (
    ALL_NO,
    SAME_ORIGIN,
    SIGNATURE,
    client,
    customer,
    db,
    form,
    linked,
    signature_data_url,
)

# The fixtures of the health form's own tests.
__all__ = ["client", "customer", "db", "linked"]

ADDRESS = "parent@example.com"
OTHER = "other@example.com"
VALID = {"state": "valid", "valid_until": "2026-12-31"}


class Clock:
    """Noon in Israel on 4 November 2026, until moved."""

    now = datetime(2026, 11, 4, 10, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture(autouse=True)
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    clock = Clock()
    monkeypatch.setattr(health_forms, "utc_now", clock)
    monkeypatch.setattr(parent_approvals, "utc_now", clock)
    # Emails go to the dev outbox.
    monkeypatch.setenv("GYM_ENVIRONMENT", "dev")
    get_settings.cache_clear()
    return clock


@pytest.fixture
def child(linked: TestClient, db: Session, customer: Customer) -> TestClient:
    """A phone linked to an under-18."""
    customer.date_of_birth = date(2012, 5, 1)
    db.commit()
    return linked


def ask_parent(phone: TestClient, **changes: object):
    fields = form() | {"parent_email": ADDRESS} | changes
    for signers in ("signer_name", "confirmed", "signature"):
        del fields[signers]
    return phone.post("/api/health-form/for-parent", json=fields, headers=SAME_ORIGIN)


def resend(phone: TestClient, address: str = ADDRESS):
    return phone.post(
        "/api/health-form/for-parent/resend",
        json={"parent_email": address},
        headers=SAME_ORIGIN,
    )


def emailed(folder: Path) -> dict[str, str]:
    """Each address an email went to, and its link's token."""
    found = {}
    for path in (folder / "outbox").glob("*.eml"):
        message = email.message_from_bytes(path.read_bytes(), policy=default)
        link = re.search(r"/parent#(\S+)", message.get_body(("plain",)).get_content())
        assert link is not None
        found[message["To"]] = link[1]
    return found


def open_form(browser: TestClient, token: str):
    return browser.post("/api/parent/form", json={"token": token}, headers=SAME_ORIGIN)


def sign(browser: TestClient, token: str, **changes: object):
    body = {
        "token": token,
        "signer_name": "Dana Levi",
        "confirmed": True,
        "signature": SIGNATURE,
    }
    return browser.post("/api/parent/sign", json=body | changes, headers=SAME_ORIGIN)


# ── The child ──────────────────────────────────────────────────────────


def test_the_child_sends_it_and_is_let_in(
    child: TestClient, db: Session, isolated_env: Path
) -> None:
    response = ask_parent(child)

    assert response.status_code == 200
    assert response.json() == VALID
    me = child.get("/api/me").json()
    assert me["health_form"] == VALID
    assert me["remind_parent_email"] is None
    assert list(emailed(isolated_env)) == [ADDRESS]
    assert db.scalars(select(ParentFormEmail)).one().outcome is EmailOutcome.SENT
    assert db.scalars(select(HealthForm)).all() == []


def test_a_child_cant_sign_for_themselves(child: TestClient, db: Session) -> None:
    response = child.post("/api/health-form", json=form(), headers=SAME_ORIGIN)

    assert response.status_code == 409
    assert response.json() == {"detail": "form_version_changed"}
    assert db.scalars(select(HealthForm)).all() == []


def test_an_adult_signs_and_asks_no_parent(
    linked: TestClient, db: Session, isolated_env: Path
) -> None:
    response = ask_parent(linked)

    assert response.status_code == 409
    assert response.json() == {"detail": "form_version_changed"}
    assert db.scalars(select(ParentForm)).all() == []
    assert emailed(isolated_env) == {}


def test_bad_fields_are_named_and_nothing_is_sent(
    child: TestClient, isolated_env: Path
) -> None:
    response = ask_parent(child, gender="", parent_email="nobody")

    assert response.status_code == 400
    assert response.json() == {
        "errors": {"gender": "invalid", "parent_email": "invalid"}
    }
    assert emailed(isolated_env) == {}


def test_a_double_tap_sends_one_email(child: TestClient, isolated_env: Path) -> None:
    ask_parent(child)
    again = ask_parent(child, parent_email=OTHER)

    assert (again.status_code, again.json()) == (200, VALID)
    assert list(emailed(isolated_env)) == [ADDRESS]


def test_a_phone_that_isnt_linked_sends_nothing(
    client: TestClient, isolated_env: Path
) -> None:
    assert ask_parent(client).status_code == 401
    assert resend(client).status_code == 401
    assert emailed(isolated_env) == {}


# ── The reminder ───────────────────────────────────────────────────────


def test_the_child_is_asked_again_after_2_days(
    child: TestClient, clock: Clock, isolated_env: Path
) -> None:
    ask_parent(child)
    clock.now += timedelta(days=1)
    assert child.get("/api/me").json()["remind_parent_email"] is None
    clock.now += timedelta(days=1)
    assert child.get("/api/me").json()["remind_parent_email"] == ADDRESS

    response = resend(child, OTHER)

    assert (response.status_code, response.json()) == (200, VALID)
    assert child.get("/api/me").json()["remind_parent_email"] is None
    tokens = emailed(isolated_env)
    assert set(tokens) == {ADDRESS, OTHER}
    assert open_form(child, tokens[ADDRESS]).status_code == 404
    assert open_form(child, tokens[OTHER]).status_code == 200


def test_resending_too_soon_sends_nothing(
    child: TestClient, isolated_env: Path
) -> None:
    ask_parent(child)

    response = resend(child, OTHER)

    assert (response.status_code, response.json()) == (200, VALID)
    assert list(emailed(isolated_env)) == [ADDRESS]


def test_resending_to_a_bad_address_is_refused(child: TestClient, clock: Clock) -> None:
    ask_parent(child)
    clock.now += timedelta(days=2)

    response = resend(child, "nobody")

    assert response.status_code == 400
    assert response.json() == {"errors": {"parent_email": "invalid"}}


# ── The parent, on their own device ────────────────────────────────────


@pytest.fixture
def token(child: TestClient, isolated_env: Path) -> str:
    ask_parent(
        child,
        answers=ALL_NO | {"other": True},
        details={"other": "made-up detail"},
    )
    # The parent's device has no cookie.
    child.cookies.clear()
    return emailed(isolated_env)[ADDRESS]


def test_the_parent_reads_what_the_child_filled_in(
    child: TestClient, token: str
) -> None:
    response = open_form(child, token)

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    page = response.json()
    assert page["customer_name"] == "Noa Levi"
    assert page["gender"] == "female"
    assert "Noa Levi" in page["guardian_consent"]
    assert page["valid_until_if_signed"] == "2026-12-31"
    assert len(page["questions"]) == len(ALL_NO)
    assert [q["details"] for q in page["questions"] if q["answer"]] == [
        "made-up detail"
    ]


def test_opening_the_link_changes_nothing(
    child: TestClient, db: Session, token: str
) -> None:
    open_form(child, token)

    assert open_form(child, token).status_code == 200
    assert db.scalars(select(HealthForm)).all() == []


def test_the_parent_signs_once(child: TestClient, db: Session, token: str) -> None:
    response = sign(child, token)

    assert response.status_code == 200
    assert response.json() == {"valid_until": "2026-12-31"}
    saved = db.scalars(select(HealthForm)).one()
    assert (saved.signer_name, saved.signed_by_guardian) == ("Dana Levi", True)
    assert saved.document.startswith(b"%PDF-")
    # Signing gives no login.
    assert "set-cookie" not in response.headers

    for dead in (open_form(child, token), sign(child, token)):
        assert dead.status_code == 404
        assert dead.json() == {"detail": "link_not_valid"}
    assert len(db.scalars(select(HealthForm)).all()) == 1


def test_a_bad_signing_is_refused_and_the_link_still_works(
    child: TestClient, token: str
) -> None:
    response = sign(
        child,
        token,
        signer_name="",
        confirmed=False,
        signature=signature_data_url(drawn=False),
    )

    assert response.status_code == 400
    assert set(response.json()["errors"]) == {"signer_name", "confirmed", "signature"}
    assert sign(child, token).status_code == 200


def test_an_unknown_link_answers_like_a_used_one(client: TestClient) -> None:
    for response in (open_form(client, "made-up"), sign(client, "made-up")):
        assert response.status_code == 404
        assert response.json() == {"detail": "link_not_valid"}


def test_another_site_cant_sign(child: TestClient, db: Session, token: str) -> None:
    response = child.post(
        "/api/parent/sign",
        json={
            "token": token,
            "signer_name": "Dana Levi",
            "confirmed": True,
            "signature": SIGNATURE,
        },
        headers={"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"},
    )

    assert response.status_code == 403
    assert db.scalars(select(HealthForm)).all() == []


# ── Before the launch (decision 0071) ──────────────────────────────────


def test_in_the_pilot_the_child_signs_for_themselves(
    child: TestClient, db: Session, isolated_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_launch_month(monkeypatch, "2027-01")

    assert child.get("/api/health-form").json()["guardian_consent"] is None
    response = child.post("/api/health-form", json=form(), headers=SAME_ORIGIN)

    assert response.status_code == 200
    assert response.json() == VALID
    assert db.scalars(select(HealthForm)).one().signed_by_guardian is False
    # A page opened under the parent rule reloads instead of emailing.
    asked = ask_parent(child)
    assert (asked.status_code, asked.json()["detail"]) == (409, "form_version_changed")
    assert emailed(isolated_env) == {}


def test_in_the_pilot_a_form_sent_earlier_is_signed_again_by_the_child(
    child: TestClient, isolated_env: Path, clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    ask_parent(child)
    token = emailed(isolated_env)[ADDRESS]
    # Past the 2 days, when the phone would ask about the parent's email.
    clock.now += timedelta(days=3)
    use_launch_month(monkeypatch, "2027-01")

    me = child.get("/api/me").json()

    assert me["health_form"]["state"] == "missing"
    assert me["remind_parent_email"] is None
    assert open_form(child, token).status_code == 404
    assert sign(child, token).status_code == 404
