# Requirements: RADIUS VLAN Rebalancer

**Defined:** 2026-02-24
**Core Value:** Distribuicao automatica e inteligente de usuarios entre VLANs para que nenhuma sature, mantendo conexao estavel para 10.000+ usuarios simultaneos

## v1 Requirements

Requirements for initial release. Each maps to roadmap phases.

### Foundation

- [x] **FOUN-01**: System connects to FreeRADIUS MySQL with connection pooling (handles pool exhaustion gracefully)
- [x] **FOUN-02**: System loads VLAN definitions from JSON/YAML config file (vlan_id, max_sessions, max_bandwidth_mbps, warning_threshold_pct per VLAN)
- [x] **FOUN-03**: Every assignment decision is logged as structured JSON (timestamp, username, vlan_id, session_count, bandwidth_pct, reason)
- [x] **FOUN-04**: Custom vlan_state table created in MySQL (InnoDB) for pre-computed VLAN load data with proper indexes

### Auth Hook

- [ ] **HOOK-01**: FreeRADIUS post-auth hook assigns user to least-loaded VLAN (responds in <100ms under load)
- [ ] **HOOK-02**: Hook writes Tunnel-Type, Tunnel-Medium-Type, Tunnel-Private-Group-ID to radreply for VLAN assignment
- [ ] **HOOK-03**: VLAN selection algorithm considers both active session count and bandwidth usage per VLAN
- [ ] **HOOK-04**: Health snapshot cache provides sub-millisecond reads for auth hook decisions
- [ ] **HOOK-05**: Hash-based deterministic fallback when cache is stale or MySQL is unavailable (never blocks authentication)
- [ ] **HOOK-06**: Atomic MySQL updates on vlan_state prevent race conditions (UPDATE WHERE current_users < max_users)

Note: HOOK-03, HOOK-04, HOOK-05, HOOK-06 implemented in vlan_balancer.py (03-01). Verification against live FreeRADIUS pending (03-02).

### Rate Limiting

- [ ] **RATE-01**: Per-user download/upload rate limits returned in RADIUS auth reply (vendor-specific attributes: Mikrotik-Rate-Limit, WISPr-Bandwidth, or Cisco-AVPair)
- [ ] **RATE-02**: Rate limit profiles configurable per-VLAN or per-user-group in config file

Note: RATE-01, RATE-02 implemented in vlan_balancer.py and VLANConfig (03-01). Verification against live FreeRADIUS pending (03-02).
- [x] **RATE-03**: Per-VLAN aggregate bandwidth tracked in monitoring service as input for selection algorithm

### Monitoring Service

- [x] **MON-01**: Background daemon polls radacct for active sessions per VLAN at configurable interval (default 30s)
- [x] **MON-02**: Daemon tracks bandwidth usage per VLAN from radacct interim-update octets
- [x] **MON-03**: Stale session detection and cleanup (sessions without AcctUpdateTime beyond configurable threshold)
- [x] **MON-04**: Threshold alerting via structured logs when VLAN exceeds configurable capacity percentage
- [x] **MON-05**: VLAN exclusion mode — mark VLAN as out-of-rotation without service restart (config reload)
- [x] **MON-06**: Daemon runs as systemd service with auto-restart and journal logging

## v2 Requirements

Deferred to future release. Tracked but not in current roadmap.

### Enhanced Assignment

- **EASN-01**: Sticky assignment for reconnecting clients (hash-based tiebreaker when VLANs are within threshold)
- **EASN-02**: Dry-run/simulation mode for testing assignment logic against live data without affecting sessions

### Emergency Rebalancing

- **EREB-01**: Emergency CoA rebalancing via RADIUS Disconnect-Request (RFC 5176) for saturated VLANs
- **EREB-02**: Rate-limited CoA dispatch (max 5-10/second per VLAN) with jitter to prevent auth storms
- **EREB-03**: Gradual rebalancing (move 5-10% of users at a time, not mass reassignment)

## Out of Scope

| Feature | Reason |
|---------|--------|
| Web dashboard / UI | Backend reliability tool; daloRADIUS already provides management UI; adds unnecessary complexity |
| Real-time mass reassignment of all users | Causes authentication storms and breaks active TCP sessions; Cisco recommends against |
| Per-user session time limits / quota | Creates massive radacct table growth at 10K+ users; rate limiting achieves fairness |
| SNMP polling of AP/switch | Requires AP credentials, varies by vendor; radacct interim-updates provide bandwidth signal |
| Direct FreeRADIUS config modification | Risk of breaking RADIUS server; daloRADIUS manages configs; use MySQL tables only |
| Captive portal / login page | daloRADIUS/existing infrastructure handles this |
| Per-VLAN aggregate bandwidth enforcement | Requires network layer traffic shaping (tc/iptables/AP firmware), not RADIUS-level control |

## Traceability

Which phases cover which requirements. Updated during roadmap creation.

| Requirement | Phase | Status |
|-------------|-------|--------|
| FOUN-01 | Phase 1 | Complete (01-02) |
| FOUN-02 | Phase 1 | Complete (01-01) |
| FOUN-03 | Phase 1 | Complete (01-02) |
| FOUN-04 | Phase 1 | Complete (01-02) |
| HOOK-01 | Phase 3 | Pending |
| HOOK-02 | Phase 3 | Pending |
| HOOK-03 | Phase 3 | Implemented (03-01) — verification pending (03-02) |
| HOOK-04 | Phase 3 | Implemented (03-01) — verification pending (03-02) |
| HOOK-05 | Phase 3 | Implemented (03-01) — verification pending (03-02) |
| HOOK-06 | Phase 3 | Implemented (03-01) — verification pending (03-02) |
| RATE-01 | Phase 3 | Implemented (03-01) — verification pending (03-02) |
| RATE-02 | Phase 3 | Implemented (03-01) — verification pending (03-02) |
| RATE-03 | Phase 2 | Complete (02-01) |
| MON-01 | Phase 2 | Complete (02-01) |
| MON-02 | Phase 2 | Complete (02-01) |
| MON-03 | Phase 2 | Complete (02-01) |
| MON-04 | Phase 2 | Complete |
| MON-05 | Phase 2 | Complete |
| MON-06 | Phase 2 | Complete |

**Coverage:**
- v1 requirements: 19 total
- Mapped to phases: 19
- Unmapped: 0

---
*Requirements defined: 2026-02-24*
*Last updated: 2026-02-25 after 03-01 — HOOK-03, HOOK-04, HOOK-05, HOOK-06, RATE-01, RATE-02 implemented in vlan_balancer.py; verification against live FreeRADIUS pending in 03-02*
