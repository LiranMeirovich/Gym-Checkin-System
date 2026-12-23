"""Health forms: the official declaration's wording, checking a filled-in
form, how long a form lasts and whether a customer has a valid one (design
doc: "Health form"; decisions 0004, 0031, 0041, 0062).

The wording lives here, under a version, rather than in React: the server
has to know exactly what was signed to build the PDF snapshot, and old
versions stay here so their forms keep their meaning. A new official form
is a new version; ``CURRENT_VERSION`` is the one customers fill in.

A form with any "yes" answer counts and lets the customer in; it waits for
the manager's review, a doctor's note or their acceptance (decision 0041).

An under-18's form is signed by a parent from a link in an email
(``app.core.parent_approvals``). Until then it lets the child in too, as
``AWAITING_PARENT``. A form an under-18 signed themselves, seen once their
birth date is corrected, doesn't count (``_counts()``).

Before the launch (``in_pilot()``) an under-18 signs like an adult and no
form waits for a parent (decision 0071). Temporary: remove after the launch.
"""

import json
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from enum import StrEnum

from sqlalchemy import ColumnElement, Date, Select, case, exists, func, literal, select
from sqlalchemy.orm import Session

from app.core.activity_log import Action, Target, record
from app.core.clock import to_local, utc_now
from app.core.config import get_settings
from app.core.customers import CustomerInactiveError, display_phone
from app.core.gym_settings import load_gym_settings
from app.core.health_form_pdf import (
    InvalidSignatureError,
    SnapshotDetails,
    check_signature,
    is_printable,
    render_snapshot,
)
from app.core.models import (
    Customer,
    DoctorNote,
    HealthForm,
    HealthFormAcceptance,
    ParentForm,
    ParentFormEmail,
    StaffUser,
)
from app.core.months import Month
from app.core.permissions import Permission, Role, has_permission

# Under this age on the signing day, a parent or guardian signs.
ADULT_AGE = 18

SIGNER_NAME_MAX_LENGTH = 100
# The /expiring route lists forms ending this many days from today or
# sooner; no screen shows that list (decision 0041).
EXPIRING_WITHIN = timedelta(days=30)
DETAILS_MAX_LENGTH = 200


class Gender(StrEnum):
    """The form's gender question. Stored only in the form's answers."""

    MALE = "male"
    FEMALE = "female"


@dataclass(frozen=True)
class Question:
    """One yes/no question. ``has_details``: the form has a free-text
    "details" line after it."""

    key: str
    text: str
    has_details: bool = False


@dataclass(frozen=True)
class FormText:
    """Everything a version of the form says, in the order it's shown.
    ``{to_gym}`` in a paragraph becomes "to the gym <name>", the name
    from the gym settings."""

    version: str
    title: str
    # Under the personal details: the masculine wording covers everyone.
    wording_note: str
    part_a_title: str
    part_a_notes: tuple[str, ...]
    questions_intro: str
    questions: tuple[Question, ...]
    part_b_title: str
    declaration: tuple[str, ...]
    # For under-18s, signed by a parent; ``{customer_name}`` is the trainee.
    guardian_title: str
    guardian_consent: str

    def notes(self, gym_name: str | None) -> tuple[str, ...]:
        # As the official form words it: "לחדר כושר <name>". Before
        # first-run setup there's no name yet: "to the gym".
        to_gym = f"לחדר כושר {gym_name}" if gym_name else "לחדר הכושר"
        return tuple(note.format(to_gym=to_gym) for note in self.part_a_notes)

    def consent(self, customer_name: str) -> str:
        return self.guardian_consent.format(customer_name=customer_name)


