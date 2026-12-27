"""A parent's signature on an under-18's health form (design doc: "Health
form").

1. The child fills in the form, without signing, and gives a parent's
   email (``submit()``). It's stored as a ``parent_forms`` row, and the
   email gets a link holding a random token.
2. While it waits, the child may check in: the form's status is
   ``AWAITING_PARENT`` (``app.core.health_forms.waiting_form()`` says which
   form that is), until 31 December of the year it was filled in.
3. The parent opens the link (``open_link()``) and signs (``sign()``).
   Only now is there a ``health_forms`` row with its PDF, dated the day
   the parent signed; a "yes" in it then waits for the manager like any
   other form. The email it was signed from stays tied to it.

The email is sent after the request that asked for it commits
(``deliver()``, decision 0027) and its outcome recorded. "Sent" means the
mail server took it; an address that doesn't exist usually bounces later,
to the sending account, and isn't noticed here. While the form waits, the
email can go out again (``resend()``): staff send it to another address at
any time, and to the same one once it failed or ``RESEND_AFTER_DAYS`` have
passed; the child's phone, only once those days have passed.

Anyone can sign up as an under-18 and type any address, so emails asked for
from phones have a daily limit, for the whole gym and for one address
(``_over_daily_limit()``). Past it the form is saved and the child may check
in as usual, but the email isn't sent: it's recorded as failed at once, and
staff, who have no limit, can send it again.

A link works until its form is signed, replaced by a newer one or past its
last day, or a newer email goes out for it. Every reason is the same
``None``, so a link never says what became of it.

Before the launch none of this happens: an under-18 signs like an adult,
and forms sent to a parent earlier no longer wait, so their links stop
working (``app.core.health_forms.in_pilot()``, decision 0071). Temporary.

Every function works inside the caller's transaction and never commits.
Tokens are stored only as hashes. What the child and the parent do isn't
logged; what staff do is.
"""

import secrets
from dataclasses import dataclass
from datetime import date, timedelta
from enum import StrEnum

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core import email as mail
from app.core.activity_log import Action, Target, record
from app.core.clock import to_local, utc_now
from app.core.config import Settings, get_settings
from app.core.customers import CustomerInactiveError
from app.core.db import IMMEDIATE, get_engine
from app.core.gym_settings import check_email, load_gym_settings
from app.core.health_forms import (
    CheckedAnswers,
    CheckedForm,
    CheckedSigning,
    FormField,
    FormPage,
    InvalidHealthFormError,
    add_signed_form,
    check_answers,
    counting_form,
    form_page,
    new_form_last_day,
    signed_by_guardian,
    waiting_form,
)
from app.core.models import (
    Customer,
    EmailOutcome,
    HealthForm,
    ParentForm,
    ParentFormEmail,
    StaffUser,
)
from app.core.staff_sessions import TOKEN_BYTES, hash_token

# The public app's page for the parent. The token goes after the "#", which
# browsers never send, so it reaches no server or proxy log.
SIGN_PATH = "/parent"
# Where links point in dev without a public hostname.
DEV_ORIGIN = "http://127.0.0.1:8001"

# How many of the gym's calendar days the parent gets before the child's
# phone asks again and staff may resend: sent on Monday, from Wednesday.
RESEND_AFTER_DAYS = 2
# A send takes at most a few times ``mail.TIMEOUT``. One with no outcome
# after this was cut off (the app stopped) and counts as failed.
SEND_LIFETIME = timedelta(minutes=10)

# How many emails phones may ask for in any ``DAILY_WINDOW``: far more than
# the gym's under-18s need, far fewer than would get its sending account,
# which sends the monthly report too, blocked.
PHONE_EMAILS_PER_DAY = 50
# To one address, so nobody can fill a stranger's inbox (``_inbox()``).
PHONE_EMAILS_PER_ADDRESS = 5
DAILY_WINDOW = timedelta(hours=24)


class SubmitRefusal(StrEnum):
    # The customer signs for themselves: 18 or over, or in the pilot.
    ADULT = "adult"
    # A signed form counts today; there's nothing to ask a parent for.
    ALREADY_SIGNED = "already_signed"
    # A form is waiting for a parent already. Only staff may replace it.
    ALREADY_WAITING = "already_waiting"


class SubmitRefusedError(ValueError):
    """Nothing was saved."""

    def __init__(self, refusal: SubmitRefusal) -> None:
        super().__init__(refusal.value)
        self.refusal = refusal


