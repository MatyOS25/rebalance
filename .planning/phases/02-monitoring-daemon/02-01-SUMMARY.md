---
phase: 02-monitoring-daemon
plan: 01
subsystem: database
tags: [apscheduler, sqlalchemy, pydantic, radacct, vlan, monitoring, structlog]

# Dependency graph
requires:
  - phase: 01-foundation
    provides: SQLAlchemy engine, vlan_state DDL, AppConfig/VLANConfig models, queries.py structure, config loader

provides:
  - MonitoringConfig pydantic model (poll_interval_seconds, stale_session_threshold_seconds)
  - VLANConfig.active field for VLAN exclusion (SIGHUP-driven)
  - config/monitoring.toml with defaults (30s poll, 300s stale threshold)
  - AGGREGATE_SESSIONS_BY_VLAN SQL query (radacct -> radusergroup -> radgroupreply, stale filter)
  - UPDATE_VLAN_STATE_COUNTERS SQL query (runtime counter UPSERT, preserves static config fields)
  - poll_and_update() function in src/monitor/poller.py
  - apscheduler>=3.10,<4.0 declared as dependency

affects:
  - 02-02 (daemon entrypoint will call poll_and_update via APScheduler)
  - 03-auth-hook (consumes vlan_state updated by this poller)

# Tech tracking
tech-stack:
  added:
    - apscheduler>=3.10,<4.0 (APScheduler 3.x BlockingScheduler for daemon loop)
  patterns:
    - Mutable config_ref container (single-element list) for lock-free SIGHUP reload
    - BITS_PER_BYTE=8 / BITS_PER_MEGABIT=1_000_000 constants for metric Mbps bandwidth calculation
    - Aggregation-first then iterate-all-vlans pattern (ensures zero-session VLANs get written)
    - Optional TOML file loading with graceful skip (monitoring.toml missing = defaults apply)

key-files:
  created:
    - src/monitor/__init__.py
    - src/monitor/poller.py
    - config/monitoring.toml
  modified:
    - src/models/config.py (added MonitoringConfig, VLANConfig.active, AppConfig.monitoring)
    - src/config/loader.py (added optional monitoring.toml loading)
    - src/db/queries.py (added AGGREGATE_SESSIONS_BY_VLAN, UPDATE_VLAN_STATE_COUNTERS)
    - config/vlans.toml (added active=true to both entries)
    - pyproject.toml (added apscheduler>=3.10,<4.0)

key-decisions:
  - "bandwidth_pct computed as avg_bytes_per_session * sessions / session_time (average rate not cumulative) — avoids long-lived sessions distorting bandwidth_pct (Research Open Question 3)"
  - "monitoring.toml is optional in loader — MonitoringConfig defaults eliminate hard dependency on file presence"
  - "SIGHUP reload via threading.Event + config_ref mutable list — no shared globals or locks needed"
  - "UPDATE_VLAN_STATE_COUNTERS ON DUPLICATE KEY UPDATE touches only runtime fields (current_users, bandwidth_*) — static config fields owned by UPSERT_VLAN_STATE at startup"
  - "Stale session threshold parameterized via :stale_threshold bind parameter — not hardcoded in SQL"

patterns-established:
  - "Aggregation dict pattern: query returns only active VLANs, then iterate ALL configured VLANs using .get() with zero defaults — ensures zero-session VLANs always written to vlan_state"
  - "Error isolation: poll_and_update wraps all DB work in try/except, logs monitor.poll_error and returns — daemon never crashes on transient DB failure"
  - "Config reload guard: check reload_flag at top of poll tick, reload before executing DB work — prevents stale config after SIGHUP"

requirements-completed: [MON-01, MON-02, MON-03, RATE-03]

# Metrics
duration: 3min
completed: 2026-02-24
---

# Phase 2 Plan 1: Monitoring Daemon Core Summary

**radacct polling pipeline with radusergroup VLAN resolution, stale-session exclusion, Mbps bandwidth calculation, and vlan_state UPSERT covering all configured VLANs**

## Performance

- **Duration:** 3 min
- **Started:** 2026-02-24T19:59:54Z
- **Completed:** 2026-02-24T20:02:51Z
- **Tasks:** 2
- **Files modified:** 8

## Accomplishments

- Extended AppConfig with MonitoringConfig (30s poll interval, 300s stale threshold) and VLANConfig.active for VLAN exclusion
- Built AGGREGATE_SESSIONS_BY_VLAN query joining radacct->radusergroup->radgroupreply with stale session filter via parameterized :stale_threshold
- Implemented poll_and_update() in src/monitor/poller.py: iterates all configured VLANs (zero-session VLANs included), computes average-rate Mbps, UPSERTs vlan_state, supports SIGHUP config reload

## Task Commits

Each task was committed atomically:

1. **Task 1: Extend config models and loader for monitoring** - `eb59bb6` (feat)
2. **Task 2: Add monitoring SQL queries and build poll_and_update function** - `1096954` (feat)

**Plan metadata:** (pending docs commit)

## Files Created/Modified

- `src/models/config.py` - Added MonitoringConfig model, VLANConfig.active field, AppConfig.monitoring field
- `src/config/loader.py` - Added optional monitoring.toml loading with graceful FileNotFoundError skip
- `src/db/queries.py` - Added AGGREGATE_SESSIONS_BY_VLAN and UPDATE_VLAN_STATE_COUNTERS queries
- `src/monitor/__init__.py` - Monitor package marker (new)
- `src/monitor/poller.py` - poll_and_update() function with full VLAN aggregation pipeline (new, 169 lines)
- `config/monitoring.toml` - Default monitoring config file (new)
- `config/vlans.toml` - Added active=true to both VLAN entries
- `pyproject.toml` - Added apscheduler>=3.10,<4.0 dependency

## Decisions Made

- Bandwidth computed as average rate (total_bytes / total_session_time), not cumulative counter — avoids long-lived sessions from events distorting bandwidth_pct (Research Open Question 3)
- monitoring.toml is optional in the loader; missing file prints a DEBUG note to stderr but does not abort startup — MonitoringConfig defaults are production-safe
- SIGHUP reload uses threading.Event + single-element list (config_ref) as mutable container — avoids shared globals, no lock needed since scheduler calls poll_and_update from single thread
- UPDATE_VLAN_STATE_COUNTERS ON DUPLICATE KEY UPDATE deliberately excludes max_users, max_bandwidth_mbps, warning_threshold_pct, priority — those are owned by UPSERT_VLAN_STATE at startup

## Deviations from Plan

None - plan executed exactly as written.

## Issues Encountered

None.

## User Setup Required

None - no external service configuration required.

## Next Phase Readiness

- poll_and_update() is complete and ready to be wired into APScheduler BlockingScheduler in daemon.py (Phase 2 Plan 2)
- config_ref and reload_flag parameters match the signature expected by daemon.py SIGHUP handler
- All configured VLANs will have correct runtime counters in vlan_state after first poll tick

---
*Phase: 02-monitoring-daemon*
*Completed: 2026-02-24*
