"""Monitoring daemon poller — radacct aggregation and vlan_state UPSERT.

The poll_and_update function is called on a fixed interval (default 30s) by
the APScheduler job in daemon.py. It reads active non-stale radacct sessions,
groups them by VLAN via radusergroup/radgroupreply, computes bandwidth in Mbps,
and UPSERTs all configured VLANs into vlan_state (including zero-session VLANs).

Bandwidth calculation:
  bytes_per_second = total_bytes / total_session_time  (average rate)
  mbps = bytes_per_second * BITS_PER_BYTE / BITS_PER_MEGABIT

SIGHUP reload:
  The caller passes a threading.Event (reload_flag). If set, load_config() is
  called at the start of each poll cycle to swap in fresh config from disk,
  then the flag is cleared. The config_ref mutable container (single-element
  list) lets the SIGHUP handler in daemon.py trigger a reload without needing
  a shared global or lock.
"""

from threading import Event

import structlog
from sqlalchemy import Engine

from src.config.loader import load_config
from src.db.queries import AGGREGATE_SESSIONS_BY_VLAN, UPDATE_VLAN_STATE_COUNTERS
from src.db.schema import sync_vlans_from_config
from src.models.config import AppConfig, VLANConfig
from src.monitor.metrics import update_vlan_metrics

# Bandwidth conversion constants (Pitfall 6 — use metric Mbps, not MiB)
BITS_PER_BYTE = 8
BITS_PER_MEGABIT = 1_000_000

logger = structlog.get_logger()


def _check_thresholds(
    log: structlog.stdlib.BoundLogger,
    vlan: VLANConfig,
    current_users: int,
    bandwidth_pct: float,
) -> None:
    """Emit structured warning log events when a VLAN exceeds its threshold.

    Checks both session load (current_users / max_sessions) and bandwidth_pct
    against vlan.warning_threshold_pct. Two separate warning events are emitted
    so operators can distinguish session saturation from bandwidth saturation in
    alerts and dashboards.

    Called for every VLAN on every poll tick, after counters are computed and
    before the UPSERT. Only emits warnings when the threshold is exceeded, so
    normal ticks produce no extra log output.

    Args:
        log:           structlog logger (bound with any per-tick context).
        vlan:          VLANConfig for the current VLAN being checked.
        current_users: Active session count from the radacct aggregation.
        bandwidth_pct: Aggregate bandwidth as percentage of max_bandwidth_mbps.
    """
    session_pct = (current_users / vlan.max_sessions) * 100 if vlan.max_sessions > 0 else 0.0
    if session_pct >= vlan.warning_threshold_pct:
        log.warning(
            "vlan.session_threshold_exceeded",
            vlan_id=vlan.vlan_id,
            vlan_name=vlan.name,
            current_users=current_users,
            max_users=vlan.max_sessions,
            session_pct=round(session_pct, 1),
            warning_threshold_pct=vlan.warning_threshold_pct,
        )
    if bandwidth_pct >= vlan.warning_threshold_pct:
        log.warning(
            "vlan.bandwidth_threshold_exceeded",
            vlan_id=vlan.vlan_id,
            vlan_name=vlan.name,
            bandwidth_pct=round(bandwidth_pct, 1),
            warning_threshold_pct=vlan.warning_threshold_pct,
        )


