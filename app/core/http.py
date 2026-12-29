"""HTTP plumbing both apps share: the ``/api`` prefix, the base of every API
answer, ``no-store`` on every API answer, the security headers on every
answer, refusing requests that arrive off 127.0.0.1, the hostname checks
(the admin app's always, the public app's in prod), the docs check in prod, the same-origin check on every unsafe request,
reading an image sent as a data URL, the date-of-birth field type, and
keeping query strings out of the access log.

Here rather than in ``app.admin`` so the public app, the one reachable
from the internet, never imports admin code.
"""

import base64
import binascii
import ipaddress
import logging
import re
from datetime import date
from typing import Annotated

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
)
from starlette.datastructures import Headers, MutableHeaders
from starlette.requests import Request
from starlette.responses import PlainTextResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.config import get_settings
from app.core.guest_hosts import clean_host_name

API_PREFIX = "/api"

# Methods that change something. GET and HEAD must never change anything.
UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


# What a browser sends for an image: a canvas's ``toDataURL()`` or a
# FileReader's ``readAsDataURL()``.
PNG_DATA_URL = "data:image/png;base64,"
JPEG_DATA_URL = "data:image/jpeg;base64,"


_ISO_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


def _iso_date_text(value: object) -> object:
    # Pydantic would also take a number (a Unix time) or a date-time with
    # a zero time; a date of birth is only ever "YYYY-MM-DD".
    if not (isinstance(value, str) and _ISO_DATE.fullmatch(value)):
        raise ValueError("a date is YYYY-MM-DD")
    return value


# A date of birth in a request: only "YYYY-MM-DD" text. Whether it's a
# believable one is app.core.customers' rule.
DateOfBirth = Annotated[date, BeforeValidator(_iso_date_text)]

# A guest's host in a request, in its stored form (app.core.guest_hosts'
# rule). The cap only keeps junk out.
HostName = Annotated[str, Field(max_length=200), AfterValidator(clean_host_name)]


def data_url_bytes(data_url: str, *prefixes: str) -> bytes:
    """The bytes inside a base64 data URL starting with one of
    ``prefixes``; empty when it isn't one, which the caller's image check
    then refuses. The bytes' real format is checked by that caller."""
    for prefix in prefixes:
        if data_url.startswith(prefix):
            try:
                return base64.b64decode(data_url.removeprefix(prefix), validate=True)
            except binascii.Error:
                return b""
    return b""


class Answer(BaseModel):
    """Base for response shapes. Fields with a default are always sent, so
    the generated TypeScript types mark them required, not optional."""

    model_config = ConfigDict(
        json_schema_mode_override="serialization",
        json_schema_serialization_defaults_required=True,
    )


class NoStoreMiddleware:
    """Marks every ``/api`` response ``Cache-Control: no-store``, errors
    included: they carry names, CSRF tokens and login answers, and after a
    lock or an unlink the browser must not have a copy to show."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not scope["path"].startswith(API_PREFIX + "/"):
            await self.app(scope, receive, send)
            return

        async def send_no_store(message: Message) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)["Cache-Control"] = "no-store"
            await send(message)

        await self.app(scope, receive, send_no_store)


# The content security policy of both React builds: everything comes from
# the app's own origin. Images also from data: (the signature canvas) and
# blob: (a health form PDF or doctor's note opened in a new tab, whose
# document inherits this policy). No plugins, no <base>, no framing.
CONTENT_SECURITY_POLICY = "; ".join(
    (
        "default-src 'self'",
        "script-src 'self'",
        "style-src 'self'",
        "img-src 'self' data: blob:",
        "font-src 'self'",
        "connect-src 'self'",
        "object-src 'none'",
        "base-uri 'none'",
        "form-action 'self'",
        "frame-ancestors 'none'",
    )
)

SECURITY_HEADERS = {
    "Content-Security-Policy": CONTENT_SECURITY_POLICY,
    # frame-ancestors' older twin, for browsers that predate it.
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    # Addresses can carry a search (the customer list) or a code path;
    # nothing is sent to another site, or even to this one.
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}

# HTTPS only, for a year. Prod only: a browser that saw it can't reach the
# hostname over plain http until it expires, and browsers ignore it on an
# http answer anyway, so it takes effect only through the tunnel's https.
STRICT_TRANSPORT_SECURITY = "max-age=31536000"


class SecurityHeadersMiddleware:
    """Adds ``SECURITY_HEADERS`` to every response, pages, API answers,
    assets and errors alike (decision 0050), and in prod
    ``Strict-Transport-Security``. Added last, so it wraps every other
    middleware and their refusals get the headers too."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        prod = get_settings().environment == "prod"

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in SECURITY_HEADERS.items():
                    headers[name] = value
                if prod:
                    headers["Strict-Transport-Security"] = STRICT_TRANSPORT_SECURITY
            await send(message)

        await self.app(scope, receive, send_with_headers)