# The gym's official health declaration (decision 0031), word for word
# except: the gym's name comes from settings, and the form's "valid for
# <year>" lines are replaced by the form's own expiry date where it's shown.
_FORM_2026_11 = FormText(
    version="2026-11",
    title="טופס הצהרת בריאות למתאמן בחדר כושר",
    wording_note="(האמור בשאלון מנוסח בלשון זכר מטעמי נוחות אך מיועד לשני המינים)",
    part_a_title="חלק א': שאלון רפואי",
    part_a_notes=(
        "אם התשובה על אחת מהשאלות, או יותר בחלק זה היא חיובית, אז יש להמציא"
        " {to_gym} גם תעודה רפואית מרופא לפיה הרופא מאשר כי אין סיכון"
        " לבריאותך באימון הכושר. מכון הכושר יקבל מתאמן שהמציא תעודה רפואית"
        " שלא עברו 3 חודשים מיום הנפקתה",
        "אם כל התשובות לשאלות בחלק זה הן שליליות – יש למלא ולחתום על ההצהרה בחלק ב'",
        "בכל מקרה של שינוי במצבך הרפואי, יש להתייעץ עם רופא לגבי המשך הפעילות"
        " בחדר הכושר ולעדכן את המאמנים על כך",
    ),
    questions_intro="האם הנך סובל או סבלת בעבר מ:",
    questions=(
        Question("chronic_illness", "מחלה כרונית"),
        Question("blood_pressure", "לחץ דם גבוה / נמוך"),
        Question("heart_problems", "בעיות לב"),
        Question("stroke", "שבץ"),
        Question("high_cholesterol", "כולסטרול גבוה"),
        Question("diabetes", "סוכרת"),
        Question("surgery_last_year", "ניתוח בשנה האחרונה"),
        Question("knee_ankle_problems", "בעיות ברכיים / קרסול"),
        Question("muscle_joint_pain", "כאבי שרירים / מפרקים"),
        Question("back_neck_problems", "בעיות גב / צוואר"),
        Question("osteoporosis", "אוסטיאופורוזיס"),
        Question("pregnancy", "הריון"),
        Question("difficulty_exercising", "קושי בזמן פעילות גופנית"),
        Question(
            "doctor_advised_no_exercise",
            "עצה מרופא להימנע מפעילות גופנית",
            has_details=True,
        ),
        Question("other", "אחר", has_details=True),
    ),
    part_b_title="חלק ב' - הצהרה",
    declaration=(
        "אני החתום מטה מצהיר כי קראתי והבנתי את כל השאלון שבחלק א' לטופס זה"
        " וכל התשובות שבטופס הן שליליות. אני מצהיר כי אני במצב פיזי טוב וכי"
        " אינני סובל מבעיה רפואית העלולה להתעורר כתוצאה מאימון כושר וכי אני"
        " מסוגל לעסוק באימון אקטיבי או פאסיבי.",
        "השתתפותי בפעילות הכושר הינה באחריותי הבלעדית ואין למאמן בחדר הכושר"
        " ו/או מי מטעמו אחריות לנזק גופני כלשהו העלול להיגרם מכך.",
    ),
    guardian_title="למתאמנים מתחת לגיל 18 נדרשת הסכמת הורים:",
    guardian_consent="אני מסכים כי {customer_name} יתאמן בחדר הכושר בכל סוג אימון.",
)

FORMS: dict[str, FormText] = {_FORM_2026_11.version: _FORM_2026_11}
CURRENT_VERSION = _FORM_2026_11.version


class FormField(StrEnum):
    """The fields a refused form can name."""

    ANSWERS = "answers"
    DETAILS = "details"
    GENDER = "gender"
    SIGNER_NAME = "signer_name"
    CONFIRMED = "confirmed"
    SIGNATURE = "signature"
    # An under-18's form only: where the link for the parent goes.
    PARENT_EMAIL = "parent_email"


class InvalidHealthFormError(ValueError):
    """One or more fields break their rule; ``fields`` lists all of them.
    Nothing was saved."""

    def __init__(self, fields: set[FormField]) -> None:
        super().__init__("invalid: " + ", ".join(sorted(fields)))
        self.fields = frozenset(fields)


class FormVersionChangedError(ValueError):
    """The form was filled in on a version that isn't current any more
    (the page was open while the form changed). Reload and fill it in
    again."""


class ParentSignsError(ValueError):
    """The customer is under 18: a parent signs, from the link in an email
    (``app.core.parent_approvals``). Nothing was saved."""