class ResendRefusal(StrEnum):
    # Nothing waits any more: signed meanwhile, or past its last day.
    NOT_WAITING = "not_waiting"
    # The last email is too recent to send the same again.
    TOO_SOON = "too_soon"


class ResendRefusedError(ValueError):
    """Nothing was sent."""

    def __init__(self, refusal: ResendRefusal) -> None:
        super().__init__(refusal.value)
        self.refusal = refusal


class Delivery(StrEnum):
    """What became of an email."""

    SENDING = "sending"
    SENT = "sent"
    FAILED = "failed"


@dataclass(frozen=True)
class Waiting:
    """A form waiting for a parent, and its last email."""

    form: ParentForm
    email: ParentFormEmail
    delivery: Delivery
    # ``RESEND_AFTER_DAYS`` have passed since the last email: the child's
    # phone asks again.
    overdue: bool

    @property
    def may_resend(self) -> bool:
        """Whether staff may send to the same address again now."""
        return self.overdue or self.delivery is Delivery.FAILED


@dataclass(frozen=True)
class CheckedRequest:
    """A form an under-18 filled in, and where its link goes."""

    filled_in: CheckedAnswers
    address: str


@dataclass(frozen=True)
class LinkToSend:
    """An email to send: its row, and the plain token for its link, which
    is never stored."""

    email: ParentFormEmail
    token: str


def check_request(
    *,
    version: str,
    answers: dict[str, bool],
    details: dict[str, str],
    gender: str,
    parent_email: str,
) -> CheckedRequest:
    """Check an under-18's filled-in form and the parent's address. Raises
    ``FormVersionChangedError``, or ``InvalidHealthFormError`` naming every
    bad field together."""
    bad: set[FormField] = set()
    try:
        filled_in = check_answers(
            version=version, answers=answers, details=details, gender=gender
        )
    except InvalidHealthFormError as refused:
        bad |= refused.fields
    try:
        address = check_address(parent_email)
    except InvalidHealthFormError as refused:
        bad |= refused.fields
    if bad:
        raise InvalidHealthFormError(bad)
    return CheckedRequest(filled_in, address)


def check_address(parent_email: str) -> str:
    """The parent's address, tidied, or ``InvalidHealthFormError``."""
    try:
        return check_email(parent_email)
    except ValueError:
        raise InvalidHealthFormError({FormField.PARENT_EMAIL}) from None


def submit(
    db: Session,
    customer: Customer,
    checked: CheckedRequest,
    *,
    today: date,
    by: StaffUser | None = None,
) -> LinkToSend:
    """Store the form ``customer`` filled in on ``today``, waiting for a
    parent, and return the email to send.

    ``by``: the staff member who opened the form on the desk PC (logged,
    with the address, never the answers). They may replace a form that's
    already waiting, to fix a wrong answer; its link stops working. None
    on the child's own phone, which can't: a phone never has more than one
    parent's email going out for a form.

    Raises ``CustomerInactiveError`` or ``SubmitRefusedError``.
    """
    if not customer.active:
        raise CustomerInactiveError("reactivate the customer first")
    if not signed_by_guardian(customer, today):
        raise SubmitRefusedError(SubmitRefusal.ADULT)
    if counting_form(db, customer, today) is not None:
        raise SubmitRefusedError(SubmitRefusal.ALREADY_SIGNED)
    if by is None and waiting_form(db, customer, today) is not None:
        raise SubmitRefusedError(SubmitRefusal.ALREADY_WAITING)

    filled_in = checked.filled_in
    form = ParentForm(
        customer_id=customer.id,
        form_version=filled_in.form.version,
        answers_json=filled_in.answers_json(),
        needs_doctor_note=filled_in.needs_doctor_note,
        filled_on=today,
        expires_on=new_form_last_day(today),
    )
    db.add(form)
    db.flush()
    if by is not None:
        record(
            db,
            by,
            Action.HEALTH_FORM_FILL_IN,
            Target.CUSTOMER,
            customer.id,
            after={"parent_email": checked.address},
        )
    return _new_link(db, form, checked.address, by=by)


def waiting_for_parent(db: Session, customer: Customer, today: date) -> Waiting | None:
    """The customer's form waiting for a parent on ``today`` and where its
    last email stands, or ``None``. Only reads."""
    form = waiting_form(db, customer, today)
    if form is None:
        return None
    email = newest_email(db, form)
    if email.outcome is not None:
        delivery = Delivery(email.outcome.value)
    elif utc_now() - email.created_at < SEND_LIFETIME:
        delivery = Delivery.SENDING
    else:
        delivery = Delivery.FAILED
    asked_on = to_local(email.created_at).date()
    return Waiting(
        form=form,
        email=email,
        delivery=delivery,
        overdue=today >= asked_on + timedelta(days=RESEND_AFTER_DAYS),
    )


