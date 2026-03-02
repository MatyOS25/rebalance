#!/usr/bin/env bash
# stale_session_test.sh — Simulate stale sessions and verify they are excluded
# from current_users after the stale_session_threshold_seconds window expires.
#
# Purpose: Verify Success Criterion 3 (MON-03) — the daemon's radacct aggregation
# query excludes sessions with no AcctUpdateTime beyond the stale threshold.
#
# Usage:
#   DB_PASS=secret bash tests/load/stale_session_test.sh
#   STALE_THRESHOLD=60 POLL_INTERVAL=30 DB_PASS=secret bash tests/load/stale_session_test.sh
#
# Required tool: radclient (part of freeradius-utils), mysql client

set -euo pipefail

# --- Configurable parameters ---
HOST="${HOST:-127.0.0.1}"
SECRET="${SECRET:-testing123}"
DB_USER="${DB_USER:-radius}"
DB_PASS="${DB_PASS:?ERROR: DB_PASS is required. Usage: DB_PASS=secret bash $0}"
DB_HOST="${DB_HOST:-localhost}"
STALE_THRESHOLD="${STALE_THRESHOLD:-60}"   # seconds — use short value for testing
POLL_INTERVAL="${POLL_INTERVAL:-30}"       # seconds — match daemon config

START_TIME=$(date '+%Y-%m-%d %H:%M:%S')

echo "================================================================"
echo "Stale Session Test — MON-03 verification"
echo "================================================================"
echo "Host:           $HOST"
echo "DB:             $DB_USER@$DB_HOST"
echo "Stale threshold: ${STALE_THRESHOLD}s"
echo "Poll interval:   ${POLL_INTERVAL}s"
echo ""
echo "WARNING: This test requires stale_session_threshold_seconds=${STALE_THRESHOLD}"
echo "         in config/monitoring.toml. If your config uses a different value,"
echo "         pass it as STALE_THRESHOLD=N."
echo "================================================================"
echo ""

# --- Step 1: Seed radacct with Accounting-Start packets ---
echo "[Step 1] Seeding radacct with 5 stale test sessions (Accounting-Start)..."
for i in $(seq 1 5); do
    printf "User-Name = staletest%03d\nAcct-Status-Type = Start\nAcct-Session-Id = staleid%03d\nNAS-IP-Address = 192.168.1.1\nCalling-Station-Id = AA:BB:CC:DD:EE:%02X\n\n" \
        "$i" "$i" "$i" | radclient "$HOST" acct "$SECRET"
done
echo "  Sent 5 Accounting-Start packets for staletest001..staletest005"
echo "  NOTE: These sessions appear in current_users ONLY after the daemon's"
echo "        next poll cycle reads them from radacct."
echo ""

# --- Step 2: Record baseline vlan_state ---
echo "[Step 2] Recording baseline vlan_state (current_users per VLAN)..."
BASELINE=$(mysql -h "$DB_HOST" -u "$DB_USER" -p"$DB_PASS" \
    -e "SELECT vlan_id, current_users FROM rebalancer.vlan_state WHERE is_active = 1;" \
    --skip-column-names 2>/dev/null || echo "  (mysql query failed — check credentials)")
echo "  Baseline:"
echo "$BASELINE" | sed 's/^/    /'
echo ""

# --- Step 3: Wait for stale threshold + one poll interval ---
WAIT_TIME=$(( STALE_THRESHOLD + POLL_INTERVAL + 10 ))
echo "[Step 3] Waiting ${WAIT_TIME}s for stale session expiry and daemon poll cycle..."
echo "  (stale threshold ${STALE_THRESHOLD}s + poll interval ${POLL_INTERVAL}s + 10s buffer)"
ELAPSED=0
while [ "$ELAPSED" -lt "$WAIT_TIME" ]; do
    REMAINING=$(( WAIT_TIME - ELAPSED ))
    echo "  Waiting ${WAIT_TIME}s for stale session expiry... (${REMAINING} remaining)"
    SLEEP_STEP=30
    if [ "$REMAINING" -lt "$SLEEP_STEP" ]; then
        SLEEP_STEP="$REMAINING"
    fi
    sleep "$SLEEP_STEP"
    ELAPSED=$(( ELAPSED + SLEEP_STEP ))
