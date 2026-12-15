"""``GET /api/branding``: the gym's name and whether there is a logo and a
background (decision 0034), so the phone pages can show the logo or the
name, and the background when there is one.

No device session needed: the link page shows it on a phone that isn't
linked yet. Only what's on the gym's wall anyway, nothing about anyone.
The files themselves are ``/branding/logo`` and ``/branding/background``
(``app.core.branding.serve_branding``).
"""

from fastapi import APIRouter, Request

from app.core.branding import load_branding
from app.core.db import ReadOnlyDbSession
from app.public.api.schemas import Branding

router = APIRouter()


@router.get("/branding")
def branding(request: Request, db: ReadOnlyDbSession) -> Branding:
    found = load_branding(db, request.app.state.branding_dir)
    return Branding(
        gym_name=found.gym_name,
        has_logo=found.has_logo,
        has_background=found.has_background,
    )
