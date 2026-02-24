---
phase: 01-foundation
plan: 01
subsystem: infra
tags: [python, pydantic, toml, tomllib, config, validation]

# Dependency graph
requires: []
provides:
  - pyproject.toml with 5 production dependencies (sqlalchemy, pymysql, pydantic, pydantic-settings, structlog)
  - VLANConfig, DatabaseConfig, LoggingConfig, AppConfig pydantic models
  - load_config() function that merges split TOML files and validates at startup
  - Sample config files: config/database.toml, config/vlans.toml, config/logging.toml
  - src/ package structure with config/, db/, logging_setup/, models/ subdirectories
affects: [02-monitoring-daemon, 03-auth-hook, 04-hardening]

# Tech tracking
tech-stack:
  added:
    - pydantic>=2.0 (config models with field-level validation)
    - pydantic-settings>=2.0 (TOML settings source)
    - tomllib (stdlib, Python 3.11+ — binary mode TOML parsing)
    - sqlalchemy>=2.0 (connection pooling — declared, implemented in Plan 02)
    - pymysql>=1.1 (MySQL DBAPI driver — declared, implemented in Plan 02)
    - structlog>=25.0 (structured logging — declared, implemented in Plan 02)
  patterns:
    - Split TOML config: separate database.toml, vlans.toml, logging.toml loaded independently
    - Startup rejection: FileNotFoundError and ValidationError both call sys.exit(1) with field-level messages
    - Required fields: no Optional, no default on required pydantic fields (vlan_id, name, max_sessions, etc.)
    - Config directory injection: load_config(config_dir) defaults to /etc/radius-rebalancer, overridable for dev

key-files:
  created:
    - pyproject.toml
    - src/__init__.py
    - src/models/__init__.py
    - src/models/config.py
    - src/config/__init__.py
    - src/config/loader.py
    - src/db/__init__.py
    - src/logging_setup/__init__.py
    - config/database.toml
    - config/vlans.toml
    - config/logging.toml
  modified: []

key-decisions:
  - "Config loader merges three TOML dicts before validating: merged.update(raw) per file, then AppConfig(**merged)"
  - "VLANConfig.priority defaults to 1 for tiebreaking in VLAN selection algorithm (Plan 03)"
  - "load_config() default path is /etc/radius-rebalancer for production; pass 'config' for dev"
  - "LoggingConfig.level validator normalizes to uppercase and validates against allowed set"

patterns-established:
  - "Pattern: tomllib must always use open(path, 'rb') — binary mode is mandatory per TOML spec"
  - "Pattern: Startup validation prints field-level errors then sys.exit(1), never raises exceptions to caller"
  - "Pattern: VLANs are a list[VLANConfig] at the top level of AppConfig, parsed from [[vlans]] TOML array"

requirements-completed: [FOUN-02]

# Metrics
duration: 15min
completed: 2026-02-24
---

# Phase 1 Plan 01: Project Skeleton and TOML Config System Summary

**Python project scaffolded with split TOML config loading (tomllib + pydantic), startup validation that rejects missing required fields with field-level errors, and 2-VLAN sample config files**

## Performance

- **Duration:** ~15 min
- **Started:** 2026-02-24T13:20:00Z
- **Completed:** 2026-02-24T13:37:45Z
- **Tasks:** 2
- **Files modified:** 11

## Accomplishments

- Created src/ package hierarchy (config, db, logging_setup, models) — all subdirectories ready for Plan 02 population
- Built pydantic AppConfig model tree with VLANConfig (6 fields, range-validated threshold), DatabaseConfig (10 fields, cross-DB design), LoggingConfig (5 fields, level-validated)
- Implemented load_config() that reads three split TOML files, merges dicts, validates with pydantic, and calls sys.exit(1) with clear field-level errors on any failure

## Task Commits

Each task was committed atomically:

1. **Task 1: Create project skeleton and dependencies** - `b124c1e` (chore)
2. **Task 2: Create pydantic config models, TOML loader, and sample configs** - `3ccdb51` (feat)

## Files Created/Modified

- `pyproject.toml` - Project metadata, Python >=3.11 requirement, 5 production dependencies
- `src/__init__.py` - Package root (empty placeholder)
- `src/models/__init__.py` - Models package (empty placeholder)
- `src/models/config.py` - VLANConfig, DatabaseConfig, LoggingConfig, AppConfig pydantic models with validators
- `src/config/__init__.py` - Config package (empty placeholder)
- `src/config/loader.py` - load_config() function: splits TOML load, merge, pydantic validation, sys.exit(1) on error
- `src/db/__init__.py` - DB package (empty placeholder, populated in Plan 02)
- `src/logging_setup/__init__.py` - Logging package (empty placeholder, populated in Plan 02)
- `config/database.toml` - Sample database connection config (radius user, both DBs)
- `config/vlans.toml` - Sample VLAN definitions: 2 VLANs (id 10 and 20, 2500 sessions each)
- `config/logging.toml` - Sample logging config (INFO level, /var/log path, 50MB rotation)

## Decisions Made

- load_config() uses a simple dict merge (merged.update(raw)) per file rather than pydantic-settings TomlConfigSettingsSource — this is simpler, more explicit, and avoids pydantic-settings complexity for a 3-file fixed layout
- Config directory defaults to /etc/radius-rebalancer but is overridable via parameter — Plan 02+ can call load_config("config") during development
- LoggingConfig.level validator normalizes to uppercase so both "info" and "INFO" are accepted

## Deviations from Plan

None — plan executed exactly as written. The plan specified both the config models and the loader in a single task, which was implemented as specified. The only implementation choice was using plain tomllib + pydantic BaseModel rather than pydantic-settings TomlConfigSettingsSource (simpler approach, same result).

## Issues Encountered

- Python is not installed on this development machine (Windows 11, only Microsoft Store stub present). Runtime verification of load_config() could not be executed. Code was verified by manual inspection against the plan specification and research patterns. Python must be installed (`pip install -r` or via pyproject.toml) before runtime testing.

## User Setup Required

None — no external service configuration required for this plan. Plan 02 will require a MySQL connection.

## Next Phase Readiness

- Plan 02 (SQLAlchemy pool, vlan_state DDL, structlog logging) can proceed — it imports from src.config.loader and src.models.config
- Python 3.11+ must be installed before any plan can be executed: `pip install -e .` or `pip install sqlalchemy pymysql pydantic pydantic-settings structlog`
- Runtime verification of load_config("config") should be run after Python is installed

## Self-Check: PASSED

| Item | Status |
|------|--------|
| pyproject.toml | FOUND |
| src/models/config.py | FOUND |
| src/config/loader.py | FOUND |
| config/vlans.toml | FOUND |
| config/database.toml | FOUND |
| config/logging.toml | FOUND |
| commit b124c1e (Task 1) | FOUND |
| commit 3ccdb51 (Task 2) | FOUND |

---
*Phase: 01-foundation*
*Completed: 2026-02-24*
