"""Centralized SQL queries module.

All SQL statements are defined here as sqlalchemy.text() objects using
fully-qualified table names (rebalancer.vlan_state) so they work from
any connection database without USE statements.

No raw string formatting of user input — all dynamic values use named
bind parameters (:param_name) for safe parameterized execution.
"""

from sqlalchemy import text

# ---------------------------------------------------------------------------
# vlan_state INSERT / UPDATE
# ---------------------------------------------------------------------------

# Upsert a VLAN row from config. On duplicate (vlan_id already exists), update
# the static config fields while preserving runtime counters (current_users,
# bandwidth_in_mbps, bandwidth_out_mbps, bandwidth_pct, last_updated).
UPSERT_VLAN_STATE = text(
    """
    INSERT INTO rebalancer.vlan_state (
        vlan_id,
        vlan_name,
        current_users,
        max_users,
        bandwidth_in_mbps,
        bandwidth_out_mbps,
        bandwidth_pct,
        max_bandwidth_mbps,
        warning_threshold_pct,
        priority,
        is_active
    ) VALUES (
        :vlan_id,
        :vlan_name,
        0,
        :max_users,
        0.00,
        0.00,
        0.00,
        :max_bandwidth_mbps,
        :warning_threshold_pct,
        :priority,
        1
    )
    ON DUPLICATE KEY UPDATE
        vlan_name             = VALUES(vlan_name),
        max_users             = VALUES(max_users),
        max_bandwidth_mbps    = VALUES(max_bandwidth_mbps),
        warning_threshold_pct = VALUES(warning_threshold_pct),
        priority              = VALUES(priority)
    """
)

# ---------------------------------------------------------------------------
# vlan_state SELECT
# ---------------------------------------------------------------------------

# All active VLANs ordered by load: lowest bandwidth_pct first, then fewest
# current_users as tiebreaker. The hook picks the first row that passes
# threshold validation.
SELECT_ACTIVE_VLANS = text(
    """
    SELECT *
    FROM rebalancer.vlan_state
    WHERE is_active = 1
    ORDER BY bandwidth_pct ASC, current_users ASC
    """
)

# Look up a single VLAN by its numeric ID.
SELECT_VLAN_BY_ID = text(
    """
    SELECT *
    FROM rebalancer.vlan_state
    WHERE vlan_id = :vlan_id
    """
)
