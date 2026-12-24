"""Public app: the customer check-in pages. Served on 127.0.0.1:8001 and
reachable from the internet through the tunnel, so it registers only
customer routes, never admin ones.

Run with: uvicorn app.public.main:app --host 127.0.0.1 --port 8001
"""

from fastapi import FastAPI

from app.core.branding import BRANDING_DIR, serve_branding
from app.core.http import (
    API_PREFIX,
    LocalOnlyMiddleware,
    NoStoreMiddleware,
    PublicHostMiddleware,
    SameOriginMiddleware,
    SecurityHeadersMiddleware,
)
from app.core.spa import FRONTEND_DIST, serve_frontend
from app.core.startup import lifespan
from app.public.api import branding as api_branding
from app.public.api import checkin as api_checkin
from app.public.api import health_form as api_health_form
from app.public.api import link as api_link
from app.public.api import opening_hours as api_opening_hours
from app.public.api import parent as api_parent

# FastAPI adds /docs, /redoc and /openapi.json by default. On the public app
# they would publish a map of every route to anyone, so they're turned off.
app = FastAPI(
    title="Gym check-in",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
    lifespan=lifespan,
)
app.add_middleware(NoStoreMiddleware)
# Without it, another website could post a link form from the customer's
# own phone.
app.add_middleware(SameOriginMiddleware)
# In prod, only the tunnel's hostname: checked before the Origin is compared
# with it.
app.add_middleware(PublicHostMiddleware)
# Only cloudflared, on 127.0.0.1, may reach it, even if started on 0.0.0.0.
app.add_middleware(LocalOnlyMiddleware)
# Last, so it wraps the others and their refusals get the headers too.
app.add_middleware(SecurityHeadersMiddleware)
app.include_router(api_branding.router, prefix=API_PREFIX)
app.include_router(api_link.router, prefix=API_PREFIX)
app.include_router(api_health_form.router, prefix=API_PREFIX)
app.include_router(api_parent.router, prefix=API_PREFIX)
app.include_router(api_checkin.router, prefix=API_PREFIX)
app.include_router(api_opening_hours.router, prefix=API_PREFIX)


@app.get("/health")
def health() -> dict[str, str]:
    """Liveness check (decision 0009). Must never return more than "ok"."""
    return {"status": "ok"}


# The gym's logo and background, from the install's git-ignored branding/
# folder.
serve_branding(app, BRANDING_DIR)

# Last: its catch-all answers every GET no route above claimed. The public
# build only: vite.config.ts keeps admin code out of it.
serve_frontend(app, FRONTEND_DIST / "public")
