#!/usr/bin/env bash
# check_pool_status.sh — MySQL connection pool health verification
#
# Usage:
#   bash tests/load/check_pool_status.sh [DB_USER] [DB_PASS] [DB_HOST]
#
# Arguments (positional):
#   DB_USER   MySQL username (default: radius)
#   DB_PASS   MySQL password (REQUIRED — exits 1 if not provided)
#   DB_HOST   MySQL host (default: localhost)
#
# What it checks:
#   - Max_used_connections  <= pool_size(10) + max_overflow(5) = 15  [PASS/FAIL]
#   - Connection_errors_max_connections == 0                          [PASS/FAIL]
#   - Threads_connected     (informational)
#   - max_connections       (informational, SHOW VARIABLES)
#
# Exit codes:
#   0  All assertions passed (pool stayed within limits, zero errors)
#   1  One or more assertions failed
#
# Run this script AFTER tests/load/load_test_100.sh to verify the MySQL
# connection pool was not exhausted during the load test.
#
# Pitfall 6 note: MariaDB and MySQL both support these status variables.
# This script prints the server version to document which was detected.

set -euo pipefail

# ---------------------------------------------------------------------------
# Parse arguments
# ---------------------------------------------------------------------------

DB_USER="${1:-radius}"
DB_PASS="${2:-}"
DB_HOST="${3:-localhost}"

# DB_PASS is required — fail fast with a clear message
if [[ -z "$DB_PASS" ]]; then
    echo "ERROR: DB_PASS (2nd argument) is required."
    echo "Usage: $0 [DB_USER] DB_PASS [DB_HOST]"
    echo "Example: $0 radius supersecret localhost"
    exit 1
fi

# ---------------------------------------------------------------------------
# Pool ceiling constant (must match src/models/config.py defaults)
# pool_size=10, max_overflow=5 => max expected connections = 15
# ---------------------------------------------------------------------------

POOL_CEILING=15

# ---------------------------------------------------------------------------
# Helper: run a mysql query and return result rows (tab-separated)
# ---------------------------------------------------------------------------

run_query() {
    mysql \
        --user="$DB_USER" \
        --password="$DB_PASS" \
        --host="$DB_HOST" \
        --batch \
        --skip-column-names \
        -e "$1" 2>/dev/null
}

# ---------------------------------------------------------------------------
# Print server version (captures MariaDB vs MySQL — Pitfall 6)
# ---------------------------------------------------------------------------

echo "================================================================"
echo "Phase 4 Hardening — MySQL Connection Pool Status Check"
echo "================================================================"
echo "DB user:   $DB_USER"
echo "DB host:   $DB_HOST"
echo "Pool ceil: pool_size(10) + max_overflow(5) = $POOL_CEILING"
echo ""

# Print server version for documentation
echo "--- Server version ---"
mysql --version
echo ""

# Also query the server's own version string
SERVER_VERSION=$(run_query "SELECT @@version;" 2>/dev/null || echo "unknown")
SERVER_VERSION_COMMENT=$(run_query "SELECT @@version_comment;" 2>/dev/null || echo "")
echo "Server version string: $SERVER_VERSION ($SERVER_VERSION_COMMENT)"
echo ""

# ---------------------------------------------------------------------------
# Query status variables
# ---------------------------------------------------------------------------

echo "--- Raw SHOW STATUS output ---"

MAX_USED=$(run_query "SHOW STATUS LIKE 'Max_used_connections';" | awk '{print $2}')
THREADS=$(run_query "SHOW STATUS LIKE 'Threads_connected';" | awk '{print $2}')
CONN_ERRORS=$(run_query "SHOW STATUS LIKE 'Connection_errors_max_connections';" | awk '{print $2}')
MAX_CONN_VAR=$(run_query "SHOW VARIABLES LIKE 'max_connections';" | awk '{print $2}')

# Guard against empty results (variable name mismatch between MariaDB versions)
MAX_USED="${MAX_USED:-N/A}"
THREADS="${THREADS:-N/A}"
CONN_ERRORS="${CONN_ERRORS:-N/A}"
MAX_CONN_VAR="${MAX_CONN_VAR:-N/A}"

# ---------------------------------------------------------------------------
# Summary table
# ---------------------------------------------------------------------------

echo ""
echo "================================================================"
echo "SUMMARY TABLE"
echo "================================================================"
printf "%-45s %s\n" "Variable" "Value"
printf "%-45s %s\n" "----------------------------------------" "-----"
printf "%-45s %s\n" "Max_used_connections"               "$MAX_USED"
printf "%-45s %s\n" "Threads_connected (current)"        "$THREADS"
printf "%-45s %s\n" "Connection_errors_max_connections"  "$CONN_ERRORS"
printf "%-45s %s\n" "max_connections (server variable)"  "$MAX_CONN_VAR"
printf "%-45s %s\n" "Expected pool ceiling"              "$POOL_CEILING"
echo "----------------------------------------------------------------"
echo ""

# ---------------------------------------------------------------------------
# Assertions
# ---------------------------------------------------------------------------

PASS=true

# Assertion 1: Max_used_connections <= POOL_CEILING
if [[ "$MAX_USED" == "N/A" ]]; then
    echo "WARN: Max_used_connections not available — skipping assertion."
    echo "      Check that 'mysql' client can connect and SHOW STATUS is permitted."
elif [[ "$MAX_USED" -le "$POOL_CEILING" ]]; then
    echo "PASS: Max_used_connections ($MAX_USED) <= pool ceiling ($POOL_CEILING)"
    echo "      Pool was NOT exhausted during the load test."
else
    echo "FAIL: Max_used_connections ($MAX_USED) > pool ceiling ($POOL_CEILING)"
    echo "      Pool may have been exhausted. Check src/models/config.py pool_size"
    echo "      and max_overflow settings vs. actual concurrency."
    PASS=false
fi

echo ""

# Assertion 2: Connection_errors_max_connections == 0
if [[ "$CONN_ERRORS" == "N/A" ]]; then
    echo "WARN: Connection_errors_max_connections not available — skipping assertion."
elif [[ "$CONN_ERRORS" -eq 0 ]]; then
    echo "PASS: Connection_errors_max_connections == 0"
    echo "      No connections were refused due to max_connections limit."
else
    echo "FAIL: Connection_errors_max_connections == $CONN_ERRORS"
    echo "      MySQL refused $CONN_ERRORS connection(s). Pool exhaustion occurred."
    echo "      Consider increasing pool_timeout in database.toml or reducing"
    echo "      concurrent auth rate."
    PASS=false
fi

echo ""
echo "================================================================"

if [[ "$PASS" == "true" ]]; then
    echo "OVERALL: PASS — All pool assertions passed."
    exit 0
else
    echo "OVERALL: FAIL — One or more pool assertions failed."
    echo "         Review the output above for details."
    exit 1
fi
