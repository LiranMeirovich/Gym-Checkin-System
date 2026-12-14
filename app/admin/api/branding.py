"""``GET /api/branding``: the gym's name and whether there is a logo and a
background (decision 0034), so every screen can show the logo or the name,
and the background when there is one.

No login, like ``/api/lock-screen``: the lock screen and first-run setup
show it before anyone is logged in. The files themselves are ``/branding/logo``
and ``/branding/background`` (``app.core.branding.serve_branding``).
"""

from fastapi import APIRouter, Request

from app.admin.api.schemas import Branding
from app.core.branding import load_branding
from app.core.db import ReadOnlyDbSession

router = APIRouter()


@router.get("/branding")
def branding(request: Request, db: ReadOnlyDbSession) -> Branding:
    found = load_branding(db, request.app.state.branding_dir)
    return Branding(
        gym_name=found.gym_name,
        has_logo=found.has_logo,
        has_background=found.has_background,
    )