logger = logging.getLogger(__name__)


class LocalOnlyMiddleware:
    """Refuses (403) any request that reached the app on an address other
    than the loopback one (decision 0050).

    Both apps must listen on 127.0.0.1 only: on the server, ``cloudflared``
    connects to them there, and nothing else should reach them. Nothing
    stops uvicorn being started with ``--host 0.0.0.0``, and the app can't
    see which address it was bound to, so this checks each request instead:
    ``scope["server"]`` is the local address the connection arrived on
    (not the client's), so a request over the gym's network or the
    internet is refused even then. The first refusal on each address logs
    an error naming it; later ones don't, so a flood of requests can't
    flood the log. A Unix socket has no address and only local processes
    can use it, so it passes.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self._logged: set[str] = set()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in ("http", "websocket") and not _arrived_locally(scope):
            address = scope["server"][0]
            if address not in self._logged:
                self._logged.add(address)
                logger.error(
                    "refused a request that arrived on %s: the app must listen "
                    "on 127.0.0.1 only (uvicorn --host 127.0.0.1); further "
                    "refusals on it aren't logged",
                    address,
                )
            response = PlainTextResponse("Served on 127.0.0.1 only", status_code=403)
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)


def _arrived_locally(scope: Scope) -> bool:
    server = scope.get("server")
    if server is None:
        return True
    try:
        address = ipaddress.ip_address(server[0])
    except ValueError:
        # Not an address at all; uvicorn always gives one.
        return False
    # 127.0.0.1 as an IPv6 socket sees it (::ffff:127.0.0.1), which
    # Python 3.12's is_loopback doesn't recognise.
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    return address.is_loopback


class PublicHostMiddleware:
    """In prod, refuses (400) a request to the public app whose ``Host``
    isn't the tunnel's hostname (``GYM_PUBLIC_HOSTNAME``), or ``127.0.0.1``
    / ``localhost`` for a check on the server itself (decision 0050).

    cloudflared passes the phone's ``Host`` on, so a real request names the
    gym's hostname; anything else didn't come through the tunnel. The
    allowed names are read from the settings on each request, since the app
    is imported (for the OpenAPI export, in tests) before any settings are
    loaded. Dev answers to any name.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        settings = get_settings()
        if scope["type"] in ("http", "websocket") and settings.environment == "prod":
            allowed = {settings.public_hostname, *LOCAL_HOSTS}
            if _host_name(scope) not in allowed:
                await _refuse_host(scope, receive, send)
                return
        await self.app(scope, receive, send)


