"""An under-18's health form over the admin API: filling it in on the desk
PC, where the parent's link stands, sending it again, the address kept
with the signed form, and the mark on the check-in lists. Names, addresses
and answers are made up."""

import json
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import clock as core_clock
from app.core import email as mail
from app.core import health_forms, parent_approvals
from app.core.activity_log import Action, Target
from app.core.config import get_settings
from app.core.health_forms import CURRENT_VERSION, check_signing
from app.core.models import (
    CheckIn,
    CheckInMethod,
    Customer,
    ParentForm,
    ParentFormEmail,
    StaffUser,
)
from tests.conftest import use_launch_month
from tests.test_admin_api_health_forms import (
    ALL_NO,
    SAME_ORIGIN,
    Staff,
    as_instructor,
    as_manager,
    client,
    customer,
    db,
    fast_hashing,
    instructor,
    logged,
    manager,
    saved_forms,
    sign,
)
from tests.test_health_forms import SIGNATURE as SIGNATURE_PNG

# The fixtures of the health form's own tests.
__all__ = [
    "as_instructor",
    "as_manager",
    "client",
    "customer",
    "db",
    "fast_hashing",
    "instructor",
    "manager",
]

ADDRESS = "parent@example.com"
OTHER = "other@example.com"


class Clock:
    """Noon in Israel on 4 November 2026, until moved."""

    now = datetime(2026, 11, 4, 10, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture(autouse=True)
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    clock = Clock()
    for module in (core_clock, health_forms, parent_approvals):
        monkeypatch.setattr(module, "utc_now", clock)
    # Emails go to the dev outbox.
    monkeypatch.setenv("GYM_ENVIRONMENT", "dev")
    get_settings.cache_clear()
    return clock


@pytest.fixture
def child(db: Session, customer: Customer) -> Customer:
    customer.date_of_birth = date(2012, 5, 1)
    db.commit()
    return customer


@pytest.fixture
def mail_is_down(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*_args: object, **_kwargs: object) -> None:
        raise mail.EmailNotSentError("down")

    monkeypatch.setattr(mail, "send", fail)


def ask_parent(staff: Staff, customer_id: int, *, csrf: bool = True, **changes: object):
    body = {
        "version": CURRENT_VERSION,
        "answers": ALL_NO,
        "details": {},
        "gender": "female",
        "parent_email": ADDRESS,
    }
    return staff.client.post(
        f"/api/customers/{customer_id}/health-form/for-parent",
        json=body | changes,
        headers=staff.headers if csrf else SAME_ORIGIN,
    )


def resend(
    staff: Staff, customer_id: int, address: str = ADDRESS, *, csrf: bool = True
):
    return staff.client.post(
        f"/api/customers/{customer_id}/health-form/parent-email",
        json={"parent_email": address},
        headers=staff.headers if csrf else SAME_ORIGIN,
    )


def request_shown(staff: Staff, customer_id: int) -> dict[str, object] | None:
    return staff.status(customer_id).json()["parent_request"]


def parent_signs(db: Session) -> None:
    """The parent signs from the last email."""
    db.rollback()
    email = db.scalars(select(ParentFormEmail).order_by(ParentFormEmail.id)).all()[-1]
    signing = check_signing(
        signer_name="Dana Levi", confirmed=True, signature_png=SIGNATURE_PNG
    )
    parent_approvals.sign(db, email, signing, today=date(2026, 11, 4))
    db.commit()


def addresses(db: Session) -> list[str]:
    db.rollback()
    return list(
        db.scalars(select(ParentFormEmail.address).order_by(ParentFormEmail.id))
    )


# ── Filling in on the desk PC ──────────────────────────────────────────


def test_an_instructor_sends_a_childs_form_to_the_parent(
    as_instructor: Staff, db: Session, instructor: StaffUser, child: Customer
) -> None:
    response = ask_parent(as_instructor, child.id)

    assert response.status_code == 200
    assert response.json() == {
        "state": "awaiting_parent",
        "valid_until": "2026-12-31",
        "allows_check_in": True,
        # The email goes out after the answer.
        "parent_request": {
            "address": ADDRESS,
            "sent_at": "2026-11-04T12:00:00+02:00",
            "delivery": "sending",
            "may_resend": False,
        },
    }
    shown = request_shown(as_instructor, child.id)
    assert shown is not None
    assert shown["delivery"] == "sent"
    assert saved_forms(db) == []
    [entry] = logged(db, Action.HEALTH_FORM_FILL_IN)
    assert (entry.staff_user_id, entry.target_type, entry.target_id) == (
        instructor.id,
        Target.CUSTOMER,
        child.id,
    )
    # Never the answers.
    assert json.loads(entry.after_json) == {"parent_email": ADDRESS}


def test_an_under_18_cant_be_signed_for_at_the_desk(
    as_manager: Staff, db: Session, child: Customer
) -> None:
    response = sign(as_manager, child.id)

    assert response.status_code == 409
    assert response.json() == {"error": "form_version_changed"}
    assert saved_forms(db) == []


def test_an_adults_form_isnt_sent_to_a_parent(
    as_manager: Staff, db: Session, customer: Customer
) -> None:
    response = ask_parent(as_manager, customer.id)

    assert response.status_code == 409
    assert response.json() == {"error": "form_version_changed"}
    assert addresses(db) == []


def test_filling_in_again_replaces_the_waiting_form(
    as_instructor: Staff, db: Session, child: Customer
) -> None:
    ask_parent(as_instructor, child.id)
    again = ask_parent(
        as_instructor, child.id, answers=ALL_NO | {"diabetes": True}, parent_email=OTHER
    )

    assert again.status_code == 200
    assert again.json()["parent_request"]["address"] == OTHER
    db.rollback()
    old, new = db.scalars(select(ParentForm).order_by(ParentForm.id)).all()
    assert (old.needs_doctor_note, new.needs_doctor_note) == (False, True)
    waiting = health_forms.waiting_form(db, child, date(2026, 11, 4))
    assert waiting is not None
    assert waiting.id == new.id


def test_a_signed_form_isnt_asked_for_again(
    as_instructor: Staff, db: Session, child: Customer
) -> None:
    ask_parent(as_instructor, child.id)
    parent_signs(db)

    response = ask_parent(as_instructor, child.id)

    assert response.status_code == 409
    assert response.json() == {"error": "already_signed"}


def test_bad_fields_are_named_and_nothing_is_sent(
    as_instructor: Staff, db: Session, child: Customer
) -> None:
    response = ask_parent(as_instructor, child.id, gender="", parent_email="nobody")

    assert response.status_code == 400
    assert response.json() == {
        "errors": {"gender": "invalid", "parent_email": "invalid"}
    }
    assert addresses(db) == []


# ── Sending again ──────────────────────────────────────────────────────


def test_the_same_address_waits_2_days(
    as_instructor: Staff, db: Session, child: Customer, clock: Clock
) -> None:
    ask_parent(as_instructor, child.id)

    too_soon = resend(as_instructor, child.id)
    assert (too_soon.status_code, too_soon.json()) == (409, {"error": "too_soon"})

    clock.now += timedelta(days=2)
    shown = request_shown(as_instructor, child.id)
    assert shown is not None
    assert shown["may_resend"] is True
    again = resend(as_instructor, child.id)

    assert again.status_code == 200
    assert again.json()["parent_request"]["sent_at"] == "2026-11-06T12:00:00+02:00"
    assert addresses(db) == [ADDRESS, ADDRESS]


def test_a_corrected_address_goes_out_at_once_and_is_logged(
    as_instructor: Staff, db: Session, instructor: StaffUser, child: Customer
) -> None:
    ask_parent(as_instructor, child.id)

    response = resend(as_instructor, child.id, OTHER)

    assert response.status_code == 200
    assert response.json()["parent_request"]["address"] == OTHER
    [entry] = logged(db, Action.HEALTH_FORM_RESEND_TO_PARENT)
    assert (entry.staff_user_id, entry.target_id) == (instructor.id, child.id)
    assert json.loads(entry.before_json) == {"parent_email": ADDRESS}
    assert json.loads(entry.after_json) == {"parent_email": OTHER}


def test_a_failed_email_may_go_again_at_once(
    as_instructor: Staff, child: Customer, mail_is_down: None
) -> None:
    ask_parent(as_instructor, child.id)

    shown = request_shown(as_instructor, child.id)
    assert shown is not None
    assert (shown["delivery"], shown["may_resend"]) == ("failed", True)
    assert resend(as_instructor, child.id).status_code == 200


def test_a_bad_address_is_refused(as_instructor: Staff, child: Customer) -> None:
    ask_parent(as_instructor, child.id)

    response = resend(as_instructor, child.id, "nobody")

    assert response.status_code == 400
    assert response.json() == {"errors": {"parent_email": "invalid"}}


def test_nothing_to_send_again_once_signed(
    as_instructor: Staff, db: Session, child: Customer
) -> None:
    ask_parent(as_instructor, child.id)
    parent_signs(db)

    response = resend(as_instructor, child.id, OTHER)

    assert (response.status_code, response.json()) == (409, {"error": "not_waiting"})
    assert request_shown(as_instructor, child.id) is None


def test_an_inactive_customer_is_refused(
    as_instructor: Staff, db: Session, child: Customer
) -> None:
    ask_parent(as_instructor, child.id)
    db.rollback()
    child.active = False
    db.commit()

    for response in (
        ask_parent(as_instructor, child.id),
        resend(as_instructor, child.id, OTHER),
    ):
        assert response.status_code == 409
        assert response.json() == {"error": "customer_inactive"}


def test_both_need_a_login_and_the_csrf_token(
    client: TestClient, db: Session, instructor: StaffUser, child: Customer
) -> None:
    url = f"/api/customers/{child.id}/health-form"
    body = {"parent_email": ADDRESS}
    fields = body | {"version": CURRENT_VERSION, "answers": ALL_NO, "gender": "male"}
    for path, sent in (("for-parent", fields), ("parent-email", body)):
        answer = client.post(f"{url}/{path}", json=sent, headers=SAME_ORIGIN)
        assert answer.status_code == 401

    staff = Staff(client, instructor)
    assert ask_parent(staff, child.id, csrf=False).status_code == 403
    assert resend(staff, child.id, csrf=False).status_code == 403
    assert addresses(db) == []


def test_an_unknown_customer_is_404(as_instructor: Staff) -> None:
    assert ask_parent(as_instructor, 999).status_code == 404
    assert resend(as_instructor, 999).status_code == 404


# ── The signed form's address ──────────────────────────────────────────


def test_the_manager_sees_the_address_the_parent_signed_from(
    as_manager: Staff, db: Session, child: Customer
) -> None:
    ask_parent(as_manager, child.id)
    resend(as_manager, child.id, OTHER)
    parent_signs(db)

    [form] = as_manager.forms(child.id).json()["forms"]

    assert form["signed_by_guardian"] is True
    assert form["parent_email"] == OTHER


# ── The check-in lists ─────────────────────────────────────────────────


def check_in(db: Session, customer: Customer, at: datetime, by: StaffUser) -> None:
    db.add(
        CheckIn(
            customer_id=customer.id,
            checked_in_at=at,
            method=CheckInMethod.MANUAL,
            staff_user_id=by.id,
        )
    )
    db.commit()


def marked(staff: Staff, path: str) -> dict[str, bool]:
    return {
        row["customer"]["first_name"]: row["parent_signature_missing"]
        for row in staff.client.get(path).json()["checkins"]
    }


def test_an_unsigned_childs_check_ins_are_marked_until_the_parent_signs(
    as_manager: Staff,
    db: Session,
    manager: StaffUser,
    child: Customer,
    clock: Clock,
) -> None:
    adult = Customer(
        first_name="Dan",
        last_name="Levi",
        phone="+972501112222",
        date_of_birth=date(1990, 5, 1),
    )
    db.add(adult)
    ask_parent(as_manager, child.id)
    yesterday = "/api/checkins?day=2026-11-03"
    for at in (clock.now, clock.now - timedelta(days=1)):
        check_in(db, child, at, manager)
        check_in(db, adult, at, manager)

    for path in ("/api/checkins/today", yesterday):
        assert marked(as_manager, path) == {"Noa": True, "Dan": False}

    parent_signs(db)

    for path in ("/api/checkins/today", yesterday):
        assert marked(as_manager, path) == {"Noa": False, "Dan": False}


def test_an_instructor_sees_the_mark(
    as_instructor: Staff,
    db: Session,
    instructor: StaffUser,
    child: Customer,
    clock: Clock,
) -> None:
    ask_parent(as_instructor, child.id)
    check_in(db, child, clock.now, instructor)

    assert marked(as_instructor, "/api/checkins/today") == {"Noa": True}


@pytest.mark.parametrize("day", [date(2026, 11, 4), date(2026, 12, 31)])
def test_the_mark_agrees_with_the_customers_status(
    as_instructor: Staff, db: Session, child: Customer, day: date
) -> None:
    """The list's one query and ``waiting_form()`` are the same rule."""

    def same() -> bool:
        db.rollback()
        waits = health_forms.waiting_form(db, child, day) is not None
        assert health_forms.awaiting_parent(db, [child.id], day) == (
            {child.id} if waits else set()
        )
        after = day + timedelta(days=366)
        assert health_forms.awaiting_parent(db, [child.id], after) == set()
        return waits

    assert same() is False
    ask_parent(as_instructor, child.id)
    assert same() is True
    ask_parent(as_instructor, child.id, parent_email=OTHER)
    assert same() is True
    parent_signs(db)
    assert same() is False


def test_in_the_pilot_the_child_signs_at_the_desk_without_a_mark(
    as_instructor: Staff,
    db: Session,
    instructor: StaffUser,
    child: Customer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Decision 0071. A form sent to a parent before it stops waiting.
    ask_parent(as_instructor, child.id)
    check_in(db, child, datetime(2026, 11, 4, 9, 0, tzinfo=UTC), instructor)
    assert marked(as_instructor, "/api/checkins/today") == {child.first_name: True}
    use_launch_month(monkeypatch, "2027-01")
    # Restarted with the setting: a new dev secret key, so log in again.
    as_instructor = Staff(as_instructor.client, instructor)

    assert marked(as_instructor, "/api/checkins/today") == {child.first_name: False}
    assert as_instructor.status(child.id).json()["state"] == "missing"
    assert ask_parent(as_instructor, child.id).status_code == 409
    assert sign(as_instructor, child.id).status_code == 200
    assert as_instructor.status(child.id).json()["state"] == "valid"