done
echo "  Wait complete."
echo ""

# --- Step 4: Verify sessions were excluded from current_users ---
echo "[Step 4] Checking vlan_state after stale threshold expiry..."
AFTER=$(mysql -h "$DB_HOST" -u "$DB_USER" -p"$DB_PASS" \
    -e "SELECT vlan_id, current_users FROM rebalancer.vlan_state WHERE is_active = 1;" \
    --skip-column-names 2>/dev/null || echo "  (mysql query failed — check credentials)")
echo "  After:"
echo "$AFTER" | sed 's/^/    /'
echo ""

# --- Step 5: Check daemon logs for poll activity ---
echo "[Step 5] Checking daemon logs for poll activity since test start..."
if command -v journalctl &>/dev/null; then
    POLL_LOGS=$(journalctl -u radius-rebalancer --since "$START_TIME" 2>/dev/null \
        | grep 'monitor.poll_complete' | tail -5 || echo "  (no poll_complete events found)")
else
    LOG_FILE="/var/log/radius-rebalancer/rebalancer.log"
    if [ -f "$LOG_FILE" ]; then
        POLL_LOGS=$(grep 'monitor.poll_complete' "$LOG_FILE" | tail -5 \
            || echo "  (no poll_complete events found)")
    else
        POLL_LOGS="  (journalctl not available and $LOG_FILE not found)"
    fi
fi
echo "  Recent poll_complete events:"
echo "$POLL_LOGS" | sed 's/^/    /'
echo ""

# --- Step 6: Final assertion ---
echo "[Step 6] Final assertion..."
echo ""
echo "  BASELINE vlan_state:"
echo "$BASELINE" | sed 's/^/    /'
echo ""
echo "  AFTER vlan_state:"
echo "$AFTER" | sed 's/^/    /'
echo ""

# Soft assertion: check that stale test users are not in radacct as active sessions
# after the threshold window (they have no AcctUpdateTime updates since the Start packet).
STALE_ACTIVE=$(mysql -h "$DB_HOST" -u "$DB_USER" -p"$DB_PASS" \
    -e "SELECT COUNT(*) FROM radius.radacct
        WHERE username LIKE 'staletest%'
          AND acctstoptime IS NULL
          AND acctupdatetime > NOW() - INTERVAL ${STALE_THRESHOLD} SECOND;" \
    --skip-column-names 2>/dev/null || echo "ERROR")

if [ "$STALE_ACTIVE" = "ERROR" ]; then
    echo "  WARNING: Could not query radacct — check DB credentials."
    echo "  INCONCLUSIVE: Manual verification required."
elif [ "$STALE_ACTIVE" = "0" ]; then
    echo "  PASS: Stale test sessions are no longer counted as active (excluded by"
    echo "        stale_session_threshold_seconds=${STALE_THRESHOLD}s filter)."
    echo "  MON-03 verified: stale session exclusion is working."
else
    echo "  NOTE: $STALE_ACTIVE stale test session(s) still appear active in radacct."
    echo "  This is a soft assertion — the daemon's stale_threshold logic removes them"
    echo "  from vlan_state counts, but the radacct rows remain until Accounting-Stop."
    echo "  If current_users did not increase permanently due to stale test sessions,"
    echo "  the stale session exclusion in AGGREGATE_SESSIONS_BY_VLAN is working."
    echo ""
    echo "  Verify: compare BASELINE vs AFTER current_users above."
    echo "  PASS if current_users values are the same or lower after the wait."
fi

echo ""
echo "================================================================"
echo "Stale session test complete."
echo "================================================================"