class AdminHostMiddleware:
    """Refuses (400) a request to the admin app whose ``Host`` isn't one of
    its own names: ``127.0.0.1`` / ``localhost`` always, and in prod also
    the hostname staff reach it on through the tunnel
    (``GYM_ADMIN_HOSTNAME``, decision 0046).

    Binding to 127.0.0.1 keeps other machines out, but not DNS rebinding: a
    page on evil.example can point its name at 127.0.0.1 and send requests
    here as its "own" site. Those carry ``Host: evil.example``, so this
    refuses them. In prod it also refuses the public app's hostname: the
    admin app is reached only on its own name, behind Cloudflare Access.
    Read from the settings on each request, like ``PublicHostMiddleware``.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in ("http", "websocket"):
            settings = get_settings()
            allowed = set(LOCAL_HOSTS)
            if settings.environment == "prod":
                allowed.add(settings.admin_hostname)
            if _host_name(scope) not in allowed:
                await _refuse_host(scope, receive, send)
                return
        await self.app(scope, receive, send)


# The names a check on the server itself uses (the Docker health check).
LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost"})


def _host_name(scope: Scope) -> str:
    # The Host without its port, in lower case (the configured hostnames
    # are stored lower case).
    return Headers(scope=scope).get("host", "").split(":")[0].lower()


async def _refuse_host(scope: Scope, receive: Receive, send: Send) -> None:
    response = PlainTextResponse("Invalid host header", status_code=400)
    await response(scope, receive, send)


# FastAPI's generated API docs and the spec they read.
DOCS_PATHS = frozenset({"/docs", "/docs/oauth2-redirect", "/redoc", "/openapi.json"})


class DocsOnlyInDevMiddleware:
    """In prod, answers FastAPI's API docs with a 404 (decision 0050): once
    the admin app is reachable remotely they would show its whole route map
    to anyone, logged in or not. The spec is still built in-process for the
    frontend's types (``app.export_openapi``)."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] == "http"
            and scope["path"] in DOCS_PATHS
            and get_settings().environment == "prod"
        ):
            response = PlainTextResponse("Not Found", status_code=404)
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)


class SameOriginMiddleware:
    """Refuses (403) any unsafe request that doesn't come from a page of
    this app.

    Every POST, PUT, PATCH and DELETE must carry an ``Origin`` header
    naming this app itself, and, when the browser sends one,
    ``Sec-Fetch-Site: same-origin``. Browsers set both and pages can't fake
    them, so a form on another website is refused before any route runs.

    Behind the tunnel, ``cloudflared`` reaches the public app over plain
    http from 127.0.0.1 while the phone's ``Origin`` is ``https://...``.
    uvicorn trusts ``X-Forwarded-Proto`` from 127.0.0.1 by default
    (``--forwarded-allow-ips``), so the request's own scheme is https too
    and the two match.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] == "http"
            and scope["method"] in UNSAFE_METHODS
            and not _from_this_origin(Request(scope))
        ):
            response = PlainTextResponse("Cross-site request refused", status_code=403)
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)


def _from_this_origin(request: Request) -> bool:
    # A missing Origin is refused too: every browser this system supports
    # sends one on POST, so only a non-browser client or a stripped header
    # leaves it out.
    origin = request.headers.get("origin")
    if origin != f"{request.url.scheme}://{request.url.netloc}":
        return False
    site = request.headers.get("sec-fetch-site")
    return site is None or site == "same-origin"


# uvicorn's access log, one line per request.
ACCESS_LOGGER = "uvicorn.access"


class DropQueryStrings(logging.Filter):
    """Logs a request's path without its query string.

    Some GETs carry customer data in the query string (the customer list's
    search text is a name or a phone number), and real customer data never
    goes in a log. uvicorn's access record is ``(client, method, path with
    query, HTTP version, status)``; anything else passes untouched.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) == 5 and isinstance(args[2], str):
            record.args = (args[0], args[1], args[2].partition("?")[0], *args[3:])
        return True


def drop_query_strings_from_access_log() -> None:
    """Install ``DropQueryStrings`` on uvicorn's access logger, once. Called
    at startup, after uvicorn has set up its logging."""
    logger = logging.getLogger(ACCESS_LOGGER)
    if not any(isinstance(f, DropQueryStrings) for f in logger.filters):
        logger.addFilter(DropQueryStrings())
