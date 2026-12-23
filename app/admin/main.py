"""Admin app: the staff screens. Served only on 127.0.0.1:8000; staff reach
it through the tunnel at GYM_ADMIN_HOSTNAME, behind Cloudflare Access.

Run with: uvicorn app.admin.main:app --host 127.0.0.1 --port 8000
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.admin import security
from app.admin.api import activity_log as api_activity_log
from app.admin.api import auth as api_auth
from app.admin.api import backups as api_backups
from app.admin.api import branding as api_branding
from app.admin.api import card_partners as api_card_partners
from app.admin.api import checkins as api_checkins
from app.admin.api import customers as api_customers
from app.admin.api import groups as api_groups
from app.admin.api import health_forms as api_health_forms
from app.admin.api import opening_hours as api_opening_hours
from app.admin.api import paper_cards as api_paper_cards
from app.admin.api import phones as api_phones
from app.admin.api import plans as api_plans
from app.admin.api import prices as api_prices
from app.admin.api import reports as api_reports
from app.admin.api import settings as api_settings
from app.admin.api import setup as api_setup
from app.admin.api import staff as api_staff
from app.admin.api import wall_qr as api_wall_qr
from app.admin.cloudflare_access import CloudflareAccessMiddleware
from app.core import report_schedule
from app.core.branding import BRANDING_DIR, serve_branding
from app.core.http import (
    API_PREFIX,
    AdminHostMiddleware,
    DocsOnlyInDevMiddleware,
    LocalOnlyMiddleware,
    NoStoreMiddleware,
    SameOriginMiddleware,
    SecurityHeadersMiddleware,
)
from app.core.spa import FRONTEND_DIST, serve_frontend
from app.core.startup import lifespan


@asynccontextmanager
async def admin_lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Both apps' startup checks, then the admin app's scheduled job (the
    monthly report). Only here: the public app never runs it."""
    async with lifespan(app):
        report_schedule.start()
        try:
            yield
        finally:
            report_schedule.stop()


app = FastAPI(title="Gym admin", lifespan=admin_lifespan)
# The last one added runs first: the arriving address, then the Host, then
# Access's token, then the Origin (compared with the Host).
app.add_middleware(NoStoreMiddleware)
# /docs, /redoc and /openapi.json in dev only.
app.add_middleware(DocsOnlyInDevMiddleware)
app.add_middleware(SameOriginMiddleware)
# In prod, Cloudflare Access's signed token on every request but /health.
app.add_middleware(CloudflareAccessMiddleware)
# 127.0.0.1 and localhost, plus GYM_ADMIN_HOSTNAME in prod (decision 0046).
app.add_middleware(AdminHostMiddleware)
app.add_middleware(LocalOnlyMiddleware)
app.add_middleware(SecurityHeadersMiddleware)
security.install(app)
app.include_router(api_branding.router, prefix=API_PREFIX)
app.include_router(api_setup.router, prefix=API_PREFIX)
app.include_router(api_auth.router, prefix=API_PREFIX)
app.include_router(api_customers.router, prefix=API_PREFIX)
app.include_router(api_groups.router, prefix=API_PREFIX)
app.include_router(api_prices.router, prefix=API_PREFIX)
app.include_router(api_plans.router, prefix=API_PREFIX)
app.include_router(api_card_partners.router, prefix=API_PREFIX)
app.include_router(api_paper_cards.router, prefix=API_PREFIX)
app.include_router(api_phones.router, prefix=API_PREFIX)
app.include_router(api_health_forms.router, prefix=API_PREFIX)
app.include_router(api_health_forms.gym_router, prefix=API_PREFIX)
app.include_router(api_checkins.router, prefix=API_PREFIX)
app.include_router(api_checkins.gym_router, prefix=API_PREFIX)
app.include_router(api_staff.router, prefix=API_PREFIX)
app.include_router(api_activity_log.router, prefix=API_PREFIX)
app.include_router(api_settings.router, prefix=API_PREFIX)
app.include_router(api_reports.router, prefix=API_PREFIX)
app.include_router(api_backups.router, prefix=API_PREFIX)
app.include_router(api_wall_qr.router, prefix=API_PREFIX)
app.include_router(api_opening_hours.router, prefix=API_PREFIX)


@app.get("/health")
def health() -> dict[str, str]:
    """Liveness check (decision 0009)."""
    return {"status": "ok"}


# The gym's logo and background, from the install's git-ignored branding/
# folder.
serve_branding(app, BRANDING_DIR)

# Last: its catch-all answers every GET no route above claimed.
serve_frontend(app, FRONTEND_DIST / "admin")
