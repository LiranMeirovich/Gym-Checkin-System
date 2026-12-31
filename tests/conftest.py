"""Shared test setup."""

import os
from collections.abc import Callable, Iterator
from datetime import timedelta
from pathlib import Path

import jwt
import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

from app.admin import cloudflare_access
from app.core import report_schedule
from app.core.clock import utc_now
from app.core.config import get_settings
from app.core.db import get_engine
from app.core.startup import ALEMBIC_INI

# How the public app is reached on the server: cloudflared connects to
# 127.0.0.1 over the tunnel's https and passes the phone's Host on. Both apps
# refuse a connection arriving on any other address (LocalOnlyMiddleware).
# Use as ``TestClient(public_app, **THROUGH_THE_TUNNEL)``.
TUNNEL_HOST = "checkin.example.com"
# The admin app's name through the tunnel, behind Cloudflare Access.
ADMIN_HOST = "admin.example.com"
# A made-up Cloudflare Access team and application (tests/test_cloudflare_access.py
# signs tokens for them with a throwaway key).
ACCESS_TEAM_DOMAIN = "example-gym.cloudflareaccess.com"
ACCESS_AUD = "cd" * 32
THROUGH_THE_TUNNEL = {
    "base_url": "https://127.0.0.1:8001",
    "headers": {"Host": TUNNEL_HOST},
}

# Every test's database is encrypted with this key, as in prod, unless the
# test removes GYM_DATABASE_KEY. Made up; real keys never appear in the repo.
TEST_DATABASE_KEY = "ab" * 32


@pytest.fixture(autouse=True)
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Run each test in an empty directory with no GYM_* variables but the
    test database key, so the developer's own .env or environment never
    leaks into a test. The cached settings and engine are reset around each
    test, so each test's database is a file in its own directory."""
    for name in list(os.environ):
        if name.startswith("GYM_"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("GYM_DATABASE_KEY", TEST_DATABASE_KEY)
    monkeypatch.chdir(tmp_path)
    get_settings.cache_clear()
    get_engine.cache_clear()
    yield tmp_path
    if get_engine.cache_info().currsize:
        get_engine().dispose()
    get_engine.cache_clear()
    get_settings.cache_clear()


def use_database_key(monkeypatch: pytest.MonkeyPatch, key: str | None) -> None:
    """Set or clear GYM_DATABASE_KEY, as a freshly started process would
    see it: the cached settings and engine are dropped."""
    if key is None:
        monkeypatch.delenv("GYM_DATABASE_KEY", raising=False)
    else:
        monkeypatch.setenv("GYM_DATABASE_KEY", key)
    if get_engine.cache_info().currsize:
        get_engine().dispose()
    get_engine.cache_clear()
    get_settings.cache_clear()


def use_launch_month(monkeypatch: pytest.MonkeyPatch, month: str) -> None:
    """Set GYM_LAUNCH_MONTH, the pre-launch pilot's switch (decision 0060),
    as a freshly started process would see it."""
    monkeypatch.setenv("GYM_LAUNCH_MONTH", month)
    get_settings.cache_clear()


def use_card_sales_from(monkeypatch: pytest.MonkeyPatch, month: str) -> None:
    """Set GYM_CARD_SALES_FROM, the first month punch cards are sold in, as
    a freshly started process would see it."""
    monkeypatch.setenv("GYM_CARD_SALES_FROM", month)
    get_settings.cache_clear()


def use_prod(monkeypatch: pytest.MonkeyPatch, folder: Path) -> None:
    """A complete, made-up prod config with its paths under ``folder``, as a
    freshly started process would load it. Nothing here is a real secret."""
    monkeypatch.setenv("GYM_ENVIRONMENT", "prod")
    monkeypatch.setenv("GYM_PUBLIC_HOSTNAME", TUNNEL_HOST)
    monkeypatch.setenv("GYM_ADMIN_HOSTNAME", ADMIN_HOST)
    monkeypatch.setenv("GYM_ACCESS_TEAM_DOMAIN", ACCESS_TEAM_DOMAIN)
    monkeypatch.setenv("GYM_ACCESS_AUD", ACCESS_AUD)
    monkeypatch.setenv("GYM_SECRET_KEY", "x" * 40)
    monkeypatch.setenv("GYM_BACKUP_PASSWORD", "not-a-real-backup-password-" + "x" * 8)
    monkeypatch.setenv("GYM_SMTP_HOST", "smtp.example.com")
    monkeypatch.setenv("GYM_SMTP_USER", "gym@example.com")
    monkeypatch.setenv("GYM_SMTP_PASSWORD", "not-a-real-password")
    monkeypatch.setenv("GYM_DATABASE_PATH", str(folder / "gym.db"))
    monkeypatch.setenv("GYM_REPORTS_DIR", str(folder / "reports"))
    monkeypatch.setenv("GYM_BACKUPS_DIR", str(folder / "backups"))
    get_settings.cache_clear()


# Signs a made-up Cloudflare Access token; keyword arguments replace or (as
# None) remove its claims. See ``access_tokens``.
type SignAccessToken = Callable[..., str]


@pytest.fixture
def access_tokens(monkeypatch: pytest.MonkeyPatch) -> Iterator[SignAccessToken]:
    """Stand in for Cloudflare Access: a throwaway RSA key served as the
    team's signing keys (no network), and a function signing tokens with
    it, by default valid ones for ``ACCESS_TEAM_DOMAIN`` and ``ACCESS_AUD``.
    The admin app needs one on every request in prod (decision 0046)."""
    from cryptography.hazmat.primitives.asymmetric import rsa

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key(), as_dict=True)
    jwk |= {"kid": "test-key", "alg": "RS256", "use": "sig"}
    monkeypatch.setattr(jwt.PyJWKClient, "fetch_data", lambda self: {"keys": [jwk]})
    cloudflare_access._keys.cache_clear()

    def sign(*, key: object = key, kid: str = "test-key", **claims: object) -> str:
        now = utc_now()
        payload: dict[str, object] = {
            "aud": [ACCESS_AUD],
            "iss": f"https://{ACCESS_TEAM_DOMAIN}",
            "iat": now,
            "exp": now + timedelta(hours=1),
            "email": "staff@example.com",
        }
        payload |= claims
        payload = {k: v for k, v in payload.items() if v is not None}
        return jwt.encode(payload, key, algorithm="RS256", headers={"kid": kid})

    yield sign
    cloudflare_access._keys.cache_clear()


