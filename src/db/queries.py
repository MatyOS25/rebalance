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

# ---------------------------------------------------------------------------
# vlan_state SELECT — authentication hook cache
# ---------------------------------------------------------------------------

# Read all active VLAN rows for the hook's in-memory cache.
# No ORDER BY — the Python selection algorithm sorts by composite score.
# Columns match vlan_state schema exactly; no SELECT * to avoid surprises
# when the table schema changes.
SELECT_VLAN_STATE_ALL = text(
    """
    SELECT vlan_id, vlan_name, current_users, max_users,
           bandwidth_pct, priority, is_active
    FROM rebalancer.vlan_state
    WHERE is_active = 1
    """
)

# Atomic conditional increment — race prevention (HOOK-06).
# Returns rowcount 1 on success; rowcount 0 if the VLAN is full or inactive.
# This is an InnoDB row-level lock operation; safe under concurrent auth load.
# The hook retries with the next best candidate if rowcount == 0.
CLAIM_VLAN_SLOT = text(
    """
    UPDATE rebalancer.vlan_state
    SET current_users = current_users + 1
    WHERE vlan_id = :vlan_id
      AND is_active = 1
      AND current_users < max_users
    """
)

# ---------------------------------------------------------------------------
# radacct aggregation — monitoring daemon
# ---------------------------------------------------------------------------

# Aggregate active non-stale radacct sessions per VLAN.
#
# Joins radacct -> radusergroup -> radgroupreply to resolve VLAN ID from the
# Tunnel-Private-Group-Id attribute. Only sessions with no stop time and a
# recent AcctUpdateTime (within :stale_threshold seconds) are counted.
#
# total_session_time is summed so the poller can compute average bandwidth as
# bytes/session_time (average rate per session, not cumulative). This avoids
# cumulative byte counters from long-lived sessions distorting bandwidth_pct.
AGGREGATE_SESSIONS_BY_VLAN = text(
    """
    SELECT
        CAST(rgr.value AS UNSIGNED) AS vlan_id,
        COUNT(ra.radacctid) AS session_count,
        COALESCE(SUM(ra.acctinputoctets), 0) AS total_input_bytes,
        COALESCE(SUM(ra.acctoutputoctets), 0) AS total_output_bytes,
        COALESCE(SUM(ra.acctsessiontime), 0) AS total_session_time
    FROM radius.radacct ra
    JOIN radius.radusergroup rug ON ra.username = rug.username
    JOIN radius.radgroupreply rgr ON rug.groupname = rgr.groupname
        AND rgr.attribute = 'Tunnel-Private-Group-Id'
    WHERE
        ra.acctstoptime IS NULL
        AND ra.acctupdatetime > NOW() - INTERVAL :stale_threshold SECOND
    GROUP BY CAST(rgr.value AS UNSIGNED)
    """
)

# ---------------------------------------------------------------------------
# vlan_state runtime counters UPDATE — monitoring daemon
# ---------------------------------------------------------------------------

# Upsert vlan_state with live session counts and bandwidth metrics.
# ON DUPLICATE KEY UPDATE only touches runtime counter fields. Static config
# fields (max_users, max_bandwidth_mbps, warning_threshold_pct, priority) are
# managed by sync_vlans_from_config at startup via UPSERT_VLAN_STATE — not here.
UPDATE_VLAN_STATE_COUNTERS = text(
    """
    INSERT INTO rebalancer.vlan_state (
        vlan_id, vlan_name, current_users, max_users,
        bandwidth_in_mbps, bandwidth_out_mbps, bandwidth_pct,
        max_bandwidth_mbps, warning_threshold_pct, priority, is_active
    ) VALUES (
        :vlan_id, :vlan_name, :current_users, :max_users,
        :bandwidth_in_mbps, :bandwidth_out_mbps, :bandwidth_pct,
        :max_bandwidth_mbps, :warning_threshold_pct, :priority, :is_active
    )
    ON DUPLICATE KEY UPDATE
        current_users      = VALUES(current_users),
        bandwidth_in_mbps  = VALUES(bandwidth_in_mbps),
        bandwidth_out_mbps = VALUES(bandwidth_out_mbps),
        bandwidth_pct      = VALUES(bandwidth_pct),
        is_active          = VALUES(is_active)
    """
)
