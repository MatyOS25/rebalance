# Phase 1: Foundation - Context

**Gathered:** 2026-02-24
**Status:** Ready for planning

<domain>
## Phase Boundary

Database layer (vlan_state schema, connection pool) and configuration system (VLAN definitions from TOML, structured JSON logging). This is the base that all application code depends on. No application logic — schema, config loading, logging, and connection management only.

</domain>

<decisions>
## Implementation Decisions

### Config format & structure
- TOML format (confirmed — overrides earlier JSON/YAML mention in requirements)
- Split config files (e.g., database.toml, vlans.toml, logging.toml) rather than a single monolithic file
- Split files enable Phase 2's SIGHUP reload of VLAN definitions without touching other config

### VLAN definition fields
- Required per VLAN: vlan_id, name, max_sessions, max_bandwidth_mbps, warning_threshold_pct
- Add priority/weight field so selection algorithm can prefer certain VLANs when load is equal
- Startup rejects config if required fields are missing

### Logging destination & behavior
- Dual output: stdout (for systemd journal capture) + log file (for direct access)
- Built-in log rotation (Python RotatingFileHandler), no external logrotate dependency
- Default log level: DEBUG in development, INFO in production (environment-aware)
- Every VLAN assignment logs full decision context: all candidate VLANs with their current load + reason for selection — not just the result

### Database placement
- vlan_state table lives in a separate MySQL database (not in the FreeRADIUS radius database)
- Uses the default FreeRADIUS database user (radius) — no separate MySQL user created
- The same user accesses both databases: radius (for radacct reads) and the rebalancer database (for vlan_state writes)

### Claude's Discretion
- Config file path on disk (e.g., /etc/radius-rebalancer/ vs relative to install dir)
- Connection pool strategy: single pool with cross-database queries vs two separate pools
- DDL approach: plain SQL script vs Alembic migrations
- Exact log file location and rotation size/count

</decisions>

<specifics>
## Specific Ideas

No specific requirements — open to standard approaches

</specifics>

<deferred>
## Deferred Ideas

None — discussion stayed within phase scope

</deferred>

---

*Phase: 01-foundation*
*Context gathered: 2026-02-24*
