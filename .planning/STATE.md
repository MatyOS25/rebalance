# Project State

## Project Reference

See: .planning/PROJECT.md (updated 2026-02-24)

**Core value:** Distribuicao automatica e inteligente de usuarios entre VLANs para que nenhuma sature, mantendo conexao estavel para 10.000+ usuarios simultaneos
**Current focus:** Phase 1 - Foundation

## Current Position

Phase: 1 of 4 (Foundation)
Plan: 2 of 2 in current phase — PHASE COMPLETE
Status: In progress
Last activity: 2026-02-24 — Completed 01-02: SQLAlchemy engine, vlan_state DDL, structlog dual-output logging

Progress: [██░░░░░░░░] 17%

## Performance Metrics

**Velocity:**
- Total plans completed: 2
- Average duration: 8.5 min
- Total execution time: 0.28 hours

**By Phase:**

| Phase | Plans | Total | Avg/Plan |
|-------|-------|-------|----------|
| 01-foundation | 2 | 17 min | 8.5 min |

**Recent Trend:**
- Last 5 plans: 01-01 (15 min), 01-02 (2 min)
- Trend: -

*Updated after each plan completion*

## Accumulated Context

### Decisions

Decisions are logged in PROJECT.md Key Decisions table.
Recent decisions affecting current work:

- Architecture: Two-process system (hook + daemon) communicating exclusively through MySQL vlan_state table; no IPC, no shared memory
- Hook integration: rlm_python only — rlm_exec is categorically prohibited (forks per auth, causes server failure under load)
- Schema: vlan_state must be InnoDB; radacct MyISAM must be converted before going live (table-level locking kills performance)
- [01-01] Config loader uses plain dict merge (merged.update(raw)) per file rather than pydantic-settings TomlConfigSettingsSource — simpler, explicit, avoids complexity for 3-file fixed layout
- [01-01] load_config() defaults to /etc/radius-rebalancer but is overridable; dev/test passes "config" string
- [01-01] VLANConfig.priority defaults to 1 for tiebreaking in VLAN selection algorithm (Plan 03)
- [01-02] get_connection() returns None on SQLATimeoutError — hook must never crash on pool exhaustion (FOUN-01)
- [01-02] Engine connects to radius DB; rebalancer DB accessed via fully-qualified names — single pool, two databases
- [01-02] ProcessorFormatter renderer per handler (not in structlog.configure()) to prevent double-rendering Pitfall 3

### Pending Todos

None yet.

### Blockers/Concerns

- [Pre-Phase 3]: FreeRADIUS version on target server must be confirmed before hook design — threading model and rlm_python API differ between v3.x and v4.x
- [Pre-Phase 3]: Authentication type (WPA2-Personal vs WPA2-Enterprise/EAP) must be confirmed — EAP inner-tunnel requires different VLAN attribute placement
- [Pre-Phase 4]: MariaDB vs MySQL on target server — library dependency differs (`libmariadb-dev` vs `default-libmysqlclient-dev`); confirm with `mysql --version`

## Session Continuity

Last session: 2026-02-24
Stopped at: Completed 01-02-PLAN.md — SQLAlchemy engine + vlan_state DDL + structlog; Phase 1 complete, ready for Phase 2
Resume file: None