@dataclass(frozen=True)
class CheckedAnswers:
    """What the customer filled in, checked; not signed. ``details`` holds
    only the non-empty lines."""

    form: FormText
    answers: dict[str, bool]
    details: dict[str, str]
    gender: Gender

    @property
    def needs_doctor_note(self) -> bool:
        return any(self.answers.values())

    def answers_json_value(self) -> dict[str, object]:
        """What ``health_forms.answers_json`` holds."""
        return {
            "answers": self.answers,
            "details": self.details,
            "gender": self.gender.value,
        }

    def answers_json(self) -> str:
        return json.dumps(self.answers_json_value(), ensure_ascii=False)

    @classmethod
    def stored(cls, version: str, answers_json: str) -> "CheckedAnswers":
        """Read back what ``answers_json_value()`` stored, on the version it
        was filled in on."""
        value = json.loads(answers_json)
        return cls(
            form=FORMS[version],
            answers=value["answers"],
            details=value["details"],
            gender=Gender(value["gender"]),
        )


@dataclass(frozen=True)
class CheckedSigning:
    """What the signer added, checked."""

    signer_name: str
    # The clean copy from ``check_signature()``.
    signature_png: bytes


@dataclass(frozen=True)
class CheckedForm(CheckedAnswers):
    """A filled-in and signed form that passed every check, ready to be
    saved."""

    signer_name: str
    signature_png: bytes

    @classmethod
    def of(cls, filled_in: CheckedAnswers, signing: CheckedSigning) -> "CheckedForm":
        return cls(
            form=filled_in.form,
            answers=filled_in.answers,
            details=filled_in.details,
            gender=filled_in.gender,
            signer_name=signing.signer_name,
            signature_png=signing.signature_png,
        )


class FormState(StrEnum):
    VALID = "valid"
    # Signed with a "yes" answer and waiting for the manager: a doctor's
    # note or their acceptance. Lets the customer in meanwhile (0041).
    NEEDS_DOCTOR_NOTE = "needs_doctor_note"
    # An under-18's form, filled in but not yet signed by a parent. Lets
    # the child in meanwhile; a "yes" in it reaches the manager only once
    # it's signed.
    AWAITING_PARENT = "awaiting_parent"
    # Never signed, or the newest form has expired.
    MISSING = "missing"


@dataclass(frozen=True)
class HealthFormStatus:
    """What staff and the phone see. ``valid_until`` is the last day of
    the form that counts (also for ``NEEDS_DOCTOR_NOTE``), or for
    ``AWAITING_PARENT`` the last day it lets the child in unsigned;
    ``None`` when there is none."""

    state: FormState
    valid_until: date | None

    @property
    def allows_check_in(self) -> bool:
        """Any signed form that hasn't expired lets the customer in. One
        waiting for a doctor's note does too: the manager reviews it
        afterwards (decision 0041), and so does one waiting for a parent's
        signature. Only a missing or expired form blocks
        (decision 0004)."""
        return self.state is not FormState.MISSING

    def as_entry_status(self) -> "HealthFormStatus":
        """What the form means for getting in, for the customer's phone:
        one waiting for the manager's review (decision 0041) or for a
        parent's signature is simply valid."""
        if self.allows_check_in:
            return HealthFormStatus(FormState.VALID, self.valid_until)
        return self

    def as_seen_by(self, role: Role | str) -> "HealthFormStatus":
        """The status as a staff member with ``role`` sees it: only those
        who review forms (``health_forms.accept``) see one waiting for
        review; to the rest it's its entry status (decision 0041). One
        waiting for a parent shows to everyone."""
        if self.state is not FormState.NEEDS_DOCTOR_NOTE or has_permission(
            role, Permission.HEALTH_FORMS_ACCEPT
        ):
            return self
        return self.as_entry_status()


def expires_on(signed_on: date) -> date:
    """A form's last valid day: 31 December of the year it's signed, like
    the official form's "valid for <year>" (decision 0062). There's no
    carry-over: a form signed on 31 December lasts that one day. Each form
    stores its own ``expires_on``, so changing this never touches old
    forms."""
    return date(signed_on.year, 12, 31)


def launch_cut_off() -> date | None:
    """The last day a form signed before the launch counts: the day before
    the launch month (``GYM_LAUNCH_MONTH``, decision 0060) begins. Forms
    signed in the pilot were stored with a year from signing; this ends
    them at the launch without changing the rows (decision 0062). ``None``
    when the setting is unset. Temporary: remove after the launch."""
    launch_text = get_settings().launch_month
    if launch_text is None:
        return None
    launch = Month.parse(launch_text)
    return date(launch.year, launch.month, 1) - timedelta(days=1)


