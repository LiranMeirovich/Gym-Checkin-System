"""A parent's signature on an under-18's health form: submitting it
unsigned, checking in while it waits, the email and sending it again, which
link works, and signing. Names and addresses are made up."""

import email
import json
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from email.policy import default
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import email as mail
from app.core import parent_approvals
from app.core.activity_log import Action, Target
from app.core.config import get_settings
from app.core.customers import CustomerInactiveError
from app.core.db import get_engine
from app.core.gym_settings import load_gym_settings
from app.core.health_forms import (
    CURRENT_VERSION,
    FormField,
    FormState,
    FormVersionChangedError,
    InvalidHealthFormError,
    awaiting_parent,
    check_form,
    check_signing,
    forms_needing_doctor_note,
    health_form_status,
    save_form,
)
from app.core.models import (
    ActivityLogEntry,
    Customer,
    EmailOutcome,
    HealthForm,
    ParentForm,
    ParentFormEmail,
    StaffUser,
)
from app.core.parent_approvals import (
    PHONE_EMAILS_PER_ADDRESS,
    PHONE_EMAILS_PER_DAY,
    CheckedRequest,
    Delivery,
    LinkToSend,
    ResendRefusal,
    ResendRefusedError,
    SubmitRefusal,
    SubmitRefusedError,
    check_address,
    check_request,
    deliver,
    link_url,
    open_link,
    resend,
    sign,
    submit,
    waiting_for_parent,
)
from app.core.permissions import Role
from app.core.staff_sessions import hash_token
from tests.conftest import use_launch_month
from tests.test_health_forms import ALL_NO, SIGNATURE, filled

TODAY = date(2027, 3, 10)
LAST_DAY = date(2027, 12, 31)
# 20:00 in Israel on TODAY, when every email below is asked for.
NOW = datetime(2027, 3, 10, 18, 0, tzinfo=UTC)
SOON = TODAY + timedelta(days=1)
OVERDUE = TODAY + timedelta(days=2)
ADDRESS = "parent@example.com"
OTHER = "other@example.com"


@pytest.fixture
def db(migrated_db: Path) -> Iterator[Session]:
    with Session(get_engine()) as session:
        yield session


