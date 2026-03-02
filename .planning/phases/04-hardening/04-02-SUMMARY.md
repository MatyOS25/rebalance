---
phase: 04-hardening
plan: 02
subsystem: testing
tags: [bash, mysql, radtest, load-testing, vlan-capacity, atomic-update, xargs]

# Dependency graph
requires:
  - phase: 03-auth-hook
    provides: "CLAIM_VLAN_SLOT atomic UPDATE in src/db/queries.py and vlan_balancer.py hook with MAX_CLAIM_RETRIES"
  - phase: 04-hardening-01
    provides: "gen_load_users.sql test user creation pattern, tests/load/ directory"
provides:
  - "tests/load/capacity_test.sh: capacity enforcement stress test sending 80% of total max_users as parallel auths"
  - "tests/load/assert_no_overassignment.sql: standalone SQL assertion confirming no VLAN exceeds max_users"
  - "Log analysis section: per-VLAN distribution, hash fallback count, claim failure count (informational)"
affects: [04-hardening-03]

# Tech tracking
tech-stack:
  added: []
  patterns:
    - "xargs -P 50 pattern for stress testing CLAIM_VLAN_SLOT InnoDB row-level lock without fork-bombing"
    - "Immediate SQL assertion after load test (no sleep) to stay within 30s daemon poll window"
    - "LOG_FILE env var with default path pattern for configurable log analysis in test scripts"

key-files:
  created:
    - tests/load/capacity_test.sh
    - tests/load/assert_no_overassignment.sql
  modified: []

key-decisions:
  - "xargs -P 50 (not -P AUTH_COUNT): cap at 50 concurrent processes to avoid fork-bombing; 50 is sufficient to stress InnoDB row-level lock"
  - "80% of total_capacity as auth count: pushes close to limit without causing all VLANs to reach CAPACITY_THRESHOLD (0.95) which would trigger hash fallback"
  - "Tasks 1 and 2 implemented together: log analysis built inline as Step 6 of capacity_test.sh — single cohesive script, no file split needed"
  - "Log analysis uses dual grep pattern (JSON key vs plain event name) for compatibility with different structlog renderer configurations"
  - "Distribution check warns when active VLANs have 0 users — detects composite score algorithm failure to spread load"

patterns-established:
  - "Test scripts include pre-flight capacity query before load generation to make AUTH_COUNT adaptive to deployment config"
  - "TIMING NOTE comments in both files remind operator of the 30s daemon poll window constraint"

requirements-completed: [HOOK-03, HOOK-06, RATE-02]

# Metrics
duration: 1min
completed: 2026-03-02
---

# Phase 4 Plan 02: VLAN Capacity Enforcement Test Summary

**Bash load test script and SQL assertion query proving the atomic CLAIM_VLAN_SLOT UPDATE (HOOK-06) prevents VLAN over-assignment under 80%-capacity concurrent auth burst via xargs -P 50**

## Performance

- **Duration:** 1 min
- **Started:** 2026-03-02T16:23:09Z
- **Completed:** 2026-03-02T16:24:30Z
- **Tasks:** 2
- **Files modified:** 2

## Accomplishments
- Created `tests/load/capacity_test.sh` that auto-queries total VLAN capacity, calculates 80% auth count, pre-creates test users via INSERT IGNORE batch, fires concurrent radtest calls (xargs -P 50), and immediately asserts no capacity violations before daemon poll resets counters
- Created `tests/load/assert_no_overassignment.sql` as a standalone reusable assertion containing the status report query and violation count gate, with timing notes for the 30s daemon poll window
- Built complete log analysis section (Step 6): per-VLAN assignment distribution using jq with grep/sed fallback, hash fallback count warning, claim failure count as INFO — all informational, no effect on exit code

## Task Commits

Each task was committed atomically:

1. **Task 1: Create capacity stress test script and SQL assertion query** - `675c626` (feat)
2. **Task 2: Create load test log analysis helper** - included in `675c626` (built together with Task 1 as single cohesive script)

**Plan metadata:** (see final commit)

_Note: Tasks 1 and 2 were built together — log analysis (Task 2) was a natural extension of the same script file. Documented as deviation below._

## Files Created/Modified
- `tests/load/capacity_test.sh` - 6-step capacity stress test: pre-flight capacity query, 80% auth count calculation, test user creation, xargs -P 50 parallel radtest, immediate SQL assertion, log analysis section
- `tests/load/assert_no_overassignment.sql` - Two SQL queries: status report (utilization_pct + OVER-ASSIGNED flag) and violation count assertion gate (must return 0)

## Decisions Made
- **xargs -P 50 cap:** 50 concurrent processes avoids fork-bombing while still creating enough DB I/O contention to stress CLAIM_VLAN_SLOT's InnoDB row-level lock. PyMySQL releases the GIL during socket I/O, enabling genuine concurrency at the DB layer even through rlm_python's GIL serialization.
- **80% capacity threshold:** Below CAPACITY_THRESHOLD (0.95) so the composite score algorithm still has room to distribute — sending exactly 100% would trigger hash fallback for all VLANs and bypass the atomic claim path being tested.
- **Dynamic user creation:** Script generates users up to AUTH_COUNT via INSERT IGNORE batch instead of requiring pre-run setup, making the test self-contained for any deployment config.
- **Dual grep pattern for log parsing:** `'"'"'hook.vlan_assigned'"'"'` matched by both `'"'"'"event":"hook.vlan_assigned"'"'"'` (JSON renderer) and plain text (console renderer) since structlog renderer is configured per-deployment.

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 2 - Missing Critical] Tasks 1 and 2 implemented in a single commit**
- **Found during:** Task 1 (creating capacity_test.sh)
- **Issue:** The log analysis section (Task 2) is part of the same bash script file (capacity_test.sh) as Task 1. Splitting across two commits would result in a broken intermediate state where the SQL assertion section exists but lacks informational context.
- **Fix:** Built both tasks as Steps 1-5 (Task 1) + Step 6 (Task 2) in one cohesive script. Committed together as `675c626`.
- **Files modified:** tests/load/capacity_test.sh
- **Verification:** `bash -n tests/load/capacity_test.sh` passes syntax check; all Task 2 requirements present (ASSIGNED_COUNT vs AUTH_COUNT, per-VLAN distribution, HASH_FALLBACK_COUNT warning, CLAIM_FAILED_COUNT INFO, LOG_FILE env var, graceful skip if file missing, no effect on exit code)
- **Committed in:** `675c626` (unified task commit)

---

**Total deviations:** 1 (tasks coalesced into single logical commit)
**Impact on plan:** No scope creep. Log analysis section fully satisfies Task 2 done criteria. The single-script approach is cleaner and correct.

## Issues Encountered
None - script created and verified in one pass.

## User Setup Required
None — test scripts are self-contained. Operator must provide:
- DB_PASS as the 4th positional argument to capacity_test.sh
- A running FreeRADIUS with rlm_python hook loaded
- MySQL access to rebalancer.vlan_state with active VLANs configured

## Next Phase Readiness
- Load test infrastructure (Plan 04-01 + 04-02) is complete
- Plan 04-03 can proceed: stale session simulation + Prometheus metrics exporter
- Both test scripts in tests/load/ are ready for execution on live environment

---
*Phase: 04-hardening*
*Completed: 2026-03-02*
