-- Pre-create 100 load test users for Phase 4 hardening tests.
-- Run:     mysql -u radius -p"${DB_PASS}" < tests/load/gen_load_users.sql
-- Cleanup: DELETE FROM radius.radcheck WHERE username LIKE 'loadtest%';
--
-- Uses INSERT IGNORE so the script is idempotent (safe to re-run without
-- duplicate-key errors). Generates users loadtest001 through loadtest100,
-- all with Cleartext-Password := testpass.
--
-- Requires: radius.radcheck table exists (standard FreeRADIUS schema).
-- The information_schema.columns cross-join produces at least 100 rows on
-- any standard MySQL/MariaDB installation.

INSERT IGNORE INTO radius.radcheck (username, attribute, op, value)
SELECT
    CONCAT('loadtest', LPAD(n, 3, '0')),
    'Cleartext-Password',
    ':=',
    'testpass'
FROM (
    SELECT @row := @row + 1 AS n
    FROM information_schema.columns,
         (SELECT @row := 0) r
    LIMIT 100
) nums;

-- Verify: SELECT COUNT(*) FROM radius.radcheck WHERE username LIKE 'loadtest%';
-- Expected: 100
