#!/usr/bin/env bash
# hash_fallback_test.sh — Verify HOOK-05: hash fallback returns Access-Accept
# when MySQL is unavailable.
#
# Purpose: Verify that the FreeRADIUS hook falls back to the pre-computed hash
# stored in the hook module when MySQL is stopped, ensuring authentication
# continues even during DB outages.
#
# Usage:
#   bash tests/load/hash_fallback_test.sh
#   HOST=192.168.1.1 SECRET=mypass bash tests/load/hash_fallback_test.sh
#
# Required tools: radtest (freeradius-utils), systemctl, sudo
#
# WARNING: This test will STOP MySQL temporarily. Only run on a test/staging
#          environment. Ensure no critical production traffic is active.

set -euo pipefail

# --- Configurable parameters ---
HOST="${HOST:-127.0.0.1}"
SECRET="${SECRET:-testing123}"
DB_SERVICE="${DB_SERVICE:-mysql}"

# Test user — must exist in radcheck with a known password.
# If not present, add via: INSERT INTO radius.radcheck (username, attribute, op, value)
# VALUES ('hashfallback001', 'Cleartext-Password', ':=', 'testpass');
TEST_USER="hashfallback001"
TEST_PASS="testpass"

OVERALL_PASS=0

echo "================================================================"
echo "Hash Fallback Test — HOOK-05 verification"
echo "================================================================"
echo "Host:       $HOST"
echo "DB service: $DB_SERVICE"
echo "Test user:  $TEST_USER"
echo ""
echo "WARNING: This test will stop MySQL temporarily."
echo "         Ensure you have root/sudo access and no critical production traffic."
echo "================================================================"
echo ""

# --- Trap: always restart MySQL on exit to avoid leaving DB stopped ---
# This runs even if the script exits due to set -e or an error.
trap 'echo ""; echo "[CLEANUP] Ensuring MySQL is running..."; sudo systemctl start "$DB_SERVICE" 2>/dev/null || true; echo "  MySQL start command issued."' EXIT

# --- Step 1: Baseline auth (MySQL running) ---
echo "[Step 1] Baseline authentication with MySQL running..."
BASELINE_OUTPUT=$(radtest "$TEST_USER" "$TEST_PASS" "$HOST" 0 "$SECRET" 2>&1 || true)
echo "  radtest output:"
echo "$BASELINE_OUTPUT" | sed 's/^/    /'
echo ""

if echo "$BASELINE_OUTPUT" | grep -q "Access-Accept"; then
    echo "  OK: Baseline auth returned Access-Accept."
elif echo "$BASELINE_OUTPUT" | grep -q "Access-Reject"; then
    echo "FAIL: Baseline auth returned Access-Reject."
    echo "  Is FreeRADIUS running with the hash fallback hook active?"
    echo "  Does the test user '$TEST_USER' exist in radcheck with password '$TEST_PASS'?"
    echo "  Add via:"
    echo "    mysql -e \"INSERT INTO radius.radcheck (username, attribute, op, value)"
    echo "      VALUES ('$TEST_USER', 'Cleartext-Password', ':=', '$TEST_PASS');\""
    exit 1
else
    echo "FAIL: Baseline auth failed — no Access-Accept or Access-Reject received."
    echo "  Is FreeRADIUS running and reachable at $HOST?"
    exit 1
fi
echo ""

# --- Step 2: Stop MySQL ---
echo "[Step 2] Stopping MySQL ($DB_SERVICE)..."
sudo systemctl stop "$DB_SERVICE"
# Give MySQL a moment to fully stop
sleep 2

DB_STATUS=$(systemctl is-active "$DB_SERVICE" 2>/dev/null || echo "unknown")
if [ "$DB_STATUS" != "inactive" ] && [ "$DB_STATUS" != "failed" ]; then
    echo "FAIL: Could not stop MySQL — service is still '$DB_STATUS'."
    exit 1
fi
echo "  OK: MySQL is now $DB_STATUS."
echo ""

