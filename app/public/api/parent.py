"""A parent reading and signing an under-18's health form, from the link in
the email (design doc: "Health form"; ``app.core.parent_approvals``).

No login: the link's random token is the key, sent in the body so it never
reaches a log. Opening the link changes nothing (mail programs open links
to check them); only ``sign`` does.

- ``POST /api/parent/form``: the form the child filled in, read-only.
- ``POST /api/parent/sign``: the parent's name, confirmation and signature.
  Makes the signed form and its PDF. 400 lists every bad field.

Both answer 404 ``link_not_valid`` when the link doesn't work, whatever the
reason: unknown, signed already, replaced by a newer one, or expired.
"""

from fastapi import APIRouter, status
from fastapi.responses import JSONResponse

from app.core.db import DbSession
from app.core.health_forms import (
    InvalidHealthFormError,
    check_signing,
    last_day,
    local_today,
)
from app.core.http import PNG_DATA_URL, data_url_bytes
from app.core.parent_approvals import open_link, sign, signing_page
from app.public.api.health_form import form_refused
from app.public.api.schemas import (
    AnsweredQuestion,
    HealthFormRefused,
    LinkNotValid,
    ParentFormPage,
    ParentLink,
    ParentSigned,
    ParentSigningRequest,
)

router = APIRouter(
    prefix="/parent", responses={status.HTTP_404_NOT_FOUND: {"model": LinkNotValid}}
)


@router.post("/form", response_model=ParentFormPage)
def form_to_sign(body: ParentLink, db: DbSession) -> ParentFormPage | JSONResponse:
    today = local_today()
    email = open_link(db, body.token, today)
    if email is None:
        return _not_valid()
    found = signing_page(db, email, today)
    page, form, filled_in = found.page, found.page.form, found.filled_in
    return ParentFormPage(
        title=form.title,
        customer_name=page.customer_name,
        date_of_birth=page.date_of_birth,
        phone=page.phone,
        gender=filled_in.gender,
        wording_note=form.wording_note,
        part_a_title=form.part_a_title,
        part_a_notes=list(page.part_a_notes),
        questions_intro=form.questions_intro,
        questions=[
            AnsweredQuestion(
                text=q.text,
                answer=filled_in.answers[q.key],
                details=filled_in.details.get(q.key),
            )
            for q in form.questions
        ],
        part_b_title=form.part_b_title,
        declaration=list(form.declaration),
        guardian_title=form.guardian_title,
        guardian_consent=found.consent,
        valid_until_if_signed=page.valid_until_if_signed,
    )


@router.post(
    "/sign",
    response_model=ParentSigned,
    responses={status.HTTP_400_BAD_REQUEST: {"model": HealthFormRefused}},
)
def sign_form(body: ParentSigningRequest, db: DbSession) -> ParentSigned | JSONResponse:
    # Before any database work: the transaction takes the write lock with
    # its first query (decision 0027).
    try:
        signing = check_signing(
            signer_name=body.signer_name,
            confirmed=body.confirmed,
            signature_png=data_url_bytes(body.signature, PNG_DATA_URL),
        )
    except InvalidHealthFormError as refused:
        return form_refused(refused)
    today = local_today()
    email = open_link(db, body.token, today)
    if email is None:
        return _not_valid()
    return ParentSigned(valid_until=last_day(sign(db, email, signing, today=today)))


def _not_valid() -> JSONResponse:
    return JSONResponse(LinkNotValid().model_dump(), status.HTTP_404_NOT_FOUND)
