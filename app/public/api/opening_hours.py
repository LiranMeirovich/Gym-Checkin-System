"""``GET /api/opening-hours/picture``: the week's opening hours as a
picture (a JPEG) that staff uploaded (requested change 6); 404 if there
isn't one. The phone shows it on the "the gym is closed" screen and from
a link on its pages (``/api/branding`` says whether there is one).

No device session needed, like the logo: the hours are on the gym's wall
anyway, and a phone that isn't linked may want them too. ``/api`` answers
are ``no-store``, so a replaced picture shows on the next look.
"""

from fastapi import APIRouter, HTTPException, Response, status

from app.core.db import ReadOnlyDbSession
from app.core.opening_hours import picture

router = APIRouter()


@router.get(
    "/opening-hours/picture",
    response_class=Response,
    responses={
        status.HTTP_200_OK: {"content": {"image/jpeg": {}}},
        status.HTTP_404_NOT_FOUND: {},
    },
)
def hours_picture(db: ReadOnlyDbSession) -> Response:
    image = picture(db)
    if image is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    return Response(image, media_type="image/jpeg")
