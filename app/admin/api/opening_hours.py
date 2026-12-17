"""The week's opening hours as a picture (requested change 6). The hours
themselves are entered by a server command (``app/opening_hours.py``),
not here.

Owner and managers (``settings.edit``): the picture is managed from the
Settings screen.

- ``GET /api/opening-hours``: when the current picture was uploaded, or
  null.
- ``PUT /api/opening-hours/picture``: upload a new picture (a JPEG or PNG
  data URL), replacing the old one; logged. 400 ``invalid_image``.
- ``GET /api/opening-hours/picture``: the picture (a JPEG), for the
  screen's preview; 404 if there isn't one.

The phone gets the same picture from the public app.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response, status
from fastapi.responses import JSONResponse

from app.admin.api.schemas import (
    HoursPicture,
    HoursPictureRefused,
    HoursPictureRequest,
    NotLoggedIn,
)
from app.admin.security import StaffLogin, require_permission
from app.core import opening_hours
from app.core.clock import to_local
from app.core.db import DbSession
from app.core.doctor_notes import InvalidNoteImageError
from app.core.http import JPEG_DATA_URL, PNG_DATA_URL, data_url_bytes
from app.core.permissions import Permission

router = APIRouter(
    prefix="/opening-hours",
    responses={
        status.HTTP_401_UNAUTHORIZED: {"model": NotLoggedIn},
        status.HTTP_403_FORBIDDEN: {},
    },
)

CanEdit = Annotated[StaffLogin, Depends(require_permission(Permission.SETTINGS_EDIT))]


@router.get("")
def hours_picture(db: DbSession, _login: CanEdit) -> HoursPicture:
    uploaded_at = opening_hours.picture_uploaded_at(db)
    return HoursPicture(
        uploaded_at=None if uploaded_at is None else to_local(uploaded_at)
    )


@router.put(
    "/picture",
    response_model=HoursPicture,
    responses={status.HTTP_400_BAD_REQUEST: {"model": HoursPictureRefused}},
)
def upload_picture(
    body: HoursPictureRequest, db: DbSession, login: CanEdit
) -> HoursPicture | JSONResponse:
    # Before any database work: the transaction takes the write lock with
    # its first query (decision 0027).
    try:
        jpeg = opening_hours.check_picture(
            data_url_bytes(body.image, JPEG_DATA_URL, PNG_DATA_URL)
        )
    except InvalidNoteImageError:
        return JSONResponse(
            HoursPictureRefused().model_dump(), status.HTTP_400_BAD_REQUEST
        )
    uploaded_at = opening_hours.save_picture(db, jpeg, by=login.staff)
    return HoursPicture(uploaded_at=to_local(uploaded_at))


@router.get(
    "/picture",
    response_class=Response,
    responses={
        status.HTTP_200_OK: {"content": {"image/jpeg": {}}},
        status.HTTP_404_NOT_FOUND: {},
    },
)
def picture_image(db: DbSession, _login: CanEdit) -> Response:
    image = opening_hours.picture(db)
    if image is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    return Response(image, media_type="image/jpeg")
