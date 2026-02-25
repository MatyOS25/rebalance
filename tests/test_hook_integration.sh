#!/bin/bash
# test_hook_integration.sh — End-to-end integration test for the VLAN rebalancer hook.
#
# Verifies that a running FreeRADIUS instance with the hook installed returns
# an Access-Accept with the expected VLAN assignment and rate-limit attributes.
#
# Requires:
#   - freeradius-utils package (provides radtest)
#   - A running FreeRADIUS instance with python-rebalancer module loaded
#   - A valid test user in the RADIUS database
#   - Network access to the RADIUS host
#
# This test is designed for deployment verification, NOT for CI. Run it after
# deploying the hook to confirm end-to-end operation.
#
# Usage:
#   bash tests/test_hook_integration.sh [host] [secret] [user] [password]
#
# Defaults:
#   host     = localhost
#   secret   = testing123
#   user     = testuser
#   password = testpass

set -euo pipefail

RADIUS_HOST=${1:-localhost}
RADIUS_SECRET=${2:-testing123}
TEST_USER=${3:-testuser}
TEST_PASS=${4:-testpass}

PASS=0
FAIL=0

echo "=== VLAN Rebalancer Hook Integration Test ==="
echo "Host   : $RADIUS_HOST"
echo "User   : $TEST_USER"
echo ""

# ---------------------------------------------------------------------------
# Run radtest and capture output
# ---------------------------------------------------------------------------

echo "Running: radtest $TEST_USER <password> $RADIUS_HOST 0 <secret>"
if ! OUTPUT=$(radtest "$TEST_USER" "$TEST_PASS" "$RADIUS_HOST" 0 "$RADIUS_SECRET" 2>&1); then
    echo "FAIL: radtest exited with non-zero status"
    echo "Output:"
    echo "$OUTPUT"
    exit 1
fi

echo "radtest output:"
echo "$OUTPUT"
echo ""

# ---------------------------------------------------------------------------
# Check Access-Accept
# ---------------------------------------------------------------------------

if echo "$OUTPUT" | grep -q "Access-Accept"; then
    echo "PASS: Access-Accept received"
    ((PASS++))
else
    echo "FAIL: Access-Accept not found in response (got Access-Reject or no response)"
    ((FAIL++))
fi

# ---------------------------------------------------------------------------
# Check VLAN assignment attributes (HOOK-02)
# ---------------------------------------------------------------------------

if echo "$OUTPUT" | grep -q "Tunnel-Private-Group-Id"; then
    echo "PASS: Tunnel-Private-Group-Id present (VLAN assigned)"
    ((PASS++))
else
    echo "FAIL: Tunnel-Private-Group-Id missing — VLAN assignment hook not firing"
    echo "      Check that python-rebalancer is in the post-auth section of the default site."
    ((FAIL++))
fi

if echo "$OUTPUT" | grep -q "Tunnel-Type"; then
    echo "PASS: Tunnel-Type present"
    ((PASS++))
else
    echo "FAIL: Tunnel-Type missing — incomplete VLAN reply attributes"
    ((FAIL++))
fi

if echo "$OUTPUT" | grep -q "Tunnel-Medium-Type"; then
    echo "PASS: Tunnel-Medium-Type present"
    ((PASS++))
else
    echo "FAIL: Tunnel-Medium-Type missing — incomplete VLAN reply attributes"
    ((FAIL++))
fi

# ---------------------------------------------------------------------------
# Check Mikrotik rate-limit attribute (optional — depends on vendor dictionary)
# ---------------------------------------------------------------------------

if echo "$OUTPUT" | grep -q "Mikrotik-Rate-Limit"; then
    echo "PASS: Mikrotik-Rate-Limit present"
    ((PASS++))
else
    echo "WARNING: Mikrotik-Rate-Limit absent — vendor dictionary may not be loaded."
    echo "         Add '\$INCLUDE /usr/share/freeradius/dictionary.mikrotik' to"
    echo "         /etc/freeradius/3.0/dictionary if Mikrotik rate limiting is required."
fi

# ---------------------------------------------------------------------------
# Summary
# ---------------------------------------------------------------------------

echo ""
echo "=== Results ==="
echo "Passed : $PASS"
echo "Failed : $FAIL"
echo ""

if [[ "$FAIL" -gt 0 ]]; then
    echo "FAIL: $FAIL check(s) failed — see output above"
    exit 1
fi

echo "PASS: Access-Accept received with VLAN assignment attributes"
echo "      (Tunnel-Type, Tunnel-Medium-Type, Tunnel-Private-Group-Id confirmed)"
exit 0
