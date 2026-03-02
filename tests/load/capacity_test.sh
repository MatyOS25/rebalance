#!/usr/bin/env bash
# capacity_test.sh
#
# VLAN capacity enforcement stress test.
#
# Proves that the atomic CLAIM_VLAN_SLOT UPDATE (HOOK-06) prevents VLAN
# over-assignment under concurrent authentication load.
#
# The test sends auth requests equal to 80% of total VLAN capacity in parallel
# (xargs -P 50), then IMMEDIATELY asserts that no VLAN has current_users >
# max_users before the monitoring daemon's 30-second poll cycle resets counters.
#
# Usage:
#   bash capacity_test.sh [HOST [SECRET [DB_USER [DB_PASS [DB_HOST]]]]]
#
# Required:
#   DB_PASS  MySQL password for DB_USER (positional arg 4, no default)
#
# Optional (positional args):
#   HOST     FreeRADIUS host (default: 127.0.0.1)
#   SECRET   RADIUS shared secret (default: testing123)
#   DB_USER  MySQL user (default: radius)
#   DB_HOST  MySQL host (default: localhost)
#
# Example:
#   bash capacity_test.sh 127.0.0.1 testing123 radius mysecretpass localhost
#
# CRITICAL TIMING NOTE (Pitfall 2):
#   The assertion SQL runs IMMEDIATELY after all radtest calls complete — NO sleep.
#   radtest does NOT create accounting records, so the daemon's next 30s poll
#   will reset current_users to 0 from radacct. The assertion window is ~30s.
#
# EXIT CODES:
#   0  PASS — no VLAN exceeded max_users
#   1  FAIL — at least one VLAN exceeded max_users (capacity violation detected)

set -euo pipefail

# ---------------------------------------------------------------------------
# Configuration (positional args with defaults)
# ---------------------------------------------------------------------------

HOST="${1:-127.0.0.1}"
SECRET="${2:-testing123}"
DB_USER="${3:-radius}"
DB_PASS="${4:-}"   # Required — no default
DB_HOST="${5:-localhost}"
LOG_FILE="${LOG_FILE:-/var/log/radius-rebalancer/rebalancer.log}"

# ---------------------------------------------------------------------------
# Argument validation
# ---------------------------------------------------------------------------

if [[ -z "${DB_PASS}" ]]; then
    echo "ERROR: DB_PASS is required (positional arg 4)" >&2
    echo "Usage: bash capacity_test.sh HOST SECRET DB_USER DB_PASS [DB_HOST]" >&2
    exit 1
fi

MYSQL_CMD="mysql -u${DB_USER} -p${DB_PASS} -h${DB_HOST} --batch --skip-column-names"

echo "============================================================"
echo " VLAN Capacity Enforcement Test"
echo "============================================================"
echo " FreeRADIUS: ${HOST} (secret: ${SECRET})"
echo " MySQL:      ${DB_USER}@${DB_HOST}"
echo " Log file:   ${LOG_FILE}"
echo "============================================================"
echo ""

# ---------------------------------------------------------------------------
# Step 1: Pre-flight — query total VLAN capacity
# ---------------------------------------------------------------------------

echo "[1/6] Querying total VLAN capacity..."

TOTAL_CAPACITY=$(${MYSQL_CMD} -e \
    "SELECT COALESCE(SUM(max_users), 0) FROM rebalancer.vlan_state WHERE is_active = 1;" \
    2>/dev/null || true)

if [[ -z "${TOTAL_CAPACITY}" || "${TOTAL_CAPACITY}" -eq 0 ]]; then
    echo "ERROR: Could not query total capacity or no active VLANs found." >&2
    echo "       Ensure rebalancer.vlan_state has rows with is_active = 1." >&2
    exit 1
fi

echo "  Total VLAN capacity (SUM of max_users for active VLANs): ${TOTAL_CAPACITY}"

# ---------------------------------------------------------------------------
# Step 2: Calculate auth count (80% of total capacity, rounded up)
# ---------------------------------------------------------------------------

# 80% of capacity rounded up using integer arithmetic: (capacity * 80 + 99) / 100
AUTH_COUNT=$(( (TOTAL_CAPACITY * 80 + 99) / 100 ))

echo ""
echo "[2/6] Auth count to send: ${AUTH_COUNT} (80% of ${TOTAL_CAPACITY})"

# ---------------------------------------------------------------------------
# Step 3: Ensure test users exist in radcheck
# ---------------------------------------------------------------------------

echo ""
echo "[3/6] Ensuring test users exist in radius.radcheck..."

