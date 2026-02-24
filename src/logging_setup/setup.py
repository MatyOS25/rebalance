"""Structlog dual-output structured JSON logging configuration.

Call configure_logging() ONCE at process startup BEFORE any structlog.get_logger()
calls. After configuration, all structlog loggers write structured JSON to:

  1. A rotating log file (JSON, always)
  2. Stdout — JSON when dev_mode=False (production/systemd), ConsoleRenderer
     when dev_mode=True (human-readable development output)

CRITICAL: Do NOT add a rendering processor (JSONRenderer / ConsoleRenderer) in
structlog.configure(). Rendering is handled by ProcessorFormatter on each stdlib
handler. Adding a renderer inside structlog.configure() causes double-rendering
(Pitfall 3 from research notes).

Usage:
    from src.logging_setup.setup import configure_logging
    configure_logging(app_config.logging)   # once, at main() entry point
    log = structlog.get_logger(__name__)     # anywhere after
    log.info("event.name", key="value")
"""

from __future__ import annotations

import logging
import logging.handlers
import os
import sys

import structlog
from structlog.stdlib import ProcessorFormatter

from src.models.config import LoggingConfig


def configure_logging(config: LoggingConfig) -> None:
    """Configure structlog with dual stdlib handlers.

    Creates a shared processor chain used by both handlers, then attaches:
      - A RotatingFileHandler that formats every record as JSON.
      - A StreamHandler(stdout) that formats as JSON (production) or human-
        readable console output (dev_mode=True).

    The root logger is configured with the resolved log level so that all
    stdlib loggers (sqlalchemy, pymysql, etc.) respect the same threshold.

    Args:
        config: Validated LoggingConfig instance from logging.toml.
    """
    # ------------------------------------------------------------------
    # Shared processor chain
    # These processors run on every log event before the renderer.
    # They add standard fields (level, logger name, ISO timestamp, etc.)
    # that will appear in every JSON log line.
    # ------------------------------------------------------------------
    shared_processors: list = [
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
    ]

    # ------------------------------------------------------------------
    # File handler — always JSON, rotating on size
    # ------------------------------------------------------------------
    log_dir = os.path.dirname(config.log_file)
    if log_dir:
        os.makedirs(log_dir, exist_ok=True)

    file_handler = logging.handlers.RotatingFileHandler(
        config.log_file,
        maxBytes=config.max_bytes,
        backupCount=config.backup_count,
        encoding="utf-8",
    )
    file_handler.setFormatter(
        ProcessorFormatter(
            processors=shared_processors + [structlog.processors.JSONRenderer()],
        )
    )

    # ------------------------------------------------------------------
    # Stdout handler — JSON in production, ConsoleRenderer in dev mode
    # ------------------------------------------------------------------
    stdout_handler = logging.StreamHandler(sys.stdout)
    if config.dev_mode:
        stdout_renderer = structlog.dev.ConsoleRenderer()
    else:
        stdout_renderer = structlog.processors.JSONRenderer()

    stdout_handler.setFormatter(
        ProcessorFormatter(
            processors=shared_processors + [stdout_renderer],
        )
    )

    # ------------------------------------------------------------------
    # Root logger: attach both handlers, set level
    # ------------------------------------------------------------------
    root_logger = logging.getLogger()
    # Clear any handlers added by previous configure_logging() calls or
    # by Python's default logging configuration so we don't duplicate output.
    root_logger.handlers.clear()
    root_logger.addHandler(file_handler)
    root_logger.addHandler(stdout_handler)
    root_logger.setLevel(config.level)

    # ------------------------------------------------------------------
    # structlog.configure()
    # NOTE: No renderer here — see module docstring (Pitfall 3).
    # ------------------------------------------------------------------
    structlog.configure(
        processors=[
            structlog.stdlib.filter_by_level,
            structlog.stdlib.PositionalArgumentsFormatter(),
            structlog.processors.UnicodeDecoder(),
            ProcessorFormatter.wrap_for_formatter,
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )


# ---------------------------------------------------------------------------
# Quick smoke test (not a substitute for full unit tests)
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    import json
    import tempfile

    tmp_dir = tempfile.mkdtemp()
    tmp_log = os.path.join(tmp_dir, "test.log")

    test_config = LoggingConfig(
        log_file=tmp_log,
        level="DEBUG",
        dev_mode=False,
    )

    configure_logging(test_config)

    log = structlog.get_logger(__name__)
    log.info(
        "vlan.assigned",
        username="testuser",
        vlan_id=10,
        session_count=100,
        bandwidth_pct=45.2,
        reason="lowest_load",
        candidates=[10, 20],
    )

    # Verify the log file contains valid JSON with expected fields.
    with open(tmp_log, "r", encoding="utf-8") as fh:
        line = fh.readline().strip()

    data = json.loads(line)
    required_fields = {"event", "level", "timestamp", "username", "vlan_id"}
    missing = required_fields - data.keys()
    # structlog uses "timestamp" from TimeStamper(fmt="iso")
    if missing:
        print(f"FAIL — missing fields: {missing}")
        sys.exit(1)

    print("PASS — JSON log output verified")
    print(json.dumps(data, indent=2))
