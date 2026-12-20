"""The health form on the customer's phone (design doc: "Health form";
decisions 0004, 0031). Only a linked phone gets it; anything else is 401
``not_linked``, and the page shows the link form.

- ``GET /api/health-form``: the current form's wording and the customer's
  details, for the phone to show.
- ``POST /api/health-form``: an adult's filled-in form with its signature. The
  answer is the customer's health form status afterwards: ``valid``, even
  when an answer was "yes" (the manager reviews it, decision 0041). 400 lists every bad
  field; 409 means the form changed while the page was open, which is also
  the answer when the customer is under 18: a parent signs.
- ``POST /api/health-form/for-parent``: the form an under-18 filled in,
  unsigned, and a parent's email. The link goes out after the request
  (``app.core.parent_approvals``), and the status is ``valid`` already:
  the child may check in while it waits. 400 and 409 as above; a form
  that's waiting or signed already is left as it is.
- ``POST /api/health-form/for-parent/resend``: 2 days without a signature:
  the link again, to the same address or another. Nothing is sent if it
  isn't due any more (staff sent it, or the parent signed).

Filling in a form doesn't count as using the phone (``last_seen_at``); a
check-in does (``POST /api/check-in``).
"""

from contextlib import suppress

from fastapi import APIRouter, BackgroundTasks, Request, status
from fastapi.responses import JSONResponse

from app.core.db import DbSession
from app.core.health_forms import (
    FormVersionChangedError,
    InvalidHealthFormError,
    ParentSignsError,
    check_form,
    form_page,
    health_form_status,
    local_today,
    save_form,
)
from app.core.health_forms import HealthFormStatus as CoreStatus
from app.core.http import PNG_DATA_URL, data_url_bytes
from app.core.parent_approvals import (
    LinkToSend,
    ResendRefusedError,
    SubmitRefusal,
    SubmitRefusedError,
    check_address,
    check_request,
    deliver,
    resend,
    submit,
)
from app.public.api.schemas import (
    FormVersionChanged,
    HealthFormForParentRequest,
    HealthFormPage,
    HealthFormRefused,
    HealthFormRequest,
    HealthFormStatus,
    NotLinked,
    ParentEmail,
    Question,
)
from app.public.device import refuse_not_linked, this_device

router = APIRouter()

NOT_LINKED = {status.HTTP_401_UNAUTHORIZED: {"model": NotLinked}}


def status_answer(found: CoreStatus) -> HealthFormStatus:
    shown = found.as_entry_status()
    return HealthFormStatus(state=shown.state, valid_until=shown.valid_until)


@router.get("/health-form", response_model=HealthFormPage, responses=NOT_LINKED)
def health_form_page(request: Request, db: DbSession) -> HealthFormPage | JSONResponse:
    device = this_device(request, db)
    if device is None:
        return refuse_not_linked(request)
    page = form_page(db, device.customer, local_today())
    form = page.form
    return HealthFormPage(
        version=form.version,
        title=form.title,
        customer_name=page.customer_name,
        date_of_birth=page.date_of_birth,
        phone=page.phone,
        wording_note=form.wording_note,
        part_a_title=form.part_a_title,
        part_a_notes=list(page.part_a_notes),
        questions_intro=form.questions_intro,
        questions=[
            Question(key=q.key, text=q.text, has_details=q.has_details)
            for q in form.questions
        ],
        part_b_title=form.part_b_title,
        declaration=list(form.declaration),
        guardian_title=form.guardian_title,
        guardian_consent=page.guardian_consent,
        valid_until_if_signed=page.valid_until_if_signed,
    )


@router.post(
    "/health-form",
    response_model=HealthFormStatus,
    responses={
        **NOT_LINKED,
        status.HTTP_400_BAD_REQUEST: {"model": HealthFormRefused},
        status.HTTP_409_CONFLICT: {"model": FormVersionChanged},
    },
)
def sign_health_form(
    body: HealthFormRequest, request: Request, db: DbSession
) -> HealthFormStatus | JSONResponse:
    device = this_device(request, db)
    if device is None:
        return refuse_not_linked(request)
    try:
        checked = check_form(
            version=body.version,
            answers=body.answers,
            details=body.details,
            gender=body.gender,
            signer_name=body.signer_name,
            confirmed=body.confirmed,
            signature_png=data_url_bytes(body.signature, PNG_DATA_URL),
        )
    except FormVersionChangedError:
        return _form_changed()
    except InvalidHealthFormError as refused:
        return form_refused(refused)
    today = local_today()
    try:
        save_form(db, device.customer, checked, today=today)
    except ParentSignsError:
        # The page offers this only to adults.
        return _form_changed()
    return status_answer(health_form_status(db, device.customer, today))


@router.post(
    "/health-form/for-parent",
    response_model=HealthFormStatus,
    responses={
        **NOT_LINKED,
        status.HTTP_400_BAD_REQUEST: {"model": HealthFormRefused},
        status.HTTP_409_CONFLICT: {"model": FormVersionChanged},
    },
)
def send_to_parent(
    body: HealthFormForParentRequest,
    request: Request,
    db: DbSession,
    background: BackgroundTasks,
) -> HealthFormStatus | JSONResponse:
    device = this_device(request, db)
    if device is None:
        return refuse_not_linked(request)
    try:
        checked = check_request(
            version=body.version,
            answers=body.answers,
            details=body.details,
            gender=body.gender,
            parent_email=body.parent_email,
        )
    except FormVersionChangedError:
        return _form_changed()
    except InvalidHealthFormError as refused:
        return form_refused(refused)
    today = local_today()
    try:
        _send_later(background, submit(db, device.customer, checked, today=today))
    except SubmitRefusedError as refused:
        if refused.refusal is SubmitRefusal.ADULT:
            return _form_changed()
        # Waiting or signed already (a double tap, or another phone): the
        # child carries on.
    return status_answer(health_form_status(db, device.customer, today))


@router.post(
    "/health-form/for-parent/resend",
    response_model=HealthFormStatus,
    responses={
        **NOT_LINKED,
        status.HTTP_400_BAD_REQUEST: {"model": HealthFormRefused},
    },
)
def resend_to_parent(
    body: ParentEmail, request: Request, db: DbSession, background: BackgroundTasks
) -> HealthFormStatus | JSONResponse:
    device = this_device(request, db)
    if device is None:
        return refuse_not_linked(request)
    try:
        address = check_address(body.parent_email)
    except InvalidHealthFormError as refused:
        return form_refused(refused)
    today = local_today()
    # Refused when it isn't due any more: the child carries on.
    with suppress(ResendRefusedError):
        _send_later(background, resend(db, device.customer, address, today=today))
    return status_answer(health_form_status(db, device.customer, today))


def form_refused(refused: InvalidHealthFormError) -> JSONResponse:
    answer = HealthFormRefused(errors={field: "invalid" for field in refused.fields})
    return JSONResponse(answer.model_dump(), status.HTTP_400_BAD_REQUEST)


def _form_changed() -> JSONResponse:
    return JSONResponse(FormVersionChanged().model_dump(), status.HTTP_409_CONFLICT)


def _send_later(background: BackgroundTasks, link: LinkToSend) -> None:
    """Send the email once the request has committed (decision 0027)."""
    background.add_task(deliver, link.email.id, link.token)
