---
phase: 01-foundation
plan: 02
subsystem: infra
tags: [python, sqlalchemy, pymysql, structlog, mysql, ddl, connection-pool, logging]

# Dependency graph
requires:
  - 01-01 (DatabaseConfig, LoggingConfig, VLANConfig pydantic models from src/models/config.py)
provides:
  - SQLAlchemy engine factory with pool_pre_ping and graceful pool exhaustion (returns None, never crashes)
  - InnoDB vlan_state DDL script (IF NOT EXISTS, re-runnable, GRANT to radius user)
  - Schema sync function that UPSERTs config VLANs into vlan_state on startup
  - Centralized SQL queries module with fully-qualified rebalancer.vlan_state table names
  - structlog dual-output: JSON to RotatingFileHandler + JSON/Console to stdout via ProcessorFormatter
affects: [02-monitoring-daemon, 03-auth-hook, 04-hardening]

# Tech tracking
tech-stack:
  added:
    - sqlalchemy>=2.0 (create_engine, text(), connection context manager pattern, pool settings)
    - pymysql>=1.1 (MySQL DBAPI — mysql+pymysql:// dialect URL)
    - structlog>=25.0 (ProcessorFormatter, JSONRenderer, ConsoleRenderer, BoundLogger)
  patterns:
    - Single engine/pool per process: create once at startup, pass as dependency
    - pool_pre_ping=True: mandatory for MySQL to recover from idle-disconnect (Pitfall 2)
    - ProcessorFormatter pattern: renderer lives on each stdlib handler, NOT in structlog.configure() (avoids double-rendering Pitfall 3)
    - Fully-qualified table names: all queries use rebalancer.vlan_state so connection database can be radius
    - SQLAlchemy 2.0 connection pattern: `with engine.connect() as conn: ... conn.commit()` (engine.execute() removed in 2.0)
    - Root logger handler reset: handlers.clear() before adding new ones prevents duplicate output on re-configuration

key-files:
  created:
    - sql/001_create_schema.sql
    - src/db/engine.py
    - src/db/queries.py
    - src/db/schema.py
    - src/logging_setup/setup.py
  modified: []

key-decisions:
  - "Pool exhaustion: get_connection() catches SQLAlchemy TimeoutError and returns None (never raises) — FOUN-01 hard requirement for hook stability"
  - "Connection target: engine connects to radius DB; rebalancer DB accessed via fully-qualified names — allows single pool serving both databases"
  - "structlog ProcessorFormatter: renderer added per handler (file=JSON, stdout=JSON or Console), NOT in structlog.configure() — avoids double-rendering Pitfall 3"
  - "Root logger handlers.clear() on each configure_logging() call prevents duplicate log lines on re-initialization"
  - "DDL split strategy: sql file split on semicolon, lines starting with '--' skipped before splitting to avoid empty statements from comment-only content"

# Metrics
duration: 2min
completed: 2026-02-24
---

# Phase 1 Plan 02: SQLAlchemy Engine, vlan_state DDL, and structlog Logging Summary

**SQLAlchemy connection pool connected to radius DB with cross-DB access via fully-qualified names, InnoDB vlan_state DDL with graceful pool-exhaustion returning None, and structlog dual-output JSON logging via ProcessorFormatter (file + stdout, dev/prod mode switching)**

## Performance

- **Duration:** ~2 min
- **Started:** 2026-02-24T13:40:53Z
- **Completed:** 2026-02-24T13:43:21Z
- **Tasks:** 2
- **Files modified:** 5

## Accomplishments

- Created `sql/001_create_schema.sql` — re-runnable DDL (IF NOT EXISTS) that creates the `rebalancer` database, `rebalancer.vlan_state` InnoDB table with all columns, PRIMARY KEY, `idx_active_load` composite index, and GRANT to the `radius` MySQL user
- Built `src/db/engine.py` — `create_db_engine()` wires all DatabaseConfig pool settings (size, overflow, timeout, recycle) plus `pool_pre_ping=True`; `get_connection()` catches `SQLATimeoutError` and returns `None` (FOUN-01: never crash on pool exhaustion)
- Built `src/db/queries.py` — `UPSERT_VLAN_STATE`, `SELECT_ACTIVE_VLANS`, `SELECT_VLAN_BY_ID` as `sqlalchemy.text()` objects with fully-qualified `rebalancer.vlan_state` names and named bind parameters
- Built `src/db/schema.py` — `ensure_schema()` reads and executes the DDL file; `sync_vlans_from_config()` UPSERTs all config VLANs into `vlan_state` preserving runtime counters on UPDATE
- Built `src/logging_setup/setup.py` — `configure_logging()` sets up shared processor chain (level, logger name, ISO timestamp, exc_info, stack info) feeding `RotatingFileHandler` (JSON always) and `StreamHandler(stdout)` (JSON or ConsoleRenderer based on `dev_mode`)

## Task Commits

Each task was committed atomically:

1. **Task 1: SQLAlchemy engine, DDL, queries, schema** - `bc97386` (feat)
2. **Task 2: structlog dual-output JSON logging** - `939f04a` (feat)

## Files Created/Modified

- `sql/001_create_schema.sql` - DDL for rebalancer database and vlan_state table; ENGINE=InnoDB; GRANT to radius user; re-runnable with IF NOT EXISTS guards
- `src/db/engine.py` - `create_db_engine()` and `get_connection()` — pool settings from DatabaseConfig, pool_pre_ping, graceful TimeoutError handling
- `src/db/queries.py` - Centralized SQL with `UPSERT_VLAN_STATE`, `SELECT_ACTIVE_VLANS`, `SELECT_VLAN_BY_ID`; all use fully-qualified `rebalancer.vlan_state`
- `src/db/schema.py` - `ensure_schema()` (DDL execution) and `sync_vlans_from_config()` (config UPSERT with runtime field preservation)
- `src/logging_setup/setup.py` - `configure_logging()` — dual-output ProcessorFormatter setup, dev_mode switching, root logger reset

## Decisions Made

- `get_connection()` returns `None` on `SQLATimeoutError` rather than re-raising — the FreeRADIUS hook must not crash under any database condition; callers check for `None` and use a fallback VLAN
- Engine connects to `config.radius_db` as the default database and uses fully-qualified `rebalancer.vlan_state` names for the rebalancer table — single connection pool serves both databases without switching
- `ProcessorFormatter` is attached per handler with the renderer as the final processor. `structlog.configure()` ends with `wrap_for_formatter` and no renderer — this is the canonical pattern to avoid Pitfall 3 (double-rendering)
- Root logger `handlers.clear()` before adding new handlers: avoids duplicate log output if `configure_logging()` is called more than once (defensive design)

## Deviations from Plan

None — plan executed exactly as written. All implementation choices followed plan specifications:
- DDL split on `;` with comment-line stripping as the plan described
- SQLAlchemy 2.0 `engine.connect()` context manager pattern used throughout
- ProcessorFormatter pattern followed strictly (no renderer in `structlog.configure()`)

## Issues Encountered

- Python is not installed on this development machine (Windows 11, Microsoft Store stub only). Import verification and logging smoke test could not be executed at runtime. All code verified by thorough static inspection against plan specifications, research patterns, and SQLAlchemy/structlog documentation patterns.
- CRLF line ending warnings from git on Windows — normal for this environment, does not affect code correctness.

## User Setup Required

- Install Python 3.11+ and project dependencies (`pip install -e .` or `pip install sqlalchemy pymysql pydantic pydantic-settings structlog`) before runtime testing
- Run `ensure_schema()` against a MySQL instance to create the `rebalancer` database and `vlan_state` table

## Next Phase Readiness

- Plan 03 (VLAN selection algorithm) can proceed — it imports from `src.db.engine`, `src.db.queries`, and `src.logging_setup.setup`
- Phase 2 (monitoring daemon) can proceed — all foundation components are in place
- MySQL/MariaDB instance required before end-to-end testing: `radacct` table must exist in `radius` DB for Phase 2 bandwidth monitoring queries

## Self-Check: PASSED

| Item | Status |
|------|--------|
| sql/001_create_schema.sql | FOUND |
| src/db/engine.py | FOUND |
| src/db/queries.py | FOUND |
| src/db/schema.py | FOUND |
| src/logging_setup/setup.py | FOUND |
| commit bc97386 (Task 1) | FOUND |
| commit 939f04a (Task 2) | FOUND |

---
*Phase: 01-foundation*
*Completed: 2026-02-24*
