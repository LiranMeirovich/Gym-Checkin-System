"""The app's own log lines: where they go and what they look like.

uvicorn sets up only its own loggers, so without this the ``app.*``
loggers' INFO lines ("backup made", "old backups deleted") are dropped and
warnings print bare, with no time or level. ``configure()`` gives the
``app`` logger one handler on stderr, which ``docker compose logs`` shows;
Docker caps the logs' size (``compose.yaml``).

The app never logs customer data: report months, backup file names and
email subjects only. Keep it that way.
"""

import logging
import sys
import time

# Every module logs to ``logging.getLogger(__name__)``, under ``app``.
APP_LOGGER = "app"
FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"


class _AppLogHandler(logging.StreamHandler):
    """Marks the handler ``configure()`` adds, so a second call adds none."""


def configure() -> None:
    """Send the ``app`` logger's INFO and above to stderr, times in UTC.
    Called at startup by both apps; safe to call again."""
    logger = logging.getLogger(APP_LOGGER)
    logger.setLevel(logging.INFO)
    if any(isinstance(h, _AppLogHandler) for h in logger.handlers):
        return
    formatter = logging.Formatter(FORMAT, datefmt="%Y-%m-%dT%H:%M:%SZ")
    formatter.converter = time.gmtime
    handler = _AppLogHandler(sys.stderr)
    handler.setFormatter(formatter)
    logger.addHandler(handler)
