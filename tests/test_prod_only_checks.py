"""Checks that apply in prod only (decisions 0046, 0050): each app answers
only to its own hostname through the tunnel, the admin app hides FastAPI's
API docs, and the staff cookie is Secure."""

from pathlib import Path

import pytest
from fastapi.responses import Response
from fastapi.testclient import TestClient

from app.admin.cloudflare_access import JWT_HEADER
from app.admin.main import app as admin_app
from app.admin.security import clear_session_cookie, set_session_cookie
from app.public.main import app as public_app
from tests.conftest import ADMIN_HOST, THROUGH_THE_TUNNEL, SignAccessToken, use_prod

ADMIN = "http://127.0.0.1:8000"
DOCS = ["/docs", "/docs/oauth2-redirect", "/redoc", "/openapi.json"]


@pytest.fixture
def prod(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    use_prod(monkeypatch, tmp_path)


@pytest.fixture
def dev(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GYM_ENVIRONMENT", "dev")


@pytest.mark.usefixtures("prod")
@pytest.mark.parametrize(
    "host",
    ["checkin.example.com", "CheckIn.Example.com", "127.0.0.1:8001", "localhost"],
)
def test_prod_public_app_answers_its_hostname_and_local_checks(host: str) -> None:
    client = TestClient(public_app, base_url="https://127.0.0.1:8001")

    response = client.get("/health", headers={"Host": host})

    assert response.status_code == 200


@pytest.mark.usefixtures("prod")
@pytest.mark.parametrize(
    "host",
    ["evil.example", "checkin.example.com.evil.example", "www.checkin.example.com"],
)
def test_prod_public_app_refuses_other_hostnames(host: str) -> None:
    client = TestClient(public_app, base_url="https://127.0.0.1:8001")

    response = client.get("/health", headers={"Host": host})

    assert response.status_code == 400


@pytest.mark.usefixtures("prod")
def test_prod_public_app_still_takes_a_tunnel_post() -> None:
    # The Host is checked first; the Origin is then compared with it.
    client = TestClient(public_app, **THROUGH_THE_TUNNEL)

    response = client.post(
        "/health",
        headers={
            "Origin": "https://checkin.example.com",
            "Sec-Fetch-Site": "same-origin",
        },
    )

    assert response.status_code == 405


@pytest.mark.usefixtures("dev")
def test_dev_public_app_answers_any_hostname() -> None:
    client = TestClient(public_app, base_url="http://127.0.0.1:8001")

    response = client.get("/health", headers={"Host": "evil.example"})

    assert response.status_code == 200


@pytest.mark.usefixtures("prod")
@pytest.mark.parametrize("path", DOCS)
def test_prod_admin_app_hides_the_api_docs(
    path: str, access_tokens: SignAccessToken
) -> None:
    # Even to someone through Cloudflare Access.
    client = TestClient(admin_app, base_url=ADMIN)

    assert client.get(path, headers={JWT_HEADER: access_tokens()}).status_code == 404


@pytest.mark.usefixtures("dev")
@pytest.mark.parametrize("path", ["/docs", "/openapi.json"])
def test_dev_admin_app_keeps_the_api_docs(path: str) -> None:
    client = TestClient(admin_app, base_url=ADMIN)

    assert client.get(path).status_code == 200


@pytest.mark.usefixtures("prod")
def test_prod_still_builds_the_spec_in_process() -> None:
    # The frontend's types come from the app object, not over HTTP.
    assert "/api/session" in admin_app.openapi()["paths"]


@pytest.mark.usefixtures("prod")
@pytest.mark.parametrize(
    "host", ["admin.example.com", "Admin.Example.com", "127.0.0.1:8000", "localhost"]
)
def test_prod_admin_app_answers_its_hostname_and_local_checks(host: str) -> None:
    client = TestClient(admin_app, base_url="https://127.0.0.1:8000")

    response = client.get("/health", headers={"Host": host})

    assert response.status_code == 200


@pytest.mark.usefixtures("prod")
@pytest.mark.parametrize(
    "host",
    [
        # The public app's name: the admin app is never reached through it.
        "checkin.example.com",
        "evil.example",
        "admin.example.com.evil.example",
        "www.admin.example.com",
    ],
)
def test_prod_admin_app_refuses_other_hostnames(host: str) -> None:
    client = TestClient(admin_app, base_url="https://127.0.0.1:8000")

    response = client.get("/health", headers={"Host": host})

    assert response.status_code == 400


@pytest.mark.usefixtures("prod")
def test_prod_admin_app_takes_a_post_through_the_tunnel(
    access_tokens: SignAccessToken,
) -> None:
    # The Host passes, then the browser's https Origin matches the request's
    # own scheme (uvicorn takes it from cloudflared's X-Forwarded-Proto).
    client = TestClient(
        admin_app, base_url="https://127.0.0.1:8000", headers={"Host": ADMIN_HOST}
    )

    response = client.post(
        "/health",
        headers={
            "Origin": f"https://{ADMIN_HOST}",
            "Sec-Fetch-Site": "same-origin",
            JWT_HEADER: access_tokens(),
        },
    )

    assert response.status_code == 405


@pytest.mark.usefixtures("dev")
@pytest.mark.parametrize("host", ["admin.example.com", "evil.example"])
def test_dev_admin_app_answers_only_local_names(host: str) -> None:
    # DNS rebinding: a page on another site pointing its name at 127.0.0.1.
    client = TestClient(admin_app, base_url=ADMIN)

    assert client.get("/health", headers={"Host": host}).status_code == 400
    assert client.get("/health", headers={"Host": "localhost"}).status_code == 200


@pytest.mark.usefixtures("prod")
def test_prod_staff_cookie_is_secure() -> None:
    response = Response()
    set_session_cookie(response, "made-up-token")
    clear_session_cookie(response)

    set_cookie, cleared = response.headers.getlist("set-cookie")
    for cookie in (set_cookie.lower(), cleared.lower()):
        assert "; secure" in cookie
        assert "httponly" in cookie
        assert "samesite=strict" in cookie


@pytest.mark.usefixtures("dev")
def test_dev_staff_cookie_is_not_secure() -> None:
    response = Response()
    set_session_cookie(response, "made-up-token")

    assert "secure" not in response.headers["set-cookie"].lower()
