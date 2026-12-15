"""The gym's logo, background and name, as the screens show them
(decision 0034).

The logo and the background are gym-specific, so they never go in the repo
(decisions 0006, 0034): each install keeps them in the git-ignored
``branding/`` folder in the project root, as ``branding/logo.jpg`` and
``branding/background.jpg`` (a tile the phone pages repeat behind
themselves). Both apps serve them from the same addresses,
``GET /branding/logo`` and ``GET /branding/background``, and both answer
``GET /api/branding`` with the gym's name and which of the two files exist,
so a screen shows the name in place of a missing logo and the plain page
colour without a background.

Neither needs a login: the lock screen, first-run setup and the phone's
link page show them before anyone is known, and the gym's name and logo
are on the wall anyway.
"""

from dataclasses import dataclass
from pathlib import Path

from fastapi import FastAPI, HTTPException, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.core.gym_settings import load_gym_settings

BRANDING_DIR = Path(__file__).resolve().parents[2] / "branding"
LOGO_FILE = "logo.jpg"
LOGO_ADDRESS = "/branding/logo"
BACKGROUND_FILE = "background.jpg"
BACKGROUND_ADDRESS = "/branding/background"


@dataclass(frozen=True)
class Branding:
    gym_name: str | None
    has_logo: bool
    has_background: bool


def _file_in(branding_dir: Path, name: str) -> Path | None:
    path = branding_dir / name
    return path if path.is_file() else None


def logo_path(branding_dir: Path) -> Path | None:
    """The logo file in ``branding_dir``, or None if there isn't one."""
    return _file_in(branding_dir, LOGO_FILE)


def background_path(branding_dir: Path) -> Path | None:
    """The background tile in ``branding_dir``, or None if there isn't one."""
    return _file_in(branding_dir, BACKGROUND_FILE)


def load_branding(db: Session, branding_dir: Path) -> Branding:
    """The gym's name (None before first-run setup) and whether the logo
    and background files exist."""
    return Branding(
        gym_name=load_gym_settings(db).gym_name,
        has_logo=logo_path(branding_dir) is not None,
        has_background=background_path(branding_dir) is not None,
    )


def serve_branding(app: FastAPI, branding_dir: Path) -> None:
    """Serve the logo and the background in ``branding_dir`` at
    ``LOGO_ADDRESS`` and ``BACKGROUND_ADDRESS`` from ``app``.

    Call it before ``serve_frontend()``, whose catch-all would answer in
    their place. A missing file is a 404. ``no-cache`` makes the browser
    check with the server (by its ETag) before using its copy, so a
    replaced file shows on the next load.
    """
    # Read on each request (here and by /api/branding), so the tests can
    # point it at a folder of their own.
    app.state.branding_dir = branding_dir

    @app.get(LOGO_ADDRESS, include_in_schema=False)
    def logo() -> FileResponse:
        return _jpeg(logo_path(app.state.branding_dir))

    @app.get(BACKGROUND_ADDRESS, include_in_schema=False)
    def background() -> FileResponse:
        return _jpeg(background_path(app.state.branding_dir))


def _jpeg(path: Path | None) -> FileResponse:
    if path is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    return FileResponse(
        path,
        media_type="image/jpeg",
        headers={
            "Cache-Control": "no-cache",
            "X-Content-Type-Options": "nosniff",
        },
    )