def resend(
    db: Session,
    customer: Customer,
    address: str,
    *,
    today: date,
    by: StaffUser | None = None,
) -> LinkToSend:
    """A new email for the customer's waiting form, to ``address`` (from
    ``check_address()``). The earlier link stops working.

    ``by``: the staff member who asked (logged, with the addresses), who
    may send to a different address at any time and to the same one when
    ``Waiting.may_resend``. None on the child's own phone, which may only
    once the last email is overdue, whatever the address.

    Raises ``CustomerInactiveError`` or ``ResendRefusedError``.
    """
    if not customer.active:
        raise CustomerInactiveError("reactivate the customer first")
    waiting = waiting_for_parent(db, customer, today)
    if waiting is None:
        raise ResendRefusedError(ResendRefusal.NOT_WAITING)
    if by is None:
        allowed = waiting.overdue
    else:
        corrected = address.lower() != waiting.email.address.lower()
        allowed = corrected or waiting.may_resend
    if not allowed:
        raise ResendRefusedError(ResendRefusal.TOO_SOON)
    if by is not None:
        record(
            db,
            by,
            Action.HEALTH_FORM_RESEND_TO_PARENT,
            Target.CUSTOMER,
            customer.id,
            before={"parent_email": waiting.email.address},
            after={"parent_email": address},
        )
    return _new_link(db, waiting.form, address, by=by)


def deliver(email_id: int, token: str) -> None:
    """Send the email ``email_id`` with its link and record the outcome,
    unless it was held back by the daily limit (an outcome already).
    Runs after the transaction that made it committed, in its own short
    ones, so a slow mail server never holds the write lock."""
    outcome = EmailOutcome.FAILED
    try:
        with Session(get_engine()) as db, db.begin():
            row = db.get_one(ParentFormEmail, email_id)
            if row.outcome is not None:
                return
            address = row.address
            gym_name = load_gym_settings(db).gym_name
            text = body(gym_name, link_url(get_settings(), token))
        mail.send([address], subject(gym_name), text, sender_name=gym_name)
        outcome = EmailOutcome.SENT
    except mail.EmailNotSentError:
        pass  # Logged by mail.send(); recorded as failed below.
    finally:
        engine = get_engine().execution_options(**{IMMEDIATE: True})
        with Session(engine) as db, db.begin():
            db.execute(
                update(ParentFormEmail)
                .where(
                    ParentFormEmail.id == email_id,
                    ParentFormEmail.outcome.is_(None),
                )
                .values(outcome=outcome)
            )


def link_url(settings: Settings, token: str) -> str:
    """The address of the page where the parent signs."""
    origin = (
        DEV_ORIGIN
        if settings.public_hostname is None
        else f"https://{settings.public_hostname}"
    )
    return f"{origin}{SIGN_PATH}#{token}"


def subject(gym_name: str | None) -> str:
    """Without the child's name: a failed email's subject is logged."""
    title = "נדרשת חתימת הורה על הצהרת בריאות"
    return title if gym_name is None else f"{title} – {gym_name}"


def body(gym_name: str | None, url: str) -> str:
    """The email's text: never an answer, nor that there was a "yes". Nor
    the child's name: whoever signed up typed it, so it could carry a
    message to a stranger in the gym's name."""
    if gym_name is None:
        gym = "בחדר הכושר"
    else:
        # The name alone: it often starts with "חדר כושר" already.
        hebrew = "א" <= gym_name[:1] <= "ת"
        gym = f"ב{gym_name}" if hebrew else f"ב-{gym_name}"
    return (
        "שלום,\n\n"
        f"התקבלה הצהרת בריאות עבור ילדכם לאימונים {gym}.\n"
        "למתאמנים מתחת לגיל 18 נדרשת חתימה של הורה.\n\n"
        "לקריאת ההצהרה ולחתימה:\n"
        f"{url}\n\n"
        "הקישור אישי ומציג פרטים רפואיים. אין להעביר אותו לאחרים.\n"
        "אם ההודעה הגיעה אליכם בטעות, אפשר להתעלם ממנה.\n"
    )