# Generate users up to AUTH_COUNT via batch INSERT IGNORE.
# Uses a cross-join row generator to produce N rows without requiring a
# numbers table. Creates loadtest001 through loadtest{AUTH_COUNT} with
# Cleartext-Password := testpass.
#
# The LPAD pads to at least 3 digits; users above 999 get natural width (e.g., loadtest1234).
${MYSQL_CMD} -e "
INSERT IGNORE INTO radius.radcheck (username, attribute, op, value)
SELECT
    CONCAT('loadtest', LPAD(n, 3, '0')),
    'Cleartext-Password',
    ':=',
    'testpass'
FROM (
    SELECT (@row := @row + 1) AS n
    FROM information_schema.columns c1,
         information_schema.columns c2,
         (SELECT @row := 0) r
    LIMIT ${AUTH_COUNT}
) nums;
" 2>/dev/null

ACTUAL_USERS=$(${MYSQL_CMD} -e \
    "SELECT COUNT(*) FROM radius.radcheck WHERE username LIKE 'loadtest%' AND attribute = 'Cleartext-Password';" \
    2>/dev/null || echo "0")

echo "  loadtest users in radcheck: ${ACTUAL_USERS}"

if [[ "${ACTUAL_USERS}" -lt "${AUTH_COUNT}" ]]; then
    echo "WARNING: Only ${ACTUAL_USERS} users exist but ${AUTH_COUNT} are needed." >&2
    echo "         Some auth requests may fail with Access-Reject." >&2
fi

# ---------------------------------------------------------------------------
# Step 4: Send AUTH_COUNT parallel radtest invocations
# ---------------------------------------------------------------------------

echo ""
echo "[4/6] Sending ${AUTH_COUNT} parallel auth requests (xargs -P 50)..."
echo "      TIMING: Assertion SQL runs immediately after — do not interrupt."
echo ""

LOAD_START=$(date +%s)

# -P 50: cap at 50 concurrent processes to avoid fork-bombing the system.
# 50 concurrent processes is sufficient to stress the InnoDB row-level lock.
# The GIL serializes Python calls in rlm_python, but PyMySQL releases the
# GIL during DB socket I/O — this is when CLAIM_VLAN_SLOT races occur.
seq 1 "${AUTH_COUNT}" \
    | xargs -P 50 -I{} bash -c \
        'radtest "loadtest$(printf "%03d" {})" testpass '"${HOST}"' 0 '"${SECRET}"' >/dev/null 2>&1 || true'

LOAD_END=$(date +%s)
LOAD_DURATION=$(( LOAD_END - LOAD_START ))

echo "  Load test complete. Duration: ${LOAD_DURATION}s"
echo "  IMMEDIATELY running SQL assertion (daemon poll window: ~30s)..."
echo ""

# ---------------------------------------------------------------------------
# Step 5: SQL assertion — IMMEDIATELY after load test (no sleep)
# ---------------------------------------------------------------------------

echo "[5/6] SQL Assertions"
echo "------------------------------------------------------------"

# Status report
echo "  VLAN utilization report:"
${MYSQL_CMD} --table -e "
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
" 2>/dev/null || echo "  (Could not retrieve VLAN status)"

echo ""

# Violation count assertion
VIOLATIONS=$(${MYSQL_CMD} -e \
    "SELECT COUNT(*) FROM rebalancer.vlan_state WHERE current_users > max_users AND is_active = 1;" \
    2>/dev/null || echo "-1")

if [[ "${VIOLATIONS}" -eq -1 ]]; then
    echo "ERROR: Could not run violation assertion query." >&2
    exit 1
fi

# Distribution check: warn if any active VLAN has 0 users after 80% load.
# The selection algorithm should distribute load across VLANs proportionally
# to available capacity — not pile all sessions onto one VLAN.
echo "  VLANs with zero users after ${AUTH_COUNT}-auth load test:"
ZERO_USER_VLANS=$(${MYSQL_CMD} -e \
    "SELECT COUNT(*) FROM rebalancer.vlan_state WHERE is_active = 1 AND current_users = 0;" \
    2>/dev/null || echo "0")

TOTAL_ACTIVE_VLANS=$(${MYSQL_CMD} -e \
    "SELECT COUNT(*) FROM rebalancer.vlan_state WHERE is_active = 1;" \
    2>/dev/null || echo "0")

if [[ "${ZERO_USER_VLANS}" -gt 0 && "${TOTAL_ACTIVE_VLANS}" -gt 1 ]]; then
    echo "WARNING: ${ZERO_USER_VLANS} of ${TOTAL_ACTIVE_VLANS} active VLANs have 0 users after load test."
    echo "         Expected: load distributed across all active VLANs proportionally."
    echo "         Check composite score algorithm in vlan_balancer.py."
    ${MYSQL_CMD} --table -e \
        "SELECT vlan_id, vlan_name, current_users FROM rebalancer.vlan_state WHERE is_active = 1 AND current_users = 0 ORDER BY vlan_id;" \
        2>/dev/null || true
