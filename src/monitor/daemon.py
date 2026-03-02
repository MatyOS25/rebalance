"""Monitoring daemon entry point.

Wraps the poll_and_update polling core (poller.py) in an APScheduler
BlockingScheduler. The scheduler runs in the main thread, blocking until
shutdown() is called by a signal handler.

Signal handling:
  SIGTERM — graceful shutdown: scheduler.shutdown(wait=True), waits for
             the current poll job to complete before exiting. Used by systemd
             when `systemctl stop radius-rebalancer` is run.
  SIGINT  — immediate shutdown: scheduler.shutdown(wait=False). Used when
             pressing Ctrl+C during development.
  SIGHUP  — config reload flag: sets _reload_flag (threading.Event) ONLY.
             No I/O, no file reads, no logging inside the handler to avoid
             signal-handler deadlock (Research Pitfall 3). The reload is
             executed at the start of the next poll tick in poll_and_update.

BlockingScheduler is the correct choice here because the scheduler IS the
process — it blocks the main thread until shutdown(). BackgroundScheduler
would require a `while True: sleep()` loop and is an anti-pattern when the
scheduler provides the process lifetime.
"""

import signal
import threading

import structlog
from apscheduler.executors.pool import ThreadPoolExecutor
from apscheduler.schedulers.blocking import BlockingScheduler

from src.config.loader import load_config
from src.db.engine import create_db_engine
from src.db.schema import ensure_schema, sync_vlans_from_config
from src.logging_setup.setup import configure_logging
from src.monitor.metrics import start_metrics_server
from src.monitor.poller import poll_and_update

log = structlog.get_logger(__name__)

# Module-level reload flag — set by SIGHUP handler, consumed at next poll tick.
# Using threading.Event (not a bare bool) is thread-safe and avoids a lock.
_reload_flag = threading.Event()


def main() -> None:
    """Start the monitoring daemon.

    Execution order:
      1. Load config from /etc/radius-rebalancer (or env-overridden path).
      2. Configure structlog — must happen before any logger calls.
      3. Create SQLAlchemy engine (connection pool).
      4. Ensure rebalancer DB and vlan_state table exist (idempotent DDL).
      5. Sync VLANs from config into vlan_state (startup UPSERT).
      5.5. Start Prometheus metrics server on configured port (default 9101).
      6. Build BlockingScheduler with single-thread executor.
      7. Register poll_and_update as the scheduled job.
      8. Register SIGTERM, SIGINT, SIGHUP signal handlers.
      9. Log daemon.started and block on scheduler.start().
     10. On scheduler shutdown: log daemon.stopped and dispose engine.
    """
    # --- Step 1: Load config ---
    config = load_config()

    # --- Step 2: Configure logging (must be before any structlog use) ---
    configure_logging(config.logging)

    # --- Step 3: Create DB engine ---
    engine = create_db_engine(config.database)

    # --- Step 4: Ensure schema ---
    ensure_schema(engine)

    # --- Step 5: Sync VLANs from config to vlan_state ---
    sync_vlans_from_config(engine, config.vlans)

    # --- Step 5.5: Start Prometheus metrics server ---
    metrics_port = config.monitoring.metrics_port
    start_metrics_server(metrics_port)
    log.info("daemon.metrics_server_started", port=metrics_port)

    # --- Step 6: Mutable config container for SIGHUP reload ---
    # A single-element list lets the signal handler swap config without a lock
    # or shared global. poll_and_update reads config_ref[0] each tick.
    config_ref = [config]

    # --- Step 7: Build scheduler ---
    # max_workers=1: only one poll job thread at a time (no concurrent DB writers)
    # max_instances=1: drop job if previous tick still running (slow DB query overlap)
    # coalesce=True: if multiple misfires accumulated, run once not N times
    # misfire_grace_time=15: allow 15s late execution before treating as misfire
    scheduler = BlockingScheduler(
        executors={"default": ThreadPoolExecutor(max_workers=1)},
        job_defaults={"max_instances": 1, "coalesce": True, "misfire_grace_time": 15},
    )

    # --- Step 8: Register poll job ---
    scheduler.add_job(
        poll_and_update,
        "interval",
        seconds=config.monitoring.poll_interval_seconds,
        id="radacct_poll",
        replace_existing=True,
        args=[engine, config_ref, _reload_flag],
    )

    # --- Step 9: Define signal handlers ---
    def handle_sigterm(signum, frame):
        """Graceful shutdown — waits for current poll job to finish."""
        log.info("daemon.sigterm_received")
        scheduler.shutdown(wait=True)

    def handle_sigint(signum, frame):
        """Immediate shutdown — used for Ctrl+C in development."""
        scheduler.shutdown(wait=False)

    def handle_sighup(signum, frame):
        """Config reload trigger — set flag ONLY, no I/O in signal handler.

        The actual reload (load_config, sync_vlans_from_config) happens at the
        start of the next poll tick in poll_and_update. This avoids signal-
        handler deadlock caused by calling file I/O or logging inside a handler
        (Research Pitfall 3).
        """
        _reload_flag.set()

    # --- Step 10: Register signal handlers ---
    signal.signal(signal.SIGTERM, handle_sigterm)
    signal.signal(signal.SIGINT, handle_sigint)
    # SIGHUP does not exist on Windows — guard for cross-platform compatibility
    if hasattr(signal, "SIGHUP"):
        signal.signal(signal.SIGHUP, handle_sighup)

    # --- Step 11: Log startup ---
    log.info(
        "daemon.started",
        poll_interval=config.monitoring.poll_interval_seconds,
        stale_threshold=config.monitoring.stale_session_threshold_seconds,
        vlan_count=len(config.vlans),
    )

    # --- Step 12: Block until shutdown ---
    # BlockingScheduler.start() runs in the main thread and only returns when
    # shutdown() is called (from a signal handler or from within a job).
    scheduler.start()

    # --- Step 13: Post-shutdown cleanup ---
    log.info("daemon.stopped")
    engine.dispose()


if __name__ == "__main__":
    main()