def in_pilot(day: date) -> bool:
    """Whether ``day`` is before the launch month (``launch_cut_off()``).
    Until then an under-18 signs their own form and none waits for a parent
    (decision 0071): the app's forms don't count yet, and everyone has a
    signed paper one. Always False when the setting is unset. Temporary:
    remove after the launch."""
    cut_off = launch_cut_off()
    return cut_off is not None and day <= cut_off


def last_day(form: HealthForm) -> date:
    """The form's last valid day: its stored ``expires_on``, or the launch
    cut-off for a form signed before the launch (``launch_cut_off()``).
    What the screens show; the PDF keeps the date it was signed with."""
    cut_off = launch_cut_off()
    if cut_off is not None and form.signed_on <= cut_off:
        return min(form.expires_on, cut_off)
    return form.expires_on


def new_form_last_day(signed_on: date) -> date:
    """The last day a form signed on ``signed_on`` will get: ``expires_on()``,
    cut off at the launch for a form signed before it. The same as
    ``last_day()`` of the saved form."""
    cut_off = launch_cut_off()
    if cut_off is not None and signed_on <= cut_off:
        return min(expires_on(signed_on), cut_off)
    return expires_on(signed_on)


def _last_day_column() -> ColumnElement[date]:
    """``last_day()`` in a query."""
    cut_off = launch_cut_off()
    if cut_off is None:
        return HealthForm.expires_on
    return case(
        (
            (HealthForm.signed_on <= cut_off) & (HealthForm.expires_on > cut_off),
            literal(cut_off, Date),
        ),
        else_=HealthForm.expires_on,
    )


def _counts(today: date) -> ColumnElement[bool]:
    """The form in the query may count on ``today``: it hasn't expired, and
    the right person signed it. One that a customer signed themselves while
    under 18, by the birth date we have now, never counts: it was signed
    under a wrong birth date, since corrected, and needs a parent. In the
    pilot an under-18 signs their own (``in_pilot()``), so those count."""
    signed_as_adult = (
        exists()
        .where(
            Customer.id == HealthForm.customer_id,
            # As ``signed_by_guardian()``: born on 29 February, 18 on 1 March.
            HealthForm.signed_on
            >= func.date(Customer.date_of_birth, f"+{ADULT_AGE} years"),
        )
        .correlate(HealthForm)
    )
    right_signer = HealthForm.signed_by_guardian | signed_as_adult
    cut_off = launch_cut_off()
    if cut_off is not None:
        right_signer |= HealthForm.signed_on <= cut_off
    return (_last_day_column() >= today) & right_signer


def signed_by_guardian(customer: Customer, signed_on: date) -> bool:
    """Whether a parent or guardian signs: the customer is under 18 on
    the signing day, and it isn't in the pilot (``in_pilot()``)."""
    if in_pilot(signed_on):
        return False
    born = customer.date_of_birth
    age = signed_on.year - born.year
    if (signed_on.month, signed_on.day) < (born.month, born.day):
        age -= 1
    return age < ADULT_AGE


def check_answers(
    *, version: str, answers: dict[str, bool], details: dict[str, str], gender: str
) -> CheckedAnswers:
    """Check what the customer fills in against the current version: every
    question answered, details only where the form has a line for them, and
    a gender. Details must be text the PDF can print exactly (Hebrew or
    Latin letters, digits, punctuation), so the signed record never loses
    or garbles them."""
    if version != CURRENT_VERSION:
        raise FormVersionChangedError(version)
    form = FORMS[version]
    keys = {question.key for question in form.questions}
    detail_keys = {q.key for q in form.questions if q.has_details}
    bad: set[FormField] = set()

    if set(answers) != keys or not all(type(v) is bool for v in answers.values()):
        bad.add(FormField.ANSWERS)

    cleaned_details = {key: text.strip() for key, text in details.items()}
    if not set(cleaned_details) <= detail_keys or any(
        len(text) > DETAILS_MAX_LENGTH or not is_printable(text)
        for text in cleaned_details.values()
    ):
        bad.add(FormField.DETAILS)

    if gender not in set(Gender):
        bad.add(FormField.GENDER)

    if bad:
        raise InvalidHealthFormError(bad)
    return CheckedAnswers(
        form=form,
        # In the form's order, so the stored JSON reads like the form.
        answers={q.key: answers[q.key] for q in form.questions},
        details={key: text for key, text in cleaned_details.items() if text},
        gender=Gender(gender),
    )


