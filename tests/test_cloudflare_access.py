"""Cloudflare Access's signed token on the admin app (decision 0046): in
prod every request but /health needs a valid one; dev doesn't check."""

import json
import time
from datetime import timedelta
from pathlib import Path

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from app.admin import cloudflare_access
from app.admin.cloudflare_access import JWT_HEADER, token_is_valid
from app.admin.main import app as admin_app
from app.core.clock import utc_now
from tests.conftest import ADMIN_HOST, SignAccessToken, use_prod


@pytest.fixture
def prod(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    use_prod(monkeypatch, tmp_path)


@pytest.fixture
def client() -> TestClient:
    # Through the tunnel: https, the admin hostname.
    return TestClient(
        admin_app, base_url="https://127.0.0.1:8000", headers={"Host": ADMIN_HOST}
    )


@pytest.mark.usefixtures("prod")
def test_a_valid_token_passes(
    client: TestClient, access_tokens: SignAccessToken
) -> None:
    # The logo needs no login (and there's none here: 404), but in prod it
    # needs Access's token.
    response = client.get("/branding/logo", headers={JWT_HEADER: access_tokens()})

    assert response.status_code != 403


@pytest.mark.usefixtures("prod", "access_tokens")
@pytest.mark.parametrize("path", ["/", "/api/session", "/api/login", "/docs"])
def test_no_token_is_refused(client: TestClient, path: str) -> None:
    response = client.get(path)

    assert response.status_code == 403
    assert response.text == "Cloudflare Access required"


@pytest.mark.usefixtures("prod", "access_tokens")
def test_a_post_without_a_token_is_refused_before_the_origin_check(
    client: TestClient,
) -> None:
    response = client.post(
        "/api/login",
        headers={"Origin": f"https://{ADMIN_HOST}", "Sec-Fetch-Site": "same-origin"},
        json={},
    )

    assert response.status_code == 403
    assert response.text == "Cloudflare Access required"


@pytest.mark.usefixtures("prod", "access_tokens")
def test_health_needs_no_token(client: TestClient) -> None:
    # Docker's health check runs on the server, not through Access.
    response = client.get("/health", headers={"Host": "127.0.0.1"})

    assert response.status_code == 200


@pytest.mark.usefixtures("prod")
def test_a_good_token_is_valid(access_tokens: SignAccessToken) -> None:
    assert token_is_valid(access_tokens())


@pytest.mark.usefixtures("prod")
@pytest.mark.parametrize(
    "claims",
    [
        # Another Access application of the same team.
        {"aud": ["fedcba9876543210" * 4]},
        # Another team.
        {"iss": "https://other-team.cloudflareaccess.com"},
        # Expired, beyond the allowed clock difference.
        {"exp": utc_now() - timedelta(minutes=5)},
        # Missing claims Access always sends.
        {"exp": None},
        {"aud": None},
        {"iss": None},
    ],
)
def test_a_token_with_wrong_claims_is_refused(
    access_tokens: SignAccessToken, claims: dict[str, object]
) -> None:
    assert not token_is_valid(access_tokens(**claims))


@pytest.mark.usefixtures("prod")
def test_a_token_signed_with_another_key_is_refused(
    access_tokens: SignAccessToken,
) -> None:
    # Same key id, but not the team's key: the signature doesn't match.
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    assert not token_is_valid(access_tokens(key=other))


@pytest.mark.usefixtures("prod")
def test_a_token_naming_an_unknown_key_is_refused(
    access_tokens: SignAccessToken,
) -> None:
    assert not token_is_valid(access_tokens(kid="not-the-teams-key"))


@pytest.mark.usefixtures("prod", "access_tokens")
@pytest.mark.parametrize("token", ["", "not-a-token", "a.b.c"])
def test_garbage_is_refused(token: str) -> None:
    assert not token_is_valid(token)


@pytest.mark.usefixtures("prod", "access_tokens")
def test_an_unsigned_token_is_refused() -> None:
    token = jwt.encode(
        {"aud": "x", "iss": "y"},
        key=None,
        algorithm="none",
        headers={"kid": "test-key"},
    )

    assert not token_is_valid(token)


@pytest.mark.usefixtures("prod")
def test_unreachable_keys_answer_503(
    client: TestClient,
    access_tokens: SignAccessToken,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    token = access_tokens()

    def unreachable(self: jwt.PyJWKClient) -> object:
        raise jwt.PyJWKClientConnectionError("no network")

    monkeypatch.setattr(jwt.PyJWKClient, "fetch_data", unreachable)

    response = client.get("/", headers={JWT_HEADER: token})

    assert response.status_code == 503


@pytest.mark.usefixtures("prod")
def test_keys_that_arent_json_answer_503(
    client: TestClient,
    access_tokens: SignAccessToken,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # An error page instead of the keys: PyJWT's json.load raises ValueError.
    token = access_tokens()

    def error_page(self: jwt.PyJWKClient) -> object:
        raise json.JSONDecodeError("Expecting value", "<html>", 0)

    monkeypatch.setattr(jwt.PyJWKClient, "fetch_data", error_page)

    response = client.get("/", headers={JWT_HEADER: token})

    assert response.status_code == 503


@pytest.mark.usefixtures("prod")
def test_a_key_cloudflare_retires_stops_being_accepted(
    access_tokens: SignAccessToken,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The same key client throughout, with its key list kept 50 ms instead
    # of an hour.
    monkeypatch.setattr(cloudflare_access, "KEYS_LIFESPAN_SECONDS", 0.05)
    cloudflare_access._keys.cache_clear()
    token = access_tokens()
    assert token_is_valid(token)

    # Cloudflare now publishes only another key, and the key list expires.
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = jwt.algorithms.RSAAlgorithm.to_jwk(other.public_key(), as_dict=True)
    jwk |= {"kid": "new-key", "alg": "RS256", "use": "sig"}
    monkeypatch.setattr(jwt.PyJWKClient, "fetch_data", lambda self: {"keys": [jwk]})
    time.sleep(0.1)

    assert not token_is_valid(token)


def test_dev_checks_no_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GYM_ENVIRONMENT", "dev")
    client = TestClient(admin_app, base_url="http://127.0.0.1:8000")

    assert client.get("/health").status_code == 200
    assert client.get("/branding/logo").status_code != 403
