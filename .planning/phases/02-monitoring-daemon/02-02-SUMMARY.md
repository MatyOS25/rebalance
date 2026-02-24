---
phase: 02-monitoring-daemon
plan: 02
subsystem: infra
tags: [apscheduler, structlog, systemd, signal-handling, blockingscheduler, vlan-alerting]

# Dependency graph
requires:
  - phase: 02-monitoring-daemon/02-01
    provides: poll_and_update() function, config_ref mutable container, reload_flag threading.Event, AppConfig/MonitoringConfig/VLANConfig models

provides:
  - Daemon entry point (src/monitor/daemon.py) with BlockingScheduler, SIGTERM/SIGINT/SIGHUP handlers, main()
  - Threshold alerting in poller.py (_check_thresholds, vlan.session_threshold_exceeded, vlan.bandwidth_threshold_exceeded)
  - SIGHUP reload syncs VLAN active states to DB immediately via sync_vlans_from_config
  - systemd unit file (systemd/radius-rebalancer.service) for production deployment

affects:
  - 03-auth-hook (daemon must be running for vlan_state to have current data)
  - Operations (daemon can be managed via systemctl start/stop/restart)

# Tech tracking
tech-stack:
  added: []
  patterns:
    - BlockingScheduler-as-process: scheduler.start() blocks main thread; no while-loop needed; signal handlers call shutdown()
    - Signal-safe SIGHUP reload: handler sets threading.Event flag only, no I/O; actual reload happens in next poll tick
    - Engine lifecycle: create at startup, dispose() after scheduler.start() returns on shutdown
    - Threshold alerting: _check_thresholds() called per-VLAN per-tick after counters computed, before UPSERT

key-files:
  created:
    - src/monitor/daemon.py
    - systemd/radius-rebalancer.service
  modified:
    - src/monitor/poller.py

key-decisions:
  - "BlockingScheduler used as process lifetime (not BackgroundScheduler + while-loop) — scheduler IS the process, blocks main thread until shutdown()"
  - "SIGHUP handler sets threading.Event flag only — no I/O, no logging, no load_config() inside signal handler to prevent deadlock (Research Pitfall 3)"
  - "SIGHUP reload in poll_and_update calls sync_vlans_from_config immediately — inactive VLANs get is_active=0 without waiting for next poll UPSERT cycle"
  - "hasattr(signal, SIGHUP) guard added for Windows cross-platform compatibility — SIGTERM and SIGINT work on both platforms"
  - "PYTHONUNBUFFERED=1 in systemd unit — prevents structlog JSON from buffering in journald (Research Pitfall 2)"

patterns-established:
  - "Threshold alerting pattern: _check_thresholds(log, vlan, current_users, bandwidth_pct) called in VLAN loop — emits two distinct events (session vs bandwidth) for operator alert differentiation"
  - "Config reload sync pattern: reload_flag check -> load_config() -> config_ref[0] = new_config -> sync_vlans_from_config() -> log reloaded — guarantees DB reflects new active states immediately"

requirements-completed: [MON-04, MON-05, MON-06]

# Metrics
duration: 6min
completed: 2026-02-24
---

# Phase 2 Plan 2: Monitoring Daemon Entry Point Summary

**APScheduler BlockingScheduler daemon with SIGTERM/SIGINT/SIGHUP signal handling, per-VLAN threshold alerting via structured log events, and systemd unit file for production service management**

## Performance

- **Duration:** 6 min
- **Started:** 2026-02-24T20:06:20Z
- **Completed:** 2026-02-24T20:12:00Z
- **Tasks:** 2
- **Files modified:** 3

## Accomplishments

- Built daemon entry point (daemon.py) wrapping poll_and_update in BlockingScheduler with max_instances=1 to prevent poll job overlap and correct SIGTERM/SIGINT/SIGHUP signal handlers
- Added _check_thresholds() to poller.py that emits separate vlan.session_threshold_exceeded and vlan.bandwidth_threshold_exceeded warning events on every poll tick when VLANs exceed warning_threshold_pct
- Created systemd/radius-rebalancer.service with Type=simple, Restart=on-failure, PYTHONUNBUFFERED=1, and journal output — enables full systemctl lifecycle management

## Task Commits

Each task was committed atomically:

1. **Task 1: Create daemon entry point with BlockingScheduler and signal handlers** - `f6c9939` (feat)
2. **Task 2: Add threshold alerting to poller and create systemd unit file** - `e847acf` (feat)

**Plan metadata:** (pending docs commit)

## Files Created/Modified

- `src/monitor/daemon.py` - Daemon entry point: BlockingScheduler, ThreadPoolExecutor(max_workers=1), SIGTERM/SIGINT/SIGHUP handlers, startup sequence (load_config -> configure_logging -> create_db_engine -> ensure_schema -> sync_vlans_from_config -> scheduler.start), engine.dispose() on exit
- `src/monitor/poller.py` - Added _check_thresholds() helper, threshold alerting call in VLAN loop, sync_vlans_from_config call after SIGHUP reload, improved daemon.config_reloaded log with vlan_count and inactive_vlan_ids
- `systemd/radius-rebalancer.service` - systemd unit for production deployment: Type=simple, User=radius, Restart=on-failure, RestartSec=5s, PYTHONUNBUFFERED=1, StandardOutput=journal

## Decisions Made

- BlockingScheduler is the correct scheduler type here — it blocks the main thread as the process lifetime. BackgroundScheduler would require a while-loop and is an anti-pattern when the scheduler IS the process.
- SIGHUP handler only calls `_reload_flag.set()` — no load_config(), no logging, no file I/O inside the signal handler. This avoids signal-handler deadlock when the handler interrupts file I/O in the main thread (Research Pitfall 3).
- SIGHUP reload in poll_and_update calls sync_vlans_from_config() immediately after swapping config_ref[0] — ensures that a VLAN set to active=false in vlans.toml gets is_active=0 written to vlan_state on the reload tick, not on the following poll tick.
- hasattr(signal, 'SIGHUP') guard used for SIGHUP registration — SIGHUP does not exist on Windows, so without the guard the daemon would crash on startup in any Windows dev/CI environment.
- PYTHONUNBUFFERED=1 in systemd unit — without this, Python buffers stdout and journalctl shows no logs until the buffer fills or the process exits (Research Pitfall 2).

## Deviations from Plan

None - plan executed exactly as written.

## Issues Encountered

None.

## User Setup Required

None - no external service configuration required.

The systemd unit file is created in `systemd/radius-rebalancer.service`. Installation to `/etc/systemd/system/` is a manual deployment step (copy file, run `systemctl daemon-reload`, `systemctl enable radius-rebalancer`).

## Next Phase Readiness

- Phase 2 monitoring daemon is complete — daemon.py starts BlockingScheduler, polls radacct every 30s, alerts on threshold breaches, handles SIGHUP config reload
- systemd unit is ready for deployment: `cp systemd/radius-rebalancer.service /etc/systemd/system/ && systemctl daemon-reload && systemctl enable --now radius-rebalancer`
- Phase 3 (auth hook) can read from vlan_state which will have current session counts and is_active flags updated every poll tick

---
*Phase: 02-monitoring-daemon*
*Completed: 2026-02-24*