def check_signing(
    *, signer_name: str, confirmed: bool, signature_png: bytes
) -> CheckedSigning:
    """Check what the signer adds: a name the PDF can print, the
    confirmation box ticked and a usable signature image."""
    bad: set[FormField] = set()

    name = " ".join(signer_name.split())
    if not 1 <= len(name) <= SIGNER_NAME_MAX_LENGTH or not is_printable(name):
        bad.add(FormField.SIGNER_NAME)

    if confirmed is not True:
        bad.add(FormField.CONFIRMED)

    try:
        signature = check_signature(signature_png)
    except InvalidSignatureError:
        bad.add(FormField.SIGNATURE)

    if bad:
        raise InvalidHealthFormError(bad)
    return CheckedSigning(signer_name=name, signature_png=signature)


def check_form(
    *,
    version: str,
    answers: dict[str, bool],
    details: dict[str, str],
    gender: str,
    signer_name: str,
    confirmed: bool,
    signature_png: bytes,
) -> CheckedForm:
    """Check a form filled in and signed at once: ``check_answers()`` and
    ``check_signing()``, naming every bad field together."""
    bad: set[FormField] = set()
    try:
        filled_in = check_answers(
            version=version, answers=answers, details=details, gender=gender
        )
    except InvalidHealthFormError as refused:
        bad |= refused.fields
    try:
        signing = check_signing(
            signer_name=signer_name, confirmed=confirmed, signature_png=signature_png
        )
    except InvalidHealthFormError as refused:
        bad |= refused.fields
    if bad:
        raise InvalidHealthFormError(bad)
    return CheckedForm.of(filled_in, signing)


@dataclass(frozen=True)
class FormPage:
    """Everything shown when ``customer`` fills in the current form on
    ``today``: its wording (with the gym's name), their details from their
    record, and the parent's consent when a parent signs (else None)."""

    form: FormText
    customer_name: str
    date_of_birth: date
    # As shown, not as stored (``display_phone()``).
    phone: str
    part_a_notes: tuple[str, ...]
    guardian_consent: str | None
    # What the signed form's "valid until" will say if signed today.
    valid_until_if_signed: date


def form_page(
    db: Session, customer: Customer, today: date, *, version: str = CURRENT_VERSION
) -> FormPage:
    """The form for ``customer``, on the phone or at the desk: the current
    one, or for a parent to sign, the ``version`` it was filled in on."""
    form = FORMS[version]
    name = f"{customer.first_name} {customer.last_name}"
    return FormPage(
        form=form,
        customer_name=name,
        date_of_birth=customer.date_of_birth,
        phone=display_phone(customer.phone),
        part_a_notes=form.notes(load_gym_settings(db).gym_name),
        guardian_consent=(
            form.consent(name) if signed_by_guardian(customer, today) else None
        ),
        valid_until_if_signed=new_form_last_day(today),
    )


def local_today() -> date:
    """Today in Israel time: the day a form is signed or checked on."""
    return to_local(utc_now()).date()


def save_form(
    db: Session,
    customer: Customer,
    checked: CheckedForm,
    *,
    today: date,
    by: StaffUser | None = None,
) -> HealthForm:
    """Sign and store a checked form for ``customer`` on ``today``, with
    its PDF snapshot. Works in the caller's transaction and never commits.
    Raises ``ParentSignsError`` when a parent signs (an under-18, once the
    pilot is over), on the phone and at the desk alike, or ``CustomerInactiveError``.

    ``by``: the staff member who opened the form on the admin PC for the
    customer to sign there; logged as ``health_form.fill_in`` (never the
    answers). None on the customer's own phone, which isn't logged
    (decision 0031). The PDF is built inside the transaction (decision
    0031: moved out only if it proves slow).
    """
    if signed_by_guardian(customer, today):
        raise ParentSignsError("a parent signs for an under-18")
    form = add_signed_form(db, customer, checked, today=today, guardian=False)
    if by is not None:
        record(
            db,
            by,
            Action.HEALTH_FORM_FILL_IN,
            Target.HEALTH_FORM,
            form.id,
            after={"customer_id": customer.id},
        )
    return form