def open_link(db: Session, token: str, today: date) -> ParentFormEmail | None:
    """The email whose link holds ``token``, with its form, if the link
    still works on ``today``; ``None`` for every other reason. Only
    reads."""
    email = db.scalar(
        select(ParentFormEmail).where(ParentFormEmail.token_hash == hash_token(token))
    )
    if email is None:
        return None
    customer = email.parent_form.customer
    waiting = waiting_form(db, customer, today)
    if not customer.active or waiting is None or waiting.id != email.parent_form_id:
        return None
    return email if newest_email(db, waiting).id == email.id else None


@dataclass(frozen=True)
class SigningPage:
    """Everything the parent reads before signing."""

    page: FormPage
    filled_in: CheckedAnswers
    # Always there, unlike ``page.guardian_consent``: a parent signs even
    # if the child turned 18 while the form waited.
    consent: str


def signing_page(db: Session, email: ParentFormEmail, today: date) -> SigningPage:
    """The form behind ``email``, an ``open_link()`` answer: its wording,
    the child's details and the answers they gave."""
    waiting = email.parent_form
    page = form_page(db, waiting.customer, today, version=waiting.form_version)
    return SigningPage(
        page=page,
        filled_in=CheckedAnswers.stored(waiting.form_version, waiting.answers_json),
        consent=page.form.consent(page.customer_name),
    )


def sign(
    db: Session, email: ParentFormEmail, signing: CheckedSigning, *, today: date
) -> HealthForm:
    """A parent signs the form behind ``email``, an ``open_link()`` answer
    from the same transaction. The signed form has the answers the child
    gave, on the version they were given on, and counts from ``today``."""
    waiting = email.parent_form
    filled_in = CheckedAnswers.stored(waiting.form_version, waiting.answers_json)
    form = add_signed_form(
        db,
        waiting.customer,
        CheckedForm.of(filled_in, signing),
        today=today,
        # Even if the child turned 18 while it waited: a parent signed.
        guardian=True,
    )
    email.health_form_id = form.id
    db.flush()
    return form


def signed_from(db: Session, forms: list[HealthForm]) -> dict[int, str]:
    """The address each of ``forms`` was signed from, by the form's id;
    only those a parent signed from an email. For the manager, should the
    gym need to check it's really the parent's."""
    rows = db.execute(
        select(ParentFormEmail.health_form_id, ParentFormEmail.address).where(
            ParentFormEmail.health_form_id.in_([form.id for form in forms])
        )
    )
    return {form_id: address for form_id, address in rows if form_id is not None}


def newest_email(db: Session, form: ParentForm) -> ParentFormEmail:
    """The last email sent for ``form``. Every form has at least one."""
    return db.scalars(
        select(ParentFormEmail)
        .where(ParentFormEmail.parent_form_id == form.id)
        .order_by(ParentFormEmail.id.desc())
        .limit(1)
    ).one()


def _new_link(
    db: Session, form: ParentForm, address: str, *, by: StaffUser | None
) -> LinkToSend:
    """A new email for ``form``. Being the newest, it takes over from any
    earlier one. One a phone asks for past the daily limit is failed from the
    start, and ``deliver()`` leaves it alone."""
    held_back = by is None and _over_daily_limit(db, address)
    token = secrets.token_urlsafe(TOKEN_BYTES)
    email = ParentFormEmail(
        parent_form_id=form.id,
        address=address,
        token_hash=hash_token(token),
        staff_user_id=None if by is None else by.id,
        created_at=utc_now(),
        outcome=EmailOutcome.FAILED if held_back else None,
    )
    db.add(email)
    db.flush()
    return LinkToSend(email, token)


def _over_daily_limit(db: Session, address: str) -> bool:
    """Whether phones have already asked for as many emails as they may in
    the last ``DAILY_WINDOW``, in all or to ``address``. Every one counts,
    failed and held back too: a mail server that refuses them must not be
    tried without end. Staff's don't count."""
    recent = db.scalars(
        select(ParentFormEmail.address)
        .where(
            ParentFormEmail.staff_user_id.is_(None),
            ParentFormEmail.created_at > utc_now() - DAILY_WINDOW,
        )
        .limit(PHONE_EMAILS_PER_DAY)
    ).all()
    if len(recent) >= PHONE_EMAILS_PER_DAY:
        return True
    inbox = _inbox(address)
    to_this_one = sum(_inbox(earlier) == inbox for earlier in recent)
    return to_this_one >= PHONE_EMAILS_PER_ADDRESS


def _inbox(address: str) -> str:
    """``address`` without capitals or a "+tag": mail to ``name+1@`` usually
    reaches ``name@``. Only for counting; emails go to the address given."""
    name, _, domain = address.lower().rpartition("@")
    return f"{name.partition('+')[0]}@{domain}"
