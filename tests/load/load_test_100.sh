#!/usr/bin/env bash
# load_test_100.sh — 100 parallel RADIUS authentication load test
#
# Usage:
#   bash tests/load/load_test_100.sh [HOST] [SECRET] [PARALLEL_COUNT]
#
# Arguments (all optional, positional):
#   HOST            FreeRADIUS host/IP (default: 127.0.0.1)
#   SECRET          RADIUS shared secret (default: testing123)
#   PARALLEL_COUNT  Number of parallel radtest processes (default: 100)
#
# Flags:
#   --dry-run       Print first 3 radtest commands without executing them
#
# Exit codes:
#   0  All requests returned Access-Accept (zero rejects)
#   1  One or more Access-Reject responses detected
#
# Prerequisites:
#   - radtest must be installed (apt install freeradius-utils)
#   - Test users must exist in radius.radcheck (run gen_load_users.sql first)
#
# WARNING: Ensure gen_load_users.sql has been run first.
#          All 100 loadtest001-loadtest100 users must exist in radcheck
#          with Cleartext-Password := testpass or every request will
#          return Access-Reject, making the test useless.

set -euo pipefail

# ---------------------------------------------------------------------------
# Parse arguments
# ---------------------------------------------------------------------------

DRY_RUN=false
POSITIONAL=()

for arg in "$@"; do
    case "$arg" in
        --dry-run)
            DRY_RUN=true
            ;;
        *)
            POSITIONAL+=("$arg")
            ;;
    esac
done

HOST="${POSITIONAL[0]:-127.0.0.1}"
SECRET="${POSITIONAL[1]:-testing123}"
PARALLEL_COUNT="${POSITIONAL[2]:-100}"

# ---------------------------------------------------------------------------
# Dry-run mode: print first 3 commands and exit
# ---------------------------------------------------------------------------

if [[ "$DRY_RUN" == "true" ]]; then
    echo "=== DRY RUN: first 3 radtest commands ==="
    for i in 1 2 3; do
        echo "  radtest \"loadtest$(printf '%03d' "$i")\" testpass $HOST 0 $SECRET"
    done
    echo "=== (would run $PARALLEL_COUNT parallel invocations in live mode) ==="
    exit 0
fi

# ---------------------------------------------------------------------------
# Live execution
# ---------------------------------------------------------------------------

echo "================================================================"
echo "Phase 4 Hardening — Parallel RADIUS Load Test"
echo "================================================================"
echo "Host:            $HOST"
echo "Secret:          $SECRET"
echo "Parallel count:  $PARALLEL_COUNT"
echo "WARNING: Ensure gen_load_users.sql has been run first."
echo "----------------------------------------------------------------"

RESULTS_FILE="/tmp/load_results_$(date +%s).txt"
START_NS=$(date +%s%N)

# Use xargs -P for true OS-level parallelism. Each iteration spawns a
# separate radtest process. bash -c receives the index as $1 (via $0 trick
# does not work reliably in all shells; use -c 'cmd' _ {} instead).
#
# Pitfall 5 note: radtest (not radclient) is used here so each invocation
# carries a distinct username. xargs -P provides the parallel dispatch.
seq 1 "$PARALLEL_COUNT" | xargs -P "$PARALLEL_COUNT" -I{} \
    bash -c 'radtest "loadtest$(printf "%03d" "{}")" testpass '"$HOST"' 0 '"$SECRET" \
    2>&1 | tee "$RESULTS_FILE"

END_NS=$(date +%s%N)

# ---------------------------------------------------------------------------
# Results summary
# ---------------------------------------------------------------------------

ELAPSED_MS=$(( (END_NS - START_NS) / 1000000 ))
ELAPSED_S=$(( ELAPSED_MS / 1000 ))
ELAPSED_MS_FRAC=$(( ELAPSED_MS % 1000 ))

# grep -c returns exit code 1 when count is 0; use || true to avoid set -e
# triggering a script abort on zero matches.
ACCEPT_COUNT=$(grep -c "Access-Accept" "$RESULTS_FILE" || true)
REJECT_COUNT=$(grep -c "Access-Reject" "$RESULTS_FILE" || true)

echo ""
echo "================================================================"
echo "RESULTS"
echo "================================================================"
echo "Total requests:  $PARALLEL_COUNT"
echo "Access-Accept:   $ACCEPT_COUNT"
echo "Access-Reject:   $REJECT_COUNT"
printf "Elapsed time:    %d.%03ds\n" "$ELAPSED_S" "$ELAPSED_MS_FRAC"
echo "Results file:    $RESULTS_FILE"
echo "----------------------------------------------------------------"

if [[ "$REJECT_COUNT" -gt 0 ]]; then
    echo "FAIL: $REJECT_COUNT Access-Reject response(s) detected."
    echo "      Check $RESULTS_FILE for details."
    echo "      Common causes:"
    echo "        - Test users not in radcheck (run gen_load_users.sql)"
    echo "        - Wrong shared secret ($SECRET)"
    echo "        - FreeRADIUS not running on $HOST"
    exit 1
fi

if [[ "$ACCEPT_COUNT" -ne "$PARALLEL_COUNT" ]]; then
    echo "WARN: Accept count ($ACCEPT_COUNT) != expected ($PARALLEL_COUNT)."
    echo "      Some requests may have timed out or not completed."
    echo "      Check $RESULTS_FILE for details."
    exit 1
fi

echo "PASS: All $ACCEPT_COUNT requests returned Access-Accept. Zero rejects."
echo "      Run tests/load/check_pool_status.sh to verify pool health."
exit 0