@pytest.fixture(autouse=True)
def no_scheduled_jobs(monkeypatch: pytest.MonkeyPatch) -> None:
    """The admin app starts the report job's thread at startup; in tests it
    would generate and email last month on its own. Tests of the job call
    ``run_due()`` themselves (``tests/test_report_schedule.py``)."""
    monkeypatch.setattr(report_schedule, "start", lambda: None)
    monkeypatch.setattr(report_schedule, "stop", lambda: None)


@pytest.fixture
def alembic_config(monkeypatch: pytest.MonkeyPatch) -> Config:
    """Alembic's config, in dev mode. isolated_env runs each test in its own
    directory, so the default database path (gym.db) is a fresh file there."""
    monkeypatch.setenv("GYM_ENVIRONMENT", "dev")
    return Config(ALEMBIC_INI)


@pytest.fixture
def migrated_db(alembic_config: Config) -> Path:
    """A database upgraded to the newest migration, as the apps require.
    Returns its path."""
    command.upgrade(alembic_config, "head")
    return get_settings().database_path


# Takes the source of an ``upgrade()`` function, returns the revision id.
type AddMigration = Callable[[str], str]


@pytest.fixture
def add_test_migration(alembic_config: Config, tmp_path: Path) -> AddMigration:
    """Add a throwaway migration after the newest real one, from a temporary
    folder that ``alembic_config`` also reads. Nothing is written to
    migrations/versions."""
    folder = tmp_path / "test_versions"
    folder.mkdir()
    real_versions = ALEMBIC_INI.parent / "migrations" / "versions"
    alembic_config.set_main_option(
        "version_locations", os.pathsep.join([str(real_versions), str(folder)])
    )

    def add(upgrade_source: str) -> str:
        head = ScriptDirectory.from_config(alembic_config).get_current_head()
        (folder / "test_migration.py").write_text(
            "import sqlalchemy as sa\n"
            "from alembic import op\n\n"
            "revision = 'test_migration'\n"
            f"down_revision = {head!r}\n"
            "branch_labels = None\n"
            "depends_on = None\n"
            f"{upgrade_source}\n\n"
            "def downgrade() -> None:\n"
            "    pass\n",
            encoding="utf-8",
        )
        return "test_migration"

    return add
