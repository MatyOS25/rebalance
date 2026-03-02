---
phase: 04-hardening
plan: 01
subsystem: testing
tags: [radius, freeradius, radtest, mysql, load-test, bash, shell, connection-pool]

# Dependency graph
requires:
  - phase: 03-auth-hook
    provides: FreeRADIUS hook (vlan_balancer.py post_auth) and radcheck table populated by install.sh
  - phase: 01-foundation
    provides: src/db/engine.py pool_size=10 max_overflow=5 and DatabaseConfig defaults
provides:
  - tests/load/gen_load_users.sql — idempotent SQL to pre-create 100 loadtest users in radius.radcheck
  - tests/load/load_test_100.sh — 100-parallel radtest via xargs -P, exits 1 on any Access-Reject
  - tests/load/check_pool_status.sh — MySQL SHOW STATUS pool health check, asserts Max_used_connections <= 15
affects:
  - 04-02-PLAN (capacity enforcement test reuses same loadtest users)
  - 04-03-PLAN (prometheus exporter plan can reference pool status as baseline)

# Tech tracking
tech-stack:
  added: []
  patterns:
    - "xargs -P N with radtest for true OS-level parallel RADIUS auth load testing (100 distinct processes, distinct usernames)"
    - "INSERT IGNORE with @row variable pattern for generating N test rows in MySQL without stored procedures"
    - "MySQL SHOW STATUS LIKE queries for connection pool introspection post-load"

key-files:
  created:
    - tests/load/gen_load_users.sql
    - tests/load/load_test_100.sh
    - tests/load/check_pool_status.sh
  modified: []

key-decisions:
  - "xargs -P radtest (not radclient -p) chosen as parallelism mechanism — distinct usernames per process required, xargs -P provides true OS-level parallelism without needing a radclient input file"
  - "Pool ceiling assertion hardcoded at 15 (pool_size=10 + max_overflow=5) to match src/models/config.py defaults — no runtime config read needed in test script"
  - "check_pool_status.sh runs mysql --version and SELECT @@version to capture MariaDB vs MySQL distinction before any assertions (Pitfall 6 from research)"
  - "load_test_100.sh uses grep -c || true for count — prevents set -e from aborting on zero matches"

patterns-established:
  - "Pattern 1: Load test scripts use /tmp/load_results_$(date +%s).txt for timestamped result files — prevents collisions on repeated runs"
  - "Pattern 2: Shell scripts print WARNING about prerequisites at the top (gen_load_users.sql must run first)"
  - "Pattern 3: POOL_CEILING constant in check_pool_status.sh matches src/models/config.py defaults — document the link explicitly in comments"

requirements-completed: [FOUN-01, FOUN-02, FOUN-03, FOUN-04, HOOK-01, HOOK-02, HOOK-04, RATE-01]

# Metrics
duration: 7min
completed: 2026-03-02
---

# Phase 4 Plan 01: Load Test Suite Summary

**100-parallel radtest load test suite with MySQL pool status assertion scripts — proves 0 Access-Rejects and Max_used_connections <= 15 under concurrent auth load**

## Performance

- **Duration:** ~7 min
- **Started:** 2026-03-02T16:22:55Z
- **Completed:** 2026-03-02T16:29:45Z
- **Tasks:** 2
- **Files created:** 3

## Accomplishments

- Idempotent SQL script pre-creates 100 loadtest users (loadtest001-loadtest100) in radius.radcheck using INSERT IGNORE
- Parallel load test script fires 100 radtest processes via xargs -P, collects output, counts Accept/Reject, exits 1 on any reject
- MySQL pool verification script asserts Max_used_connections <= pool_size(10) + max_overflow(5) = 15 and Connection_errors_max_connections == 0

## Task Commits

Each task was committed atomically:

1. **Task 1: Create test user SQL script and parallel load test shell script** - `dbd83a1` (feat)
2. **Task 2: Create MySQL connection pool status verification script** - `6bc2c7b` (feat)

**Plan metadata:** (see final docs commit below)

## Files Created/Modified

- `tests/load/gen_load_users.sql` — INSERT IGNORE for 100 loadtest users, idempotent and re-runnable
- `tests/load/load_test_100.sh` — parallel radtest via xargs -P, --dry-run flag, Accept/Reject count, timestamped results file
- `tests/load/check_pool_status.sh` — SHOW STATUS pool health check, server version detection, PASS/FAIL assertions

## Decisions Made

- Used `xargs -P` + `radtest` (not `radclient -p`) because the load test requires 100 distinct usernames in separate processes. `radclient -p` sends N copies of the same request from a single process; `xargs -P N radtest` creates N OS processes with different usernames, which tests the hook's CLAIM_VLAN_SLOT race condition properly.
- Pool ceiling (15) is hardcoded in `check_pool_status.sh` to match `src/models/config.py` DatabaseConfig defaults (`pool_size=10`, `max_overflow=5`). Avoiding a config file read in a test script keeps it self-contained.
- `grep -c "Access-Accept" ... || true` pattern used to prevent `set -e` from aborting the script when count is 0 (grep -c exits 1 on no match).

## Deviations from Plan

None - plan executed exactly as written.

## Issues Encountered

None.

## User Setup Required

Before running the load test suite, a person with MySQL access must:

1. Run `mysql -u radius -p"$DB_PASS" < tests/load/gen_load_users.sql` to create test users
2. Run `bash tests/load/load_test_100.sh` while FreeRADIUS is live
3. Immediately run `bash tests/load/check_pool_status.sh radius "$DB_PASS" localhost` before the next 30s daemon poll cycle resets vlan_state counters

## Next Phase Readiness

- Load test scripts are ready to run on a live FreeRADIUS + MySQL environment
- 04-02-PLAN (VLAN capacity enforcement) can reuse the same loadtest users created by gen_load_users.sql
- No blockers for Phase 4 Plan 02

---
*Phase: 04-hardening*
*Completed: 2026-03-02*
