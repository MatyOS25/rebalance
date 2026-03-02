#!/usr/bin/env bash
# prometheus_check.sh — Verify the Prometheus /metrics endpoint is serving
# VLAN utilization data from the monitoring daemon.
#
# Purpose: Verify Success Criterion 4 (MON-02) — the daemon exposes per-VLAN
# utilization metrics that Prometheus can scrape.
#
# Usage:
#   bash tests/load/prometheus_check.sh
#   METRICS_HOST=192.168.1.10 METRICS_PORT=9101 bash tests/load/prometheus_check.sh
#
# Required tool: curl

set -euo pipefail

# --- Configurable parameters ---
METRICS_HOST="${METRICS_HOST:-localhost}"
METRICS_PORT="${METRICS_PORT:-9101}"

URL="http://${METRICS_HOST}:${METRICS_PORT}/metrics"

echo "================================================================"
echo "Prometheus Metrics Check — MON-02 verification"
echo "================================================================"
echo "Endpoint: $URL"
echo "================================================================"
echo ""

# --- Step 1: Check connectivity ---
echo "[Step 1] Checking connectivity to metrics endpoint..."
if ! curl -sf "$URL" > /dev/null 2>&1; then
    echo "FAIL: Prometheus endpoint not reachable at $URL"
    echo "  Ensure the daemon is running and listening on port $METRICS_PORT."
    echo "  Check: systemctl status radius-rebalancer"
    exit 1
fi
echo "  OK: Endpoint is reachable."
echo ""

# --- Step 2: Fetch full metrics output ---
echo "[Step 2] Fetching metrics from $URL..."
METRICS_OUTPUT=$(curl -s "$URL")
echo "  Fetched $(echo "$METRICS_OUTPUT" | wc -l) lines of metrics output."
echo ""

# --- Step 3: Check for vlan_utilization metric ---
echo "[Step 3] Checking for vlan_utilization metric..."
VLAN_LINE_COUNT=$(echo "$METRICS_OUTPUT" | grep -c 'vlan_utilization' || true)
if [ "$VLAN_LINE_COUNT" -eq 0 ]; then
    echo "FAIL: vlan_utilization metric not found in metrics output."
    echo "  Ensure the daemon has completed at least one poll cycle."
    exit 1
fi
echo "  OK: Found ${VLAN_LINE_COUNT} line(s) containing 'vlan_utilization'."
echo ""

# --- Step 4: Display all vlan_utilization lines ---
echo "[Step 4] All vlan_utilization lines:"
echo "$METRICS_OUTPUT" | grep 'vlan_utilization' | sed 's/^/  /'
echo ""

# --- Step 5: Check for labeled data (not just HELP/TYPE lines) ---
echo "[Step 5] Checking for labeled vlan_utilization data..."
LABELED_COUNT=$(echo "$METRICS_OUTPUT" | grep -cE '^vlan_utilization\{' || true)
if [ "$LABELED_COUNT" -eq 0 ]; then
    echo "WARNING: vlan_utilization metric exists but has no labeled data."
    echo "  The daemon may not have completed a poll cycle yet."
    echo "  Wait for one poll interval (default 30s) and re-run this check."
    LABELED_OK=0
else
    echo "  OK: Found ${LABELED_COUNT} labeled vlan_utilization gauge(s)."
    LABELED_OK=1
fi
echo ""

# --- Step 6: Check for standard Prometheus process metrics ---
echo "[Step 6] Checking for standard Prometheus process metrics (sanity check)..."
PYTHON_INFO=$(echo "$METRICS_OUTPUT" | grep -c 'python_info' || true)
PROCESS_METRICS=$(echo "$METRICS_OUTPUT" | grep -c 'process_' || true)
if [ "$PYTHON_INFO" -gt 0 ] || [ "$PROCESS_METRICS" -gt 0 ]; then
    echo "  OK: Standard process metrics present (python_info=${PYTHON_INFO}, process_*=${PROCESS_METRICS})."
else
    echo "  WARNING: Standard process metrics not found — unexpected for prometheus_client."
fi
echo ""

# --- Final result ---
echo "================================================================"
if [ "$LABELED_OK" -eq 1 ]; then
    echo "PASS: Prometheus endpoint is serving vlan_utilization metrics."
    echo "  MON-02 verified: VLAN utilization gauges are available for scraping."
    echo ""
    echo "  Sample Prometheus queries:"
    echo "    vlan_utilization{vlan_id=\"10\"}"
    echo "    rate(vlan_utilization[5m])   # derived auth rate (per RESEARCH.md OQ4)"
else
    echo "PARTIAL PASS: Endpoint reachable, vlan_utilization registered,"
    echo "  but no labeled data yet. Wait for a poll cycle and re-run."
fi
echo "================================================================"
