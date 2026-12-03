"""The app's own log lines reach stderr (app/core/logs.py)."""

import logging
from collections.abc import Iterator

import pytest

from app.core import logs


@pytest.fixture
def app_logger() -> Iterator[logging.Logger]:
    """The ``app`` logger, put back as it was afterwards."""
    logger = logging.getLogger(logs.APP_LOGGER)
    handlers, level = list(logger.handlers), logger.level
    yield logger
    logger.handlers[:] = handlers
    logger.setLevel(level)


def _ours(logger: logging.Logger) -> list[logging.Handler]:
    return [h for h in logger.handlers if isinstance(h, logs._AppLogHandler)]


def test_info_lines_reach_stderr_with_time_level_and_source(
    app_logger: logging.Logger, capsys: pytest.CaptureFixture[str]
) -> None:
    app_logger.handlers[:] = [
        h for h in app_logger.handlers if h not in _ours(app_logger)
    ]
    logs.configure()

    logging.getLogger("app.core.backups").info("backup made: %s", "gym-backup-x.zip")

    line = capsys.readouterr().err.strip().splitlines()[-1]
    assert line.endswith("INFO app.core.backups: backup made: gym-backup-x.zip")
    # An ISO time in UTC first, e.g. 2026-12-01T13:02:43Z.
    assert line[19] == "Z" and line[10] == "T"


def test_configuring_twice_adds_one_handler(app_logger: logging.Logger) -> None:
    logs.configure()
    logs.configure()

    assert len(_ours(app_logger)) == 1
    assert app_logger.level == logging.INFO