def add_signed_form(
    db: Session,
    customer: Customer,
    checked: CheckedForm,
    *,
    today: date,
    guardian: bool,
) -> HealthForm:
    """Store a form signed on ``today``, with its PDF. ``guardian``: a
    parent signed it. Not logged: the callers do that."""
    if not customer.active:
        raise CustomerInactiveError("reactivate the customer first")
    ends_on = new_form_last_day(today)
    document = render_snapshot(
        checked,
        SnapshotDetails(
            gym_name=load_gym_settings(db).gym_name,
            customer_name=f"{customer.first_name} {customer.last_name}",
            date_of_birth=customer.date_of_birth,
            phone=customer.phone,
            signed_on=today,
            expires_on=ends_on,
            signed_by_guardian=guardian,
        ),
        checked.signature_png,
    )
    form = HealthForm(
        customer_id=customer.id,
        form_version=checked.form.version,
        answers_json=checked.answers_json(),
        needs_doctor_note=checked.needs_doctor_note,
        signer_name=checked.signer_name,
        signed_by_guardian=guardian,
        signed_on=today,
        expires_on=ends_on,
        document=document,
    )
    db.add(form)
    db.flush()
    return form


def list_forms(db: Session, customer: Customer) -> list[HealthForm]:
    """Every form the customer has signed, newest first. The PDFs stay
    unloaded."""
    return list(
        db.scalars(
            select(HealthForm)
            .where(HealthForm.customer_id == customer.id)
            .order_by(HealthForm.signed_on.desc(), HealthForm.id.desc())
        )
    )


def form_of(db: Session, customer: Customer, form_id: int) -> HealthForm | None:
    """One of the customer's forms, or None if ``form_id`` isn't theirs."""
    form = db.get(HealthForm, form_id)
    return form if form is not None and form.customer_id == customer.id else None


def open_form_document(db: Session, form: HealthForm, *, by: StaffUser) -> bytes:
    """A form's PDF, for the manager. Every opening is written to the
    activity log (design doc: "Validity and access"); the caller checks
    ``health_forms.view_contents``."""
    record(db, by, Action.HEALTH_FORM_OPEN, Target.HEALTH_FORM, form.id)
    return form.document


def health_form_status(
    db: Session, customer: Customer, today: date
) -> HealthFormStatus:
    """The customer's health form on ``today`` (an Israel-local date): the
    status of ``counting_form()``, or without one, of the form waiting for
    a parent (``waiting_form()``)."""
    waiting = waiting_form(db, customer, today)
    if waiting is not None:
        return HealthFormStatus(FormState.AWAITING_PARENT, waiting.expires_on)
    return status_of(db, counting_form(db, customer, today))


def waiting_form(db: Session, customer: Customer, today: date) -> ParentForm | None:
    """The form waiting for a parent's signature on ``today``: the newest
    one the customer filled in, if it isn't signed, hasn't passed its last
    day, and no signed form counts. A signed form always comes first, so
    one signed another way (a corrected birth date made the customer an
    adult) ends the wait. In the pilot nothing waits (``in_pilot()``): the
    customer signs a new form themselves."""
    if in_pilot(today):
        return None
    if counting_form(db, customer, today) is not None:
        return None
    newest = db.scalar(
        select(ParentForm)
        .where(ParentForm.customer_id == customer.id)
        .order_by(ParentForm.id.desc())
        .limit(1)
    )
    if newest is None or newest.expires_on < today:
        return None
    signed = exists().where(
        ParentFormEmail.parent_form_id == newest.id,
        ParentFormEmail.health_form_id.is_not(None),
    )
    return None if db.scalar(select(signed)) else newest


def awaiting_parent(db: Session, customer_ids: Iterable[int], today: date) -> set[int]:
    """Which of these customers have a ``waiting_form()`` on ``today``, in
    one query, for a list of check-ins."""
    if in_pilot(today):
        return set()
    newest = (
        select(func.max(ParentForm.id))
        .where(ParentForm.customer_id.in_(set(customer_ids)))
        .group_by(ParentForm.customer_id)
    )
    signed = exists().where(
        ParentFormEmail.parent_form_id == ParentForm.id,
        ParentFormEmail.health_form_id.is_not(None),
    )
    counts = exists().where(
        HealthForm.customer_id == ParentForm.customer_id, _counts(today)
    )
    return set(
        db.scalars(
            select(ParentForm.customer_id).where(
                ParentForm.id.in_(newest),
                ParentForm.expires_on >= today,
                ~signed,
                ~counts,
            )
        )
    )


