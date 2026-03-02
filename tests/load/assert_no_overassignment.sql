-- assert_no_overassignment.sql
--
-- VLAN capacity violation assertion queries for the capacity enforcement load test.
--
-- CRITICAL TIMING NOTE:
--   Run this query IMMEDIATELY after the load test completes.
--   The monitoring daemon's 30-second poll overwrites current_users with radacct truth.
--   Since radtest/radclient does NOT send Accounting-Start packets, radacct will show 0
--   sessions, and the daemon will reset current_users to 0 on its next poll cycle.
--   The test window is approximately 30 seconds from load test completion.
--
-- Usage:
--   mysql -u <user> -p<pass> < assert_no_overassignment.sql
--   OR (with explicit host):
--   mysql -u <user> -p<pass> -h <host> < assert_no_overassignment.sql

-- ---------------------------------------------------------------------------
-- Query 1: Status report (informational)
-- Shows utilization per active VLAN. 'OVER-ASSIGNED' rows indicate violations.
-- ---------------------------------------------------------------------------

SELECT
    vlan_id,
    vlan_name,
    current_users,
    max_users,
    ROUND(current_users / max_users * 100, 1) AS utilization_pct,
    CASE WHEN current_users > max_users THEN 'OVER-ASSIGNED' ELSE 'OK' END AS status
FROM rebalancer.vlan_state
WHERE is_active = 1
ORDER BY vlan_id;

-- ---------------------------------------------------------------------------
-- Query 2: Assertion gate (pass/fail)
-- Must return 0 violations. Any value > 0 means the atomic CLAIM_VLAN_SLOT
-- UPDATE failed to prevent over-assignment under concurrent load.
-- The WHERE condition mirrors the guard in CLAIM_VLAN_SLOT:
--   AND current_users < max_users
-- A non-zero result means at least one VLAN accepted more concurrent sessions
-- than its configured max_users, which would be a HOOK-06 correctness failure.
-- ---------------------------------------------------------------------------

SELECT COUNT(*) AS violations
FROM rebalancer.vlan_state
WHERE current_users > max_users AND is_active = 1;
-- Expected result: 0
-- Non-zero result: FAIL — atomic UPDATE did not prevent over-assignment
