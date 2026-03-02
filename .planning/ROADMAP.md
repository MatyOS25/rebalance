# Roadmap: RADIUS VLAN Rebalancer

## Overview

A backend service that automates VLAN assignment for 10,000+ concurrent users at events, replacing manual distribution. The build order is mandated by data dependencies: the database schema must exist before the monitoring daemon, the monitoring daemon must produce vlan_state data before the auth hook can be tested with realistic data, and load testing requires all components to be in place. Four phases deliver a production-ready system that prevents VLAN saturation at the point of authentication.

## Phases

**Phase Numbering:**
- Integer phases (1, 2, 3): Planned milestone work
- Decimal phases (2.1, 2.2): Urgent insertions (marked with INSERTED)

Decimal phases appear between their surrounding integers in numeric order.

- [x] **Phase 1: Foundation** - MySQL schema, TOML config loading, structured logging, and connection pool
- [x] **Phase 2: Monitoring Daemon** - Background service that polls radacct and maintains the vlan_state health snapshot (completed 2026-02-24)
- [x] **Phase 3: Auth Hook** - FreeRADIUS rlm_python hook that assigns users to VLANs and applies rate limits at authentication
- [x] **Phase 4: Hardening** - Concurrent load validation to confirm the system survives event-scale authentication rates (completed 2026-03-02 — 3/3 plans done)

## Phase Details

### Phase 1: Foundation
**Goal**: The database layer and configuration system are correct, tested, and production-safe before any application code is written
**Depends on**: Nothing (first phase)
**Requirements**: FOUN-01, FOUN-02, FOUN-03, FOUN-04
**Success Criteria** (what must be TRUE):
  1. System connects to FreeRADIUS MySQL with a connection pool sized for event load, and pool exhaustion is handled gracefully (no crash, returns error)
  2. vlan_state table exists in MySQL with InnoDB storage engine, proper indexes, and can be confirmed with SHOW CREATE TABLE
  3. System loads VLAN definitions from a TOML config file and rejects startup if required fields (vlan_id, max_sessions) are missing
  4. Every decision the system makes writes a structured JSON log line with timestamp, username, vlan_id, session_count, bandwidth_pct, and reason
**Plans:** 2 plans

Plans:
- [x] 01-01-PLAN.md — Project scaffolding, pydantic config models, TOML config loader with validation
- [x] 01-02-PLAN.md — SQLAlchemy connection pool, vlan_state DDL (InnoDB), centralized queries, structlog dual-output logging

### Phase 2: Monitoring Daemon
**Goal**: A running systemd service keeps vlan_state current with real radacct data, detects stale sessions, and alerts on threshold breaches
**Depends on**: Phase 1
**Requirements**: MON-01, MON-02, MON-03, MON-04, MON-05, MON-06, RATE-03
**Success Criteria** (what must be TRUE):
  1. Daemon polls radacct at the configured interval (default 30s) and UPSERTs vlan_state with current session counts and bandwidth usage
  2. Sessions with no AcctUpdateTime update beyond the configured threshold are excluded from active session counts (stale session protection)
  3. Structured log alert fires when a VLAN exceeds its configured capacity percentage threshold
  4. A VLAN can be marked out-of-rotation by editing the config file and sending SIGHUP, without restarting the daemon
  5. Daemon runs as a systemd service with auto-restart and appears in journalctl output
**Plans:** 2/2 plans complete

Plans:
- [x] 02-01-PLAN.md — Config model extensions (MonitoringConfig, VLANConfig.active), radacct aggregation query, poll_and_update function with bandwidth calculation
- [x] 02-02-PLAN.md — Daemon entry point (BlockingScheduler, signal handlers), threshold alerting, SIGHUP config reload, systemd unit file

### Phase 3: Auth Hook
**Goal**: Every FreeRADIUS authentication assigns the user to the least-loaded VLAN in under 100ms, returns rate limit attributes, and never blocks authentication even when MySQL is unavailable
**Depends on**: Phase 2
**Requirements**: HOOK-01, HOOK-02, HOOK-03, HOOK-04, HOOK-05, HOOK-06, RATE-01, RATE-02
**Success Criteria** (what must be TRUE):
  1. Running radtest against FreeRADIUS returns an Access-Accept that includes Tunnel-Type, Tunnel-Medium-Type, and Tunnel-Private-Group-ID attributes with a valid VLAN assignment
  2. Running radtest returns per-user download/upload rate limit attributes (Mikrotik-Rate-Limit, WISPr-Bandwidth, or Cisco-AVPair) matching the VLAN's configured profile
  3. VLAN selection accounts for both active session count and bandwidth usage per VLAN (not session count alone)
  4. When MySQL is shut down during a radtest run, authentication still succeeds with a hash-based deterministic VLAN fallback (no authentication failure)
  5. Concurrent radtest invocations do not assign more users to a VLAN than its configured max_sessions (atomic UPDATE prevents race)
**Plans:** 2 plans

Plans:
- [x] 03-01-PLAN.md — VLANConfig rate limit extension, hook SQL queries, vlan_balancer.py (selection algorithm, cache, hash fallback, atomic claim, Tunnel/rate-limit reply attrs)
- [x] 03-02-PLAN.md — FreeRADIUS mods-available config, site config snippet, install.sh symlink script, radtest integration test

### Phase 4: Hardening
**Goal**: The full system survives event-scale concurrent authentication without connection pool exhaustion, VLAN over-assignment, or authentication failures
**Depends on**: Phase 3
**Requirements**: (All 19 v1 requirements validated under load — no new requirements; this phase verifies correctness under concurrency)
**Success Criteria** (what must be TRUE):
  1. 100+ parallel radtest invocations complete without any authentication failure, and SHOW STATUS confirms no connection pool exhaustion
  2. No VLAN receives more concurrent sessions than its configured max_sessions across a 100-concurrent-auth load test run
  3. Simulating an AP reboot (stopping accounting updates for sessions) causes the daemon to correctly expire stale sessions within the configured threshold window
  4. Prometheus metrics endpoint serves vlan_utilization and auth_rate counters that reflect the load test results
**Plans:** 2/3 plans complete

Plans:
- [x] 04-01-PLAN.md — Test user SQL script, parallel radtest load test (100 concurrent), MySQL connection pool status verification (SHOW STATUS)
- [x] 04-02-PLAN.md — VLAN capacity enforcement test (80%-capacity concurrent auths), SQL over-assignment assertion, log analysis
- [ ] 04-03-PLAN.md — Prometheus metrics exporter module + daemon integration, stale session simulation (AP reboot), /metrics scrape verification

## Progress

**Execution Order:**
Phases execute in numeric order: 1 -> 2 -> 3 -> 4

| Phase | Plans Complete | Status | Completed |
|-------|----------------|--------|-----------|
| 1. Foundation | 2/2 | Complete | 2026-02-24 |
| 2. Monitoring Daemon | 2/2 | Complete    | 2026-02-24 |
| 3. Auth Hook | 2/2 | Complete    | 2026-02-25 |
| 4. Hardening | 2/3 | In Progress | 2026-03-02 |