def poll_and_update(
    engine: Engine,
    config_ref: list[AppConfig],
    reload_flag: Event,
) -> None:
    """Poll radacct for active sessions, compute VLAN load, and UPSERT vlan_state.

    Called by the APScheduler BlockingScheduler on a fixed interval. Wraps the
    entire DB operation in a try/except so transient failures do not crash the
    daemon — the next tick will retry.

    Args:
        engine: SQLAlchemy Engine (created once at startup, reused every tick).
        config_ref: Single-element list containing the current AppConfig. Using
                    a mutable container lets daemon.py swap config on SIGHUP
                    without shared globals or locks.
        reload_flag: threading.Event set by the SIGHUP handler. If set, this
                     function reloads config from disk before executing the poll.
    """
    # --- Step a: config reload on SIGHUP ---
    if reload_flag.is_set():
        try:
            new_config = load_config()
            config_ref[0] = new_config
            reload_flag.clear()
            # Sync new VLAN active states to DB immediately so that a VLAN set to
            # active=false in vlans.toml gets is_active=0 written without waiting
            # for the next poll's UPSERT cycle to overwrite it.
            sync_vlans_from_config(engine, new_config.vlans)
            inactive_ids = [v.vlan_id for v in new_config.vlans if not v.active]
            logger.info(
                "daemon.config_reloaded",
                vlan_count=len(new_config.vlans),
                inactive_vlan_ids=inactive_ids,
            )
        except SystemExit:
            # load_config calls sys.exit(1) on error; catch to keep daemon alive
            reload_flag.clear()
            logger.error("daemon.config_reload_failed", reason="load_config exited with error")
            return

    # --- Step b: extract config references ---
    config = config_ref[0]
    monitoring = config.monitoring
    vlans = config.vlans

    try:
        with engine.connect() as conn:
            # --- Step c: aggregate radacct sessions by VLAN ---
            result = conn.execute(
                AGGREGATE_SESSIONS_BY_VLAN,
                {"stale_threshold": monitoring.stale_session_threshold_seconds},
            )

            # Build lookup dict keyed by vlan_id — VLANs not in radusergroup
            # will be absent here (Pitfall 5). Zero-session VLANs are handled
            # in step d by defaulting to zeros.
            aggregation: dict[int, dict] = {}
            for row in result:
                aggregation[int(row.vlan_id)] = {
                    "session_count": int(row.session_count),
                    "total_input_bytes": int(row.total_input_bytes),
                    "total_output_bytes": int(row.total_output_bytes),
                    "total_session_time": int(row.total_session_time),
                }

            total_sessions_found = sum(r["session_count"] for r in aggregation.values())

            # --- Step d: iterate ALL configured VLANs and UPSERT vlan_state ---
            metrics_rows: list[dict] = []
            for vlan in vlans:
                row_data = aggregation.get(vlan.vlan_id, {
                    "session_count": 0,
                    "total_input_bytes": 0,
                    "total_output_bytes": 0,
                    "total_session_time": 0,
                })

                session_count = row_data["session_count"]
                total_input_bytes = row_data["total_input_bytes"]
                total_output_bytes = row_data["total_output_bytes"]
                total_session_time = row_data["total_session_time"]

                # Compute average bandwidth in Mbps from cumulative octets and
                # cumulative session time (bytes/s * 8 / 1_000_000 = Mbps).
                if total_session_time > 0:
                    bandwidth_in_mbps = (
                        (total_input_bytes / total_session_time)
                        * BITS_PER_BYTE
                        / BITS_PER_MEGABIT
                    )
                    bandwidth_out_mbps = (
                        (total_output_bytes / total_session_time)
                        * BITS_PER_BYTE
                        / BITS_PER_MEGABIT
                    )
                else:
                    bandwidth_in_mbps = 0.0
                    bandwidth_out_mbps = 0.0

                total_mbps = bandwidth_in_mbps + bandwidth_out_mbps

                if vlan.max_bandwidth_mbps > 0:
                    bandwidth_pct = min(
                        (total_mbps / vlan.max_bandwidth_mbps) * 100,
                        100.0,
                    )
                else:
                    bandwidth_pct = 0.0

                # Check session and bandwidth thresholds — emits structured
                # warning events (MON-04) if either threshold is exceeded.
                _check_thresholds(logger, vlan, session_count, bandwidth_pct)

                conn.execute(
                    UPDATE_VLAN_STATE_COUNTERS,
                    {
                        "vlan_id": vlan.vlan_id,
                        "vlan_name": vlan.name,
                        "current_users": session_count,
                        "max_users": vlan.max_sessions,
                        "bandwidth_in_mbps": round(bandwidth_in_mbps, 4),
                        "bandwidth_out_mbps": round(bandwidth_out_mbps, 4),
                        "bandwidth_pct": round(bandwidth_pct, 4),
                        "max_bandwidth_mbps": vlan.max_bandwidth_mbps,
                        "warning_threshold_pct": vlan.warning_threshold_pct,
                        "priority": vlan.priority,
                        "is_active": 1 if vlan.active else 0,
                    },
                )
                metrics_rows.append({
                    'vlan_id': vlan.vlan_id,
                    'vlan_name': vlan.name,
                    'current_users': session_count,
                    'max_users': vlan.max_sessions,
                })

            # --- Step e: commit transaction ---
            conn.commit()

        # Update Prometheus gauges after successful commit — wrapped in try/except
        # so a missing prometheus_client installation does not crash the daemon.
        try:
            update_vlan_metrics(metrics_rows)
        except Exception as metrics_exc:  # noqa: BLE001
            logger.warning(
                "monitor.metrics_update_failed",
                error=str(metrics_exc),
            )

        # --- Step f: log success ---
        logger.info(
            "monitor.poll_complete",
            vlans_updated=len(vlans),
            total_sessions=total_sessions_found,
        )

    except Exception as exc:
        logger.error(
            "monitor.poll_error",
            error=str(exc),
            exc_info=True,
        )
        # Do not re-raise — next tick will retry