@pytest.fixture(autouse=True)
def clock(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(parent_approvals, "utc_now", lambda: NOW)


@pytest.fixture
def child(db: Session) -> Customer:
    customer = Customer(
        first_name="Noa",
        last_name="Levi",
        phone="+972501234567",
        date_of_birth=date(2012, 5, 1),
    )
    db.add(customer)
    db.commit()
    return customer


@pytest.fixture
def instructor(db: Session) -> StaffUser:
    staff = StaffUser(
        display_name="Gil",
        role=Role.INSTRUCTOR,
        pin_hash="$argon2id$v=19$m=65536,t=3,p=4$fake",
    )
    db.add(staff)
    db.commit()
    return staff


def a_request(**changes: object) -> CheckedRequest:
    fields: dict[str, object] = {
        "version": CURRENT_VERSION,
        "answers": dict(ALL_NO),
        "details": {},
        "gender": "female",
        "parent_email": "parent@example.com",
    }
    return check_request(**(fields | changes))


def signing(**changes: object) -> parent_approvals.CheckedSigning:
    fields: dict[str, object] = {
        "signer_name": "Dana Levi",
        "confirmed": True,
        "signature_png": SIGNATURE,
    }
    return check_signing(**(fields | changes))


def send(db: Session, child: Customer, **changes: object) -> LinkToSend:
    link = submit(db, child, a_request(**changes), today=TODAY)
    db.commit()
    return link


def set_outcome(db: Session, link: LinkToSend, outcome: EmailOutcome) -> None:
    link.email.outcome = outcome
    db.commit()


def state(db: Session, customer: Customer, day: date = TODAY) -> FormState:
    return health_form_status(db, customer, day).state


# ── Checking what the child sends ──────────────────────────────────────


def test_every_bad_field_is_named_at_once() -> None:
    with pytest.raises(InvalidHealthFormError) as refused:
        a_request(answers={}, gender="", parent_email="nobody")

    assert refused.value.fields == {
        FormField.ANSWERS,
        FormField.GENDER,
        FormField.PARENT_EMAIL,
    }


@pytest.mark.parametrize(
    "address",
    ["", "parent", "a@b", "a@example.com, b@example.com", "a@example.com\nBcc: b@c.co"],
)
def test_a_bad_address_is_refused(address: str) -> None:
    with pytest.raises(InvalidHealthFormError) as refused:
        a_request(parent_email=address)

    assert refused.value.fields == {FormField.PARENT_EMAIL}


def test_the_address_is_tidied() -> None:
    assert a_request(parent_email=" parent@example.com ").address == (
        "parent@example.com"
    )


def test_an_old_version_is_refused() -> None:
    with pytest.raises(FormVersionChangedError):
        a_request(version="1999-01")


# ── Submitting ─────────────────────────────────────────────────────────


def test_a_submitted_form_waits_without_a_signed_form(
    db: Session, child: Customer
) -> None:
    link = send(
        db, child, answers=ALL_NO | {"other": True}, details={"other": "a knee"}
    )

    form = db.scalars(select(ParentForm)).one()
    assert json.loads(form.answers_json) == {
        "answers": ALL_NO | {"other": True},
        "details": {"other": "a knee"},
        "gender": "female",
    }
    assert form.needs_doctor_note is True
    assert (form.filled_on, form.expires_on) == (TODAY, LAST_DAY)
    assert db.scalars(select(HealthForm)).all() == []

    email = db.scalars(select(ParentFormEmail)).one()
    assert email.address == "parent@example.com"
    assert email.staff_user_id is None
    # Only the hash is stored.
    assert email.token_hash == hash_token(link.token)
    assert link.token not in email.token_hash


def test_a_waiting_form_lets_the_child_in_until_its_last_day(
    db: Session, child: Customer
) -> None:
    assert state(db, child) is FormState.MISSING
    send(db, child)

    status = health_form_status(db, child, TODAY)
    assert status.state is FormState.AWAITING_PARENT
    assert status.allows_check_in
    assert status.valid_until == LAST_DAY
    assert state(db, child, LAST_DAY) is FormState.AWAITING_PARENT
    assert state(db, child, LAST_DAY + timedelta(days=1)) is FormState.MISSING


def test_in_the_pilot_a_form_sent_earlier_no_longer_waits(
    db: Session, child: Customer, monkeypatch: pytest.MonkeyPatch
) -> None:
    link = send(db, child)
    use_launch_month(monkeypatch, "2027-04")

    assert state(db, child) is FormState.MISSING
    assert awaiting_parent(db, [child.id], TODAY) == set()
    assert waiting_for_parent(db, child, TODAY) is None
    assert open_link(db, link.token, TODAY) is None


def test_in_the_pilot_nothing_is_sent_to_a_parent(
    db: Session, child: Customer, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_launch_month(monkeypatch, "2027-04")

    with pytest.raises(SubmitRefusedError) as refused:
        submit(db, child, a_request(), today=date(2027, 3, 31))

    assert refused.value.refusal is SubmitRefusal.ADULT
    assert db.scalars(select(ParentForm)).all() == []


def test_from_the_launch_a_parent_signs_again(
    db: Session, child: Customer, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_launch_month(monkeypatch, "2027-03")

    send(db, child)

    assert state(db, child) is FormState.AWAITING_PARENT
    assert awaiting_parent(db, [child.id], TODAY) == {child.id}


def test_every_role_sees_it_waiting_but_the_phone_sees_valid(
    db: Session, child: Customer
) -> None:
    send(db, child)
    status = health_form_status(db, child, TODAY)

    assert {status.as_seen_by(role).state for role in Role} == {
        FormState.AWAITING_PARENT
    }
    assert status.as_entry_status().state is FormState.VALID


def test_an_adult_signs_for_themselves(db: Session, child: Customer) -> None:
    child.date_of_birth = date(2009, 3, 10)
    db.commit()

    with pytest.raises(SubmitRefusedError) as refused:
        submit(db, child, a_request(), today=TODAY)

    assert refused.value.refusal is SubmitRefusal.ADULT


def test_an_inactive_customer_is_refused(db: Session, child: Customer) -> None:
    child.active = False
    db.commit()

    with pytest.raises(CustomerInactiveError):
        submit(db, child, a_request(), today=TODAY)


def test_a_phone_cant_send_a_second_form_while_one_waits(
    db: Session, child: Customer
) -> None:
    link = send(db, child)

    with pytest.raises(SubmitRefusedError) as refused:
        submit(db, child, a_request(parent_email="other@example.com"), today=TODAY)

    assert refused.value.refusal is SubmitRefusal.ALREADY_WAITING
    assert open_link(db, link.token, TODAY) is not None


def test_staff_replace_a_waiting_form_and_its_link(
    db: Session, child: Customer, instructor: StaffUser
) -> None:
    old = send(db, child, answers=ALL_NO | {"stroke": True})

    new = submit(
        db,
        child,
        a_request(parent_email="other@example.com"),
        today=TODAY,
        by=instructor,
    )
    db.commit()

    assert open_link(db, old.token, TODAY) is None
    opened = open_link(db, new.token, TODAY)
    assert opened is not None
    assert opened.parent_form.needs_doctor_note is False
    assert opened.staff_user_id == instructor.id


def test_only_a_form_sent_by_staff_is_logged(
    db: Session, child: Customer, instructor: StaffUser
) -> None:
    send(db, child)
    assert db.scalars(select(ActivityLogEntry)).all() == []

    submit(db, child, a_request(), today=TODAY, by=instructor)

    entry = db.scalars(select(ActivityLogEntry)).one()
    assert (entry.action, entry.target_type, entry.target_id) == (
        Action.HEALTH_FORM_FILL_IN,
        Target.CUSTOMER,
        child.id,
    )
    # The address, never the answers.
    assert json.loads(entry.after_json or "") == {"parent_email": "parent@example.com"}


# ── The email ──────────────────────────────────────────────────────────


def in_outbox(folder: Path) -> list[email.message.EmailMessage]:
    return [
        email.message_from_bytes(path.read_bytes(), policy=default)
        for path in (folder / "outbox").glob("*.eml")
    ]


def test_the_email_has_the_link_and_no_answers(
    db: Session, child: Customer, isolated_env: Path
) -> None:
    # Whoever signs up types the name: it must not reach a stranger.
    child.first_name = "You won a prize"
    link = send(
        db, child, answers=ALL_NO | {"other": True}, details={"other": "a knee"}
    )

    deliver(link.email.id, link.token)

    (message,) = in_outbox(isolated_env)
    assert message["To"] == ADDRESS
    # A failed email's subject is logged: no names in it.
    assert "prize" not in message["Subject"]
    text = message.get_body(("plain",)).get_content()
    assert link_url(get_settings(), link.token) in text
    assert "ילדכם" in text
    assert "prize" not in text
    assert "Levi" not in text
    assert "knee" not in text
    db.rollback()  # A fresh look: deliver() wrote in its own session.
    assert link.email.outcome is EmailOutcome.SENT


@pytest.mark.parametrize(
    ("gym_name", "words"),
    [
        ("חדר כושר לדוגמה", "לאימונים בחדר כושר לדוגמה."),
        ("Example Gym", "לאימונים ב-Example Gym."),
        (None, "לאימונים בחדר הכושר."),
    ],
)
def test_the_email_names_the_gym_once(gym_name: str | None, words: str) -> None:
    assert words in parent_approvals.body(gym_name, "https://example.com/parent#x")


def test_the_email_shows_the_gyms_name_as_its_sender(
    db: Session, child: Customer, isolated_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = load_gym_settings(db).model_copy(update={"gym_name": "Example Gym"})
    monkeypatch.setattr(parent_approvals, "load_gym_settings", lambda _db: settings)
    link = send(db, child)

    deliver(link.email.id, link.token)

    (message,) = in_outbox(isolated_env)
    assert message["From"].addresses[0].display_name == "Example Gym"


def test_a_failed_email_is_recorded(
    db: Session, child: Customer, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(*_: object, **__: object) -> None:
        raise mail.EmailNotSentError("refused")

    monkeypatch.setattr(mail, "send", refuse)
    link = send(db, child)

    deliver(link.email.id, link.token)

    db.rollback()  # A fresh look: deliver() wrote in its own session.
    assert link.email.outcome is EmailOutcome.FAILED


def test_an_unexpected_error_is_recorded_as_failed_too(
    db: Session, child: Customer, monkeypatch: pytest.MonkeyPatch
) -> None:
    def break_down(*_: object, **__: object) -> None:
        raise RuntimeError("made up")

    monkeypatch.setattr(mail, "send", break_down)
    link = send(db, child)

    with pytest.raises(RuntimeError):
        deliver(link.email.id, link.token)

    db.rollback()  # A fresh look: deliver() wrote in its own session.
    assert link.email.outcome is EmailOutcome.FAILED


def already_sent(
    db: Session,
    child: Customer,
    count: int,
    *,
    address: str | None = None,
    at: datetime = NOW - timedelta(hours=1),
    outcome: EmailOutcome | None = EmailOutcome.SENT,
    by: StaffUser | None = None,
) -> None:
    """``count`` earlier emails, to ``address`` or each to its own, for an
    old form that no longer waits."""
    form = ParentForm(
        customer_id=child.id,
        form_version=CURRENT_VERSION,
        answers_json="{}",
        needs_doctor_note=False,
        filled_on=date(2026, 3, 10),
        expires_on=date(2026, 12, 31),
    )
    db.add(form)
    db.flush()
    db.add_all(
        ParentFormEmail(
            parent_form_id=form.id,
            address=address or f"parent{n}@example.com",
            token_hash=hash_token(f"{form.id}-{n}"),
            staff_user_id=None if by is None else by.id,
            created_at=at,
            outcome=outcome,
        )
        for n in range(count)
    )
    db.commit()


def test_past_the_daily_limit_the_form_waits_but_no_email_goes_out(
    db: Session, child: Customer, isolated_env: Path
) -> None:
    already_sent(db, child, PHONE_EMAILS_PER_DAY)

    link = send(db, child)
    deliver(link.email.id, link.token)

    assert in_outbox(isolated_env) == []
    db.rollback()  # A fresh look: deliver() writes in its own session.
    waiting = waiting_for_parent(db, child, TODAY)
    assert waiting is not None
    assert waiting.delivery is Delivery.FAILED
    assert waiting.may_resend
    assert state(db, child) is FormState.AWAITING_PARENT


def test_the_last_email_under_the_daily_limit_goes_out(
    db: Session, child: Customer, isolated_env: Path
) -> None:
    already_sent(db, child, PHONE_EMAILS_PER_DAY - 1)

    link = send(db, child)
    deliver(link.email.id, link.token)

    assert len(in_outbox(isolated_env)) == 1


@pytest.mark.parametrize(("earlier", "held_back"), [(4, False), (5, True)])
def test_one_address_has_its_own_daily_limit(
    db: Session, child: Customer, earlier: int, held_back: bool
) -> None:
    already_sent(db, child, earlier, address=ADDRESS.upper())

    link = send(db, child)

    assert (link.email.outcome is EmailOutcome.FAILED) is held_back


def test_an_email_still_going_out_counts(db: Session, child: Customer) -> None:
    already_sent(db, child, PHONE_EMAILS_PER_DAY, outcome=None)

    assert send(db, child).email.outcome is EmailOutcome.FAILED


def test_a_failed_email_counts(db: Session, child: Customer) -> None:
    already_sent(db, child, PHONE_EMAILS_PER_DAY, outcome=EmailOutcome.FAILED)

    assert send(db, child).email.outcome is EmailOutcome.FAILED


@pytest.mark.parametrize(
    ("earlier", "held_back"),
    [
        ("parent+1@example.com", True),
        ("Parent+a+b@Example.com", True),
        ("parents@example.com", False),
        ("parent@example.org", False),
    ],
)
def test_a_plus_tag_is_the_same_address(
    db: Session, child: Customer, earlier: str, held_back: bool
) -> None:
    already_sent(db, child, PHONE_EMAILS_PER_ADDRESS, address=earlier)

    link = send(db, child)

    assert (link.email.outcome is EmailOutcome.FAILED) is held_back
    assert link.email.address == ADDRESS


def test_old_emails_and_staffs_dont_count(
    db: Session, child: Customer, instructor: StaffUser
) -> None:
    already_sent(db, child, PHONE_EMAILS_PER_DAY, at=NOW - timedelta(hours=24))
    already_sent(db, child, PHONE_EMAILS_PER_DAY, by=instructor)

    assert send(db, child).email.outcome is None


def test_staff_send_past_the_daily_limit(
    db: Session, child: Customer, instructor: StaffUser, isolated_env: Path
) -> None:
    already_sent(db, child, PHONE_EMAILS_PER_DAY, address=ADDRESS)
    assert send(db, child).email.outcome is EmailOutcome.FAILED

    link = resend(db, child, ADDRESS, today=TODAY, by=instructor)
    db.commit()
    deliver(link.email.id, link.token)

    assert len(in_outbox(isolated_env)) == 1


def test_a_phone_sending_again_is_limited_too(
    db: Session, child: Customer, monkeypatch: pytest.MonkeyPatch
) -> None:
    send(db, child)
    other = Customer(
        first_name="Adi",
        last_name="Cohen",
        phone="+972507654321",
        date_of_birth=date(2012, 5, 1),
    )
    db.add(other)
    db.flush()
    later = NOW + timedelta(days=2)
    monkeypatch.setattr(parent_approvals, "utc_now", lambda: later)
    already_sent(db, other, PHONE_EMAILS_PER_DAY, at=later - timedelta(hours=1))

    link = resend(db, child, ADDRESS, today=OVERDUE)

    assert link.email.outcome is EmailOutcome.FAILED


def test_the_token_comes_after_the_hash_sign(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GYM_ENVIRONMENT", "dev")
    get_settings.cache_clear()
    assert link_url(get_settings(), "abc") == "http://127.0.0.1:8001/parent#abc"

    monkeypatch.setenv("GYM_PUBLIC_HOSTNAME", "checkin.example.com")
    get_settings.cache_clear()
    assert link_url(get_settings(), "abc") == "https://checkin.example.com/parent#abc"


# ── Sending it again ───────────────────────────────────────────────────


def test_nothing_waits_without_a_form(db: Session, child: Customer) -> None:
    assert waiting_for_parent(db, child, TODAY) is None

    with pytest.raises(ResendRefusedError) as refused:
        resend(db, child, ADDRESS, today=TODAY)

    assert refused.value.refusal is ResendRefusal.NOT_WAITING


@pytest.mark.parametrize(
    ("age", "outcome", "delivery"),
    [
        (timedelta(0), None, Delivery.SENDING),
        (timedelta(minutes=11), None, Delivery.FAILED),
        (timedelta(0), EmailOutcome.SENT, Delivery.SENT),
        (timedelta(0), EmailOutcome.FAILED, Delivery.FAILED),
    ],
    ids=["going out", "cut off", "sent", "failed"],
)
def test_where_the_last_email_stands(
    db: Session,
    child: Customer,
    age: timedelta,
    outcome: EmailOutcome | None,
    delivery: Delivery,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    link = send(db, child)
    if outcome is not None:
        set_outcome(db, link, outcome)
    monkeypatch.setattr(parent_approvals, "utc_now", lambda: NOW + age)

    waiting = waiting_for_parent(db, child, TODAY)

    assert waiting is not None
    assert waiting.email.address == ADDRESS
    assert waiting.delivery is delivery
    assert waiting.may_resend is (delivery is Delivery.FAILED)


def test_an_email_is_overdue_from_the_second_day(db: Session, child: Customer) -> None:
    set_outcome(db, send(db, child), EmailOutcome.SENT)

    overdue = {}
    for day in (TODAY, SOON, OVERDUE):
        waiting = waiting_for_parent(db, child, day)
        assert waiting is not None
        overdue[day] = (waiting.overdue, waiting.may_resend)

    assert overdue == {
        TODAY: (False, False),
        SOON: (False, False),
        OVERDUE: (True, True),
    }


def test_the_phone_sends_again_only_when_overdue(db: Session, child: Customer) -> None:
    old = send(db, child)
    # Not even after a failure, or to another address: staff do that.
    set_outcome(db, old, EmailOutcome.FAILED)

    with pytest.raises(ResendRefusedError) as refused:
        resend(db, child, OTHER, today=SOON)
    assert refused.value.refusal is ResendRefusal.TOO_SOON

    new = resend(db, child, OTHER, today=OVERDUE)
    db.commit()

    assert new.email.parent_form_id == old.email.parent_form_id
    assert new.email.staff_user_id is None
    assert open_link(db, old.token, OVERDUE) is None
    assert open_link(db, new.token, OVERDUE) is not None
    # What a customer does isn't logged.
    assert db.scalars(select(ActivityLogEntry)).all() == []


def test_staff_correct_the_address_at_any_time(
    db: Session, child: Customer, instructor: StaffUser
) -> None:
    set_outcome(db, send(db, child), EmailOutcome.SENT)

    link = resend(db, child, OTHER, today=TODAY, by=instructor)
    db.commit()

    assert (link.email.address, link.email.staff_user_id) == (OTHER, instructor.id)
    entry = db.scalars(select(ActivityLogEntry)).one()
    assert (entry.action, entry.target_type, entry.target_id) == (
        Action.HEALTH_FORM_RESEND_TO_PARENT,
        Target.CUSTOMER,
        child.id,
    )
    assert json.loads(entry.before_json or "") == {"parent_email": ADDRESS}
    assert json.loads(entry.after_json or "") == {"parent_email": OTHER}


def test_staff_wait_before_sending_to_the_same_address(
    db: Session, child: Customer, instructor: StaffUser
) -> None:
    set_outcome(db, send(db, child), EmailOutcome.SENT)

    # The same address in capitals isn't a correction.
    with pytest.raises(ResendRefusedError) as refused:
        resend(db, child, ADDRESS.upper(), today=SOON, by=instructor)
    assert refused.value.refusal is ResendRefusal.TOO_SOON
    assert db.scalars(select(ActivityLogEntry)).all() == []

    assert resend(db, child, ADDRESS, today=OVERDUE, by=instructor).token


def test_staff_send_a_failed_email_again_at_once(
    db: Session, child: Customer, instructor: StaffUser
) -> None:
    set_outcome(db, send(db, child), EmailOutcome.FAILED)

    assert resend(db, child, ADDRESS, today=TODAY, by=instructor).token


def test_a_signed_form_isnt_sent_again(
    db: Session, child: Customer, instructor: StaffUser
) -> None:
    link = send(db, child)
    opened = open_link(db, link.token, TODAY)
    assert opened is not None
    sign(db, opened, signing(), today=TODAY)
    db.commit()

    assert waiting_for_parent(db, child, OVERDUE) is None
    with pytest.raises(ResendRefusedError) as refused:
        resend(db, child, OTHER, today=OVERDUE, by=instructor)
    assert refused.value.refusal is ResendRefusal.NOT_WAITING


def test_an_inactive_customers_form_isnt_sent_again(
    db: Session, child: Customer, instructor: StaffUser
) -> None:
    send(db, child)
    child.active = False
    db.commit()

    with pytest.raises(CustomerInactiveError):
        resend(db, child, OTHER, today=OVERDUE, by=instructor)


def test_a_bad_address_isnt_sent_to() -> None:
    with pytest.raises(InvalidHealthFormError) as refused:
        check_address("nobody")

    assert refused.value.fields == {FormField.PARENT_EMAIL}


# ── The link ───────────────────────────────────────────────────────────


def test_a_link_works_until_the_forms_last_day(db: Session, child: Customer) -> None:
    link = send(db, child)

    assert open_link(db, link.token, LAST_DAY) is not None
    assert open_link(db, link.token, LAST_DAY + timedelta(days=1)) is None


def test_an_unknown_token_opens_nothing(db: Session, child: Customer) -> None:
    link = send(db, child)

    assert open_link(db, "made-up", TODAY) is None
    # Nor does the stored hash, if a copy of the database leaked.
    assert open_link(db, link.email.token_hash, TODAY) is None


def test_an_inactive_customers_link_is_dead(db: Session, child: Customer) -> None:
    link = send(db, child)
    child.active = False
    db.commit()

    assert open_link(db, link.token, TODAY) is None


def test_only_the_newest_emails_link_works(db: Session, child: Customer) -> None:
    old = send(db, child)
    db.add(
        ParentFormEmail(
            parent_form_id=old.email.parent_form_id,
            address="other@example.com",
            token_hash=hash_token("newer"),
        )
    )
    db.commit()

    assert open_link(db, old.token, TODAY) is None
    assert open_link(db, "newer", TODAY) is not None


def test_a_form_signed_another_way_ends_the_wait(db: Session, child: Customer) -> None:
    link = send(db, child)
    # The birth date was wrong: the customer is an adult and signs.
    child.date_of_birth = date(1990, 5, 1)
    save_form(db, child, check_form(**filled()), today=TODAY)
    db.commit()

    assert state(db, child) is FormState.VALID
    assert open_link(db, link.token, TODAY) is None


def signed_as_an_adult(db: Session, child: Customer) -> None:
    """The child signed on TODAY under a wrong birth date, since corrected."""
    right = child.date_of_birth
    child.date_of_birth = date(1990, 5, 1)
    yes = check_form(**filled(answers=ALL_NO | {"heart_problems": True}))
    save_form(db, child, yes, today=TODAY)
    db.commit()
    assert state(db, child) is FormState.NEEDS_DOCTOR_NOTE
    child.date_of_birth = right
    db.commit()


def test_a_form_a_child_signed_as_an_adult_stops_counting(
    db: Session, child: Customer
) -> None:
    signed_as_an_adult(db, child)

    assert state(db, child) is FormState.MISSING
    assert not health_form_status(db, child, TODAY).allows_check_in
    # Nor is it in the manager's list of forms to review.
    assert forms_needing_doctor_note(db, TODAY) == []


def test_a_parent_signs_after_the_birth_date_is_corrected(
    db: Session, child: Customer
) -> None:
    signed_as_an_adult(db, child)

    link = send(db, child)
    assert state(db, child) is FormState.AWAITING_PARENT
    assert awaiting_parent(db, [child.id], TODAY) == {child.id}

    opened = open_link(db, link.token, TODAY)
    assert opened is not None
    sign(db, opened, signing(), today=TODAY)
    db.commit()
    assert state(db, child) is FormState.VALID
    assert awaiting_parent(db, [child.id], TODAY) == set()


@pytest.mark.parametrize(
    ("born", "counts"),
    [
        (date(2009, 3, 10), True),  # 18 on the signing day.
        (date(2009, 3, 11), False),  # 18 the day after.
    ],
)
def test_signing_for_yourself_counts_from_the_18th_birthday(
    db: Session, child: Customer, born: date, counts: bool
) -> None:
    signed_as_an_adult(db, child)
    child.date_of_birth = born
    db.commit()

    # Looked at later, when both are adults: the signing day decides.
    assert health_form_status(db, child, LAST_DAY).allows_check_in is counts


# ── Signing ────────────────────────────────────────────────────────────


def test_signing_makes_the_signed_form(db: Session, child: Customer) -> None:
    link = send(
        db, child, answers=ALL_NO | {"other": True}, details={"other": "a knee"}
    )
    later = TODAY + timedelta(days=5)
    opened = open_link(db, link.token, later)
    assert opened is not None

    form = sign(db, opened, signing(), today=later)
    db.commit()

    assert form.customer_id == child.id
    assert form.answers_json == opened.parent_form.answers_json
    assert form.form_version == CURRENT_VERSION
    assert (form.signer_name, form.signed_by_guardian) == ("Dana Levi", True)
    assert (form.signed_on, form.expires_on) == (later, LAST_DAY)
    assert form.document.startswith(b"%PDF-")
    # The address it was signed from stays with it.
    assert opened.health_form_id == form.id
    assert opened.address == "parent@example.com"


def test_a_signed_forms_link_stops_working(db: Session, child: Customer) -> None:
    link = send(db, child)
    opened = open_link(db, link.token, TODAY)
    assert opened is not None
    sign(db, opened, signing(), today=TODAY)
    db.commit()

    assert state(db, child) is FormState.VALID
    assert open_link(db, link.token, TODAY) is None
    # And it doesn't go back to waiting once the signed form expires.
    assert state(db, child, LAST_DAY + timedelta(days=1)) is FormState.MISSING
    with pytest.raises(SubmitRefusedError) as refused:
        submit(db, child, a_request(), today=TODAY)
    assert refused.value.refusal is SubmitRefusal.ALREADY_SIGNED


def test_a_yes_reaches_the_manager_only_once_signed(
    db: Session, child: Customer
) -> None:
    link = send(db, child, answers=ALL_NO | {"heart_problems": True})
    assert state(db, child) is FormState.AWAITING_PARENT
    assert forms_needing_doctor_note(db, TODAY) == []

    opened = open_link(db, link.token, TODAY)
    assert opened is not None
    form = sign(db, opened, signing(), today=TODAY)
    db.commit()

    assert state(db, child) is FormState.NEEDS_DOCTOR_NOTE
    assert [entry.form for entry in forms_needing_doctor_note(db, TODAY)] == [form]


def test_a_parent_signs_even_if_the_child_turned_18_meanwhile(
    db: Session, child: Customer
) -> None:
    child.date_of_birth = TODAY.replace(year=2009) + timedelta(days=1)
    db.commit()
    link = send(db, child)
    birthday = TODAY + timedelta(days=1)

    opened = open_link(db, link.token, birthday)
    assert opened is not None
    assert sign(db, opened, signing(), today=birthday).signed_by_guardian is True


def test_a_bad_signing_names_every_field() -> None:
    with pytest.raises(InvalidHealthFormError) as refused:
        signing(signer_name=" ", confirmed=False, signature_png=b"")

    assert refused.value.fields == {
        FormField.SIGNER_NAME,
        FormField.CONFIRMED,
        FormField.SIGNATURE,
    }