fi

echo ""

# ---------------------------------------------------------------------------
# Step 6: Log analysis (informational — does not affect exit code)
# ---------------------------------------------------------------------------

echo "[6/6] Log Analysis (informational)"
echo "------------------------------------------------------------"

if [[ ! -f "${LOG_FILE}" ]]; then
    echo "  Log file not found: ${LOG_FILE}"
    echo "  Skipping log analysis. Set LOG_FILE env var to override path."
else
    # Total assignment count from logs
    ASSIGNED_COUNT=$(grep -c '"event":"hook.vlan_assigned"' "${LOG_FILE}" 2>/dev/null || \
                     grep -c 'hook.vlan_assigned' "${LOG_FILE}" 2>/dev/null || echo "0")
    echo "  hook.vlan_assigned events in log:  ${ASSIGNED_COUNT}"
    echo "  Expected (AUTH_COUNT):             ${AUTH_COUNT}"

    if [[ "${ASSIGNED_COUNT}" -ne "${AUTH_COUNT}" ]]; then
        echo "WARNING: Assignment count (${ASSIGNED_COUNT}) differs from auth count (${AUTH_COUNT})."
        echo "         Some auths may not have produced assignment log events (FOUN-03 concern)."
        echo "         Note: Count reflects full log file, not just this test run."
    fi

    echo ""

    # Per-VLAN assignment distribution
    echo "  Per-VLAN assignment distribution (from last ${AUTH_COUNT} log lines):"
    if command -v jq >/dev/null 2>&1; then
        # jq available: parse structured JSON logs
        grep 'hook.vlan_assigned' "${LOG_FILE}" 2>/dev/null \
            | tail -n "${AUTH_COUNT}" \
            | jq -r '.vlan_id' 2>/dev/null \
            | sort \
            | uniq -c \
            | sort -rn \
            | awk '{printf "    VLAN %-6s : %d assignments\n", $2, $1}' \
            || echo "    (jq parse failed — log may use non-JSON format)"
    else
        # Fallback: grep + sed for vlan_id from structured log lines
        grep 'hook.vlan_assigned' "${LOG_FILE}" 2>/dev/null \
            | tail -n "${AUTH_COUNT}" \
            | grep -oE '"vlan_id"[: ]+[0-9]+' \
            | grep -oE '[0-9]+$' \
            | sort \
            | uniq -c \
            | sort -rn \
            | awk '{printf "    VLAN %-6s : %d assignments\n", $2, $1}' \
            || echo "    (Could not parse vlan_id from log lines)"
    fi

    echo ""

    # Hash fallback count
    HASH_FALLBACK_COUNT=$(grep -c 'hook.using_hash_fallback' "${LOG_FILE}" 2>/dev/null || echo "0")
    if [[ "${HASH_FALLBACK_COUNT}" -gt 0 ]]; then
        echo "WARNING: ${HASH_FALLBACK_COUNT} hash fallback event(s) detected."
        echo "         Hash fallback means cache/DB path failed for some requests."
        echo "         In a healthy test, this count should be 0."
    else
        echo "  hook.using_hash_fallback events:  ${HASH_FALLBACK_COUNT} (OK)"
    fi

    # Claim failure count
    CLAIM_FAILED_COUNT=$(grep -c 'hook.vlan_claim_failed' "${LOG_FILE}" 2>/dev/null || echo "0")
    echo "  hook.vlan_claim_failed events:    ${CLAIM_FAILED_COUNT} (INFO — normal under contention)"
fi

echo ""
echo "============================================================"

# ---------------------------------------------------------------------------
# Final result
# ---------------------------------------------------------------------------

if [[ "${VIOLATIONS}" -gt 0 ]]; then
    echo " RESULT: FAIL"
    echo " VLAN over-assignment detected: ${VIOLATIONS} VLAN(s) exceeded max_users."
    echo " The atomic CLAIM_VLAN_SLOT UPDATE did NOT prevent over-assignment."
    echo " Check HOOK-06 implementation in src/db/queries.py."
    echo "============================================================"
    exit 1
else
    echo " RESULT: PASS"
    echo " No VLAN exceeded max_users after ${AUTH_COUNT} concurrent auths."
    echo " Atomic CLAIM_VLAN_SLOT UPDATE (HOOK-06) is working correctly."
    echo "============================================================"
    exit 0
fi