def counting_form(db: Session, customer: Customer, today: date) -> HealthForm | None:
    """The form that counts for ``customer`` on ``today``: the newest one
    that hasn't expired and the right person signed (``_counts()``), even if an older one has no "yes" (a newer "yes"
    means their health changed). ``None`` when there is none."""
    return db.scalars(
        select(HealthForm)
        .where(HealthForm.customer_id == customer.id, _counts(today))
        .order_by(HealthForm.signed_on.desc(), HealthForm.id.desc())
        .limit(1)
    ).first()


def status_of(db: Session, form: HealthForm | None) -> HealthFormStatus:
    """The status of the form that counts (``None``: missing). A form with
    a "yes" is valid once the manager has reviewed it: a doctor's note was
    added for it, or the manager accepted it (decision 0041)."""
    if form is None:
        return HealthFormStatus(FormState.MISSING, None)
    if form.needs_doctor_note and not is_reviewed(db, form):
        return HealthFormStatus(FormState.NEEDS_DOCTOR_NOTE, last_day(form))
    return HealthFormStatus(FormState.VALID, last_day(form))


@dataclass(frozen=True)
class CustomerForm:
    """A customer and the form that counts for them today."""

    customer: Customer
    form: HealthForm


def forms_needing_doctor_note(db: Session, today: date) -> list[CustomerForm]:
    """Active customers whose form that counts on ``today`` has a "yes"
    answer the manager hasn't reviewed yet: no doctor's note, not accepted
    (decision 0041). Oldest signature first: the longest wait at the top."""
    return _customer_forms(
        db,
        _counting_forms(today)
        .where(HealthForm.needs_doctor_note, ~_reviewed())
        .order_by(HealthForm.signed_on, HealthForm.id),
    )


def forms_expiring(db: Session, today: date) -> list[CustomerForm]:
    """Active customers whose form that counts on ``today`` is valid and
    ends within ``EXPIRING_WITHIN`` (today included), soonest first. A
    customer who has already signed a newer form isn't listed: the newer
    one is the form that counts."""
    return _customer_forms(
        db,
        _counting_forms(today)
        .where(
            _last_day_column() <= today + EXPIRING_WITHIN,
            ~HealthForm.needs_doctor_note | _reviewed(),
        )
        .order_by(_last_day_column(), HealthForm.id),
    )


def _counting_forms(today: date) -> Select[tuple[HealthForm, Customer]]:
    """Each active customer's form that counts on ``today``, the same
    rule as ``counting_form()``: their newest one that ``_counts()``."""
    ranked = (
        select(
            HealthForm.id,
            func.row_number()
            .over(
                partition_by=HealthForm.customer_id,
                order_by=(HealthForm.signed_on.desc(), HealthForm.id.desc()),
            )
            .label("rank"),
        )
        .where(_counts(today))
        .subquery()
    )
    return (
        select(HealthForm, Customer)
        .join(ranked, ranked.c.id == HealthForm.id)
        .join(Customer, Customer.id == HealthForm.customer_id)
        .where(ranked.c.rank == 1, Customer.active)
    )


def _reviewed() -> ColumnElement[bool]:
    """The form in the query has been reviewed: it has a doctor's note, or
    the manager accepted it (``is_reviewed()`` in a query)."""
    return exists().where(DoctorNote.health_form_id == HealthForm.id) | exists().where(
        HealthFormAcceptance.health_form_id == HealthForm.id
    )


def _customer_forms(
    db: Session, query: Select[tuple[HealthForm, Customer]]
) -> list[CustomerForm]:
    return [CustomerForm(customer, form) for form, customer in db.execute(query)]


def is_reviewed(db: Session, form: HealthForm) -> bool:
    """Whether ``form`` no longer waits for the manager: staff added a
    doctor's note for it, or the manager accepted it (decision 0041)."""
    noted = exists().where(DoctorNote.health_form_id == form.id)
    accepted = exists().where(HealthFormAcceptance.health_form_id == form.id)
    return bool(db.scalar(select(noted | accepted)))