# --- Step 3: Auth without MySQL (hash fallback path) ---
echo "[Step 3] Testing authentication with MySQL stopped (HOOK-05 hash fallback)..."
FALLBACK_OUTPUT=$(radtest "$TEST_USER" "$TEST_PASS" "$HOST" 0 "$SECRET" 2>&1 || true)
echo "  radtest output:"
echo "$FALLBACK_OUTPUT" | sed 's/^/    /'
echo ""

if echo "$FALLBACK_OUTPUT" | grep -q "Access-Accept"; then
    echo "PASS: Hash fallback returned Access-Accept with MySQL stopped (HOOK-05 verified)."
    echo "  The hook correctly fell back to the pre-computed hash for authentication."
    STEP3_PASS=1
else
    echo "FAIL: Auth failed with MySQL stopped — hash fallback not working."
    echo "  Expected: Access-Accept"
    echo "  Got: $(echo "$FALLBACK_OUTPUT" | grep -E 'Access-(Accept|Reject|Challenge)|timed out' || echo 'no response')"
    echo ""
    echo "  Troubleshooting:"
    echo "    1. Check FreeRADIUS logs: journalctl -u freeradius --since '2 minutes ago'"
    echo "    2. Verify the hook's hash fallback is configured in the post-auth module"
    echo "    3. Ensure the hash was pre-computed for '$TEST_USER' at hook load time"
    STEP3_PASS=0
fi
echo ""

# --- Step 4: Restart MySQL ---
echo "[Step 4] Restarting MySQL ($DB_SERVICE)..."
sudo systemctl start "$DB_SERVICE"

# Wait up to 10 seconds for MySQL to become active
WAIT=0
while [ "$WAIT" -lt 10 ]; do
    DB_STATUS=$(systemctl is-active "$DB_SERVICE" 2>/dev/null || echo "unknown")
    if [ "$DB_STATUS" = "active" ]; then
        break
    fi
    sleep 1
    WAIT=$(( WAIT + 1 ))
done

DB_STATUS=$(systemctl is-active "$DB_SERVICE" 2>/dev/null || echo "unknown")
if [ "$DB_STATUS" = "active" ]; then
    echo "  OK: MySQL restarted successfully (status: $DB_STATUS)."
else
    echo "  WARNING: MySQL may not have started cleanly (status: $DB_STATUS)."
    echo "  Manual check: systemctl status $DB_SERVICE"
fi
echo ""

# --- Step 5: Post-restart verification ---
echo "[Step 5] Post-restart verification (MySQL running again)..."
# Give MySQL a brief moment to accept connections
sleep 2
RECOVERY_OUTPUT=$(radtest "$TEST_USER" "$TEST_PASS" "$HOST" 0 "$SECRET" 2>&1 || true)
echo "  radtest output:"
echo "$RECOVERY_OUTPUT" | sed 's/^/    /'
echo ""

if echo "$RECOVERY_OUTPUT" | grep -q "Access-Accept"; then
    echo "  OK: Post-restart auth returned Access-Accept — system recovered normally."
    STEP5_PASS=1
else
    echo "  WARNING: Post-restart auth did not return Access-Accept."
    echo "  MySQL may need more time to start accepting connections."
    echo "  Re-run: radtest $TEST_USER $TEST_PASS $HOST 0 $SECRET"
    STEP5_PASS=0
fi
echo ""

# --- Final result ---
echo "================================================================"
if [ "$STEP3_PASS" -eq 1 ] && [ "$STEP5_PASS" -eq 1 ]; then
    echo "PASS: HOOK-05 hash fallback verified."
    echo "  - Access-Accept returned with MySQL stopped (Step 3)"
    echo "  - Access-Accept returned after MySQL restart (Step 5)"
    OVERALL_PASS=0
elif [ "$STEP3_PASS" -eq 1 ]; then
    echo "PARTIAL PASS: Hash fallback worked (Step 3), but post-restart auth failed (Step 5)."
    echo "  MySQL may need more startup time. Re-run Step 5 manually."
    OVERALL_PASS=1
else
    echo "FAIL: Hash fallback did not return Access-Accept when MySQL was stopped."
    echo "  HOOK-05 is NOT verified. Check FreeRADIUS hook configuration."
    OVERALL_PASS=1
fi
echo "================================================================"

exit "$OVERALL_PASS"
