"""Cloudflare Access's signed token, checked on every request to the admin
app in prod (decision 0055).

Staff reach the admin app through the tunnel at ``GYM_ADMIN_HOSTNAME``,
behind a Cloudflare Access application: Access asks for the staff
member's email login first, and then adds a token it signed to every
request it lets through (the ``Cf-Access-Jwt-Assertion`` header). The app
checks that token itself, as Cloudflare advises, so a mistake in the
Cloudflare dashboard (Access turned off, a tunnel route that skips it)
leaves the admin app closed instead of behind the staff PIN alone.

A valid token is signed with one of the team's current keys (fetched
from ``https://<team>/cdn-cgi/access/certs`` and cached), names this
Access application as its audience and the team as its issuer, and
hasn't expired. Nothing else in it is used: who did what is still the
staff member's own PIN login.

Dev skips the check (there is no Access on 127.0.0.1). ``/health`` is
exempt everywhere, for Docker's health check on the server itself.
"""

import logging
from functools import lru_cache

import jwt
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers
from starlette.responses import PlainTextResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.core.config import get_settings

logger = logging.getLogger(__name__)

# The header Access adds to every request it lets through.
JWT_HEADER = "cf-access-jwt-assertion"

# Docker's health check, made on the server without going through Access.
EXEMPT_PATHS = frozenset({"/health"})

# Access signs with RS256; any other algorithm named in a token is refused.
ALGORITHMS = ["RS256"]

# Clock difference allowed between Cloudflare and the server, in seconds.
LEEWAY_SECONDS = 60

# How long the fetched keys are reused before fetching them again, so a key
# Cloudflare stops publishing (rotated every few weeks, or revoked) stops
# being accepted within the hour. A token naming a key the app hasn't
# fetched yet fetches them again at once, unless they were fetched in the
# last 30 seconds (PyJWT's cooldown, against a flood of refetches): right
# after a rotation, staff may be refused for up to 30 seconds.
KEYS_LIFESPAN_SECONDS = 3600
KEYS_TIMEOUT_SECONDS = 10


class AccessKeysUnavailable(Exception):
    """Cloudflare's signing keys couldn't be fetched, so no token can be
    checked."""


@lru_cache(maxsize=1)
def _keys(certs_url: str) -> jwt.PyJWKClient:
    # Only the whole key set is cached, for KEYS_LIFESPAN_SECONDS. No
    # per-key cache (cache_keys): it has no time limit, so a key Cloudflare
    # retired would stay trusted until the app restarts.
    return jwt.PyJWKClient(
        certs_url,
        lifespan=KEYS_LIFESPAN_SECONDS,
        timeout=KEYS_TIMEOUT_SECONDS,
    )


def token_is_valid(token: str) -> bool:
    """Whether ``token`` is a current Access token for this team and
    application. Raises ``AccessKeysUnavailable`` if the keys can't be
    fetched. May fetch them over the network, so don't call it on the
    event loop."""
    settings = get_settings()
    issuer = f"https://{settings.access_team_domain}"
    try:
        key = _keys(f"{issuer}/cdn-cgi/access/certs").get_signing_key_from_jwt(token)
    except (jwt.PyJWKClientConnectionError, ValueError) as error:
        # Unreachable, or it answered with something that isn't JSON (an
        # error page): PyJWT passes json.load's ValueError on unwrapped.
        raise AccessKeysUnavailable from error
    except jwt.PyJWTError:
        # Not a token at all, or signed with a key the team doesn't have.
        return False
    try:
        jwt.decode(
            token,
            key.key,
            algorithms=ALGORITHMS,
            audience=settings.access_aud,
            issuer=issuer,
            leeway=LEEWAY_SECONDS,
            options={"require": ["exp", "aud", "iss"]},
        )
    except jwt.PyJWTError:
        return False
    return True


class CloudflareAccessMiddleware:
    """In prod, refuses (403) any request to the admin app, except
    ``/health``, that doesn't carry a valid Access token; 503 if the keys
    to check it with can't be fetched. Runs after the host check, before
    anything else looks at the request."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] in ("http", "websocket")
            and scope["path"] not in EXEMPT_PATHS
            and get_settings().environment == "prod"
        ):
            token = Headers(scope=scope).get(JWT_HEADER)
            try:
                allowed = token is not None and await run_in_threadpool(
                    token_is_valid, token
                )
            except AccessKeysUnavailable:
                logger.warning("Cloudflare Access's signing keys can't be fetched")
                response = PlainTextResponse(
                    "Cloudflare Access unavailable", status_code=503
                )
                await response(scope, receive, send)
                return
            if not allowed:
                response = PlainTextResponse(
                    "Cloudflare Access required", status_code=403
                )
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)
