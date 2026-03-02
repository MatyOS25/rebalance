"""Prometheus metrics exporter for the monitoring daemon.

Exposes VLAN utilization metrics via an HTTP endpoint that Prometheus can scrape.
The HTTP server runs in a daemon thread started by start_metrics_server() —
it does not block the main thread and terminates automatically when the process exits.

Architecture decision: The Prometheus endpoint belongs in the monitoring daemon
(not the FreeRADIUS hook) because the daemon is a long-running process with
periodic DB access. Starting an HTTP server inside FreeRADIUS's process space
would interfere with its own listeners.
"""
from prometheus_client import Gauge, start_http_server

VLAN_UTILIZATION = Gauge(
    'vlan_utilization',
    'Session utilization ratio per VLAN (current_users / max_users)',
    ['vlan_id', 'vlan_name'],
)


def update_vlan_metrics(vlan_rows: list[dict]) -> None:
    """Update VLAN_UTILIZATION gauge from poll_and_update results.

    Called from poll_and_update() after each successful vlan_state UPSERT cycle.
    Each row must have: vlan_id, vlan_name (or fallback to vlan_id), current_users, max_users.
    """
    for row in vlan_rows:
        vid = str(row['vlan_id'])
        vname = row.get('vlan_name', vid)
        max_u = row.get('max_users', 1) or 1  # guard against zero
        utilization = row['current_users'] / max_u
        VLAN_UTILIZATION.labels(vlan_id=vid, vlan_name=vname).set(utilization)


def start_metrics_server(port: int = 9101) -> None:
    """Start Prometheus scrape endpoint in a daemon thread.

    Call once from daemon.main() before scheduler.start().
    Metrics available at http://host:{port}/metrics

    Default port 9101 chosen to avoid conflict with node_exporter (9100).
    """
    start_http_server(port)
