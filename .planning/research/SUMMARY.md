# Project Research Summary

**Project:** RADIUS VLAN Rebalancer
**Domain:** FreeRADIUS post-auth hook + Python monitoring daemon for event WiFi (10,000+ concurrent users)
**Researched:** 2026-02-24
**Confidence:** MEDIUM

## Executive Summary

This project is a custom backend service that sits alongside an existing daloRADIUS/FreeRADIUS/MySQL stack and automates VLAN assignment for large-scale event WiFi. There is no existing open-source product that does exactly this — the closest equivalents are commercial controller firmware features (Aruba VLAN Pooling, Cisco WLC round-robin) that use session-count-based distribution. The recommended architecture is a two-process system: a minimal FreeRADIUS hook (rlm_python) that reads a pre-computed VLAN health snapshot from MySQL at authentication time, plus an independent Python monitoring daemon that keeps that snapshot current. The hook assigns each user to the least-loaded VLAN at connect time; the daemon handles ongoing health tracking, alerting, and emergency rebalancing.

The key architectural insight is the decoupling of the expensive work (radacct aggregation) from the hot path (per-authentication VLAN selection). Doing live radacct queries inside the FreeRADIUS authorize hook will cause authentication latency spikes and NAS retransmit storms at event scale. The vlan_state pre-computed cache table eliminates this risk. Similarly, using rlm_exec (fork-per-request) for the hook is documented by FreeRADIUS as making the server unresponsive under load — it must not be used under any circumstances. The hook must use rlm_python with a persistent connection pool.

The primary risks are operational: MySQL misconfiguration (MyISAM storage engine, undersized connection pool), stale sessions inflating VLAN load counts, and the potential for live rebalancing to trigger a re-authentication storm. Each of these has a clear prevention strategy that must be addressed at schema setup time and during monitoring service design, not retrofitted later. The stack is well-understood Python with minimal dependencies; the FreeRADIUS integration patterns are the only genuinely tricky part, and those have been thoroughly documented.

## Key Findings

### Recommended Stack

The core runtime is Python 3.12 on Ubuntu 24.04 LTS, using mysqlclient 2.2.8 (C-extension, 4-5x faster than pure-Python alternatives) with DBUtils PooledDB for thread-safe connection pooling. APScheduler 3.x drives the monitoring daemon's polling loop. structlog provides structured JSON logging; prometheus-client exposes metrics. Configuration is managed via TOML (stdlib tomllib on Python 3.11+). Process management is systemd — no Docker or supervisor layer needed.

The single most important stack decision is the FreeRADIUS integration strategy. rlm_exec (fork per auth) is categorically prohibited. rlm_python is the correct choice for the hook, but must be kept minimal (no MySQL joins, reads only from vlan_state). The preferred variant is MySQL-mediated: FreeRADIUS reads VLAN assignments via a SQL query against a pre-computed table that the Python daemon maintains. If MariaDB is in use (common with daloRADIUS on Debian/Ubuntu), substitute `libmariadb-dev` for `default-libmysqlclient-dev` at install time.

**Core technologies:**
- Python 3.12: Runtime — LTS Ubuntu default, required for tomllib stdlib and latest mysqlclient
- mysqlclient 2.2.8: MySQL driver — C-extension, only viable choice for high-throughput auth path
- DBUtils 3.1.2: Connection pooling — thread-safe pool over mysqlclient, prevents connection exhaustion
- APScheduler 3.11.x: Scheduling — drives monitoring daemon polling loop (stay on 3.x, not 4.x)
- structlog 25.5.0: Logging — structured JSON output per assignment decision
- prometheus-client 0.24.1: Metrics — VLAN utilization and auth rate counters for Grafana
- python-dotenv 1.x: Secrets — MySQL credentials from environment, not config file

### Expected Features

The system has a clear two-tier MVP. v1 must prove that automated assignment beats manual VLAN distribution. v1.x adds the features that make it production-hardened. v2+ adds features that depend on hardware verification (CoA support) or demonstrated operational need.

**Must have (v1 — table stakes):**
- VLAN assignment at authentication time via rlm_python authorize hook — returns Tunnel-Type/Tunnel-Medium-Type/Tunnel-Private-Group-Id in Access-Accept
- Session-count-based VLAN selection (least-loaded VLAN wins) — sufficient for initial validation; matches commercial baseline
- Health snapshot cache (vlan_state table) — monitoring service polls radacct every 30s, hook reads pre-computed snapshot; prevents auth latency under load
- Configurable VLAN definitions — per-VLAN max_sessions, vlan_id in TOML config; system cannot start without this
- Per-user rate limiting attributes in auth reply — WISPr or vendor-specific bandwidth attributes alongside VLAN assignment
- Graceful fallback (hash-based assignment) — if cache is stale or MySQL is down, hash username/MAC to a VLAN deterministically; authentication must never be blocked
- Structured JSON logging — every assignment decision logged with VLAN ID, session count, and reason

**Should have (v1.x — differentiators):**
- Bandwidth-aware VLAN selection — weight VLANs by actual throughput from radacct interim-update octets; differentiator vs. commercial solutions that are session-count-only
- Alerting on threshold breach — log + optional webhook when VLAN exceeds 80% capacity
- VLAN exclusion / maintenance mode — mark a VLAN out-of-rotation without service restart
- Sticky assignment for reconnecting clients — hash tiebreaker prevents DHCP pool exhaustion from client bouncing

**Defer (v2+):**
- Emergency CoA rebalancing — requires verifying NAS RFC 5176 support against actual venue hardware; high complexity; v1 smart assignment may make this unnecessary
- Dry-run / simulation mode — useful but not required for correctness
- Per-VLAN aggregate bandwidth enforcement — requires network layer traffic shaping outside RADIUS scope

### Architecture Approach

The system has two independent processes communicating exclusively through MySQL. The FreeRADIUS hook (rlm_python) is the hot path: it runs inside FreeRADIUS on every authentication, reads one row per VLAN from the vlan_state table, and returns VLAN Tunnel attributes. The monitoring daemon is the cold path: it runs as a separate systemd service, polls radacct every N seconds to compute per-VLAN load, writes the result to vlan_state, and optionally triggers emergency rebalancing by updating radusergroup. The vlan_state table is the only shared state between the two processes — no IPC, no shared memory. This isolation means the monitoring daemon can fail without affecting authentication.

**Major components:**
1. vlan_balancer.py (rlm_python hook) — VLAN selection at auth time; reads vlan_state only; must complete in <5ms
2. Monitoring daemon (systemd service) — polls radacct, computes load, updates vlan_state, handles alerts and emergency rebalance
3. vlan_state table (custom MySQL table) — pre-computed health snapshot; the sole communication channel between hook and daemon
4. db/queries.py — all SQL centralized; no scattered raw queries; both components use the same module
5. Config file (TOML) — single source of VLAN definitions and thresholds, shared by hook and daemon; daemon reloads on SIGHUP

**Build order mandated by dependencies:**
1. Database schema (vlan_state DDL) — must exist before anything else can run
2. Config loading and validation — both components depend on this
3. Monitoring daemon — produces the vlan_state data the hook depends on; test in isolation first
4. FreeRADIUS hook — depends on vlan_state being populated; integration tests use radtest
5. Emergency rebalancer — highest-risk component; add last after hook is proven correct

### Critical Pitfalls

1. **Using rlm_exec for the hook** — FreeRADIUS forks a process per authentication; causes server to become unresponsive under any real load. Use rlm_python with a persistent interpreter. This is non-negotiable.

2. **SQL connection pool smaller than FreeRADIUS thread pool** — default pool of 10 connections exhausts instantly under event-scale concurrent authentications. Set `pool.max >= num_workers + 25%` before any load testing. Verify with SHOW STATUS during load test.

3. **MyISAM storage engine on radacct** — table-level locking serializes all accounting writes and any join against radacct. Convert to InnoDB and add composite indexes `(UserName, AcctStopTime)` before going live. This is a schema-phase task, not a tuning task.

4. **Stale sessions inflating VLAN load counts** — APs at events crash without sending Accounting-Stop; sessions remain "open" in radacct indefinitely. Implement session expiry in the monitoring service: any session with no AcctUpdateTime update in >2x the NAS interim-update interval is treated as closed. Never trust raw `AcctStopTime IS NULL` as "definitely active."

5. **Live rebalancing triggering re-authentication storm** — disconnecting many users simultaneously via CoA causes a thundering herd that can saturate FreeRADIUS worse than the original saturation. Rate-limit and jitter Disconnect-Request dispatch to max 5-10 per second per VLAN. Rebalance is a last resort, not the primary mechanism.

6. **Race condition between hook and monitoring service on VLAN assignment** — two concurrent authentications can both read "VLAN X is least loaded" simultaneously and both assign to it, exceeding capacity. Use atomic MySQL `UPDATE ... WHERE current_users < max_users` (not read-then-write) for VLAN capacity tracking.

7. **EAP inner-tunnel VLAN attribute propagation failure** — when using WPA2-Enterprise (PEAP/EAP-TTLS), VLAN attributes set in the inner-tunnel post-auth do not reach the outer Access-Accept. Place VLAN logic in the outer virtual server's post-auth section. Verify with tcpdump on the actual Access-Accept packet.

## Implications for Roadmap

Based on research, the architecture dependency chain dictates a clear build order. The system cannot be built inside-out: the database schema must exist before the monitoring daemon, and the monitoring daemon must produce vlan_state data before the hook can be meaningfully tested. Pitfalls 3 and 5 (MyISAM, connection pool) must be addressed in the schema phase — not retrofitted.

### Phase 1: Foundation — Schema, Config, and Database Layer

**Rationale:** Every other component depends on the vlan_state table and config loading being correct. This is also where the most painful production failures (MyISAM, connection pool sizing) are prevented. Getting this right first means every subsequent phase builds on a correct foundation.
**Delivers:** vlan_state table DDL (InnoDB, indexed), db/queries.py with all SQL centralized, config file schema with TOML validation, DBUtils connection pool initialization, MySQL user with least-privilege grants.
**Addresses:** Configurable VLAN definitions (table stakes), MySQL integration with existing FreeRADIUS schema.
**Avoids:** MyISAM pitfall (confirm InnoDB at schema creation), connection pool exhaustion (size pool correctly from the start), SQL injection surface area (centralized queries module).

### Phase 2: Monitoring Daemon

**Rationale:** The monitoring daemon is the producer of vlan_state data. It must exist and be correct before the hook can be tested with realistic data. Building and validating the daemon independently (before touching FreeRADIUS) reduces integration surface area.
**Delivers:** monitor.py daemon (APScheduler polling loop), vlan_health.py (radacct aggregation), stale session expiry logic, vlan_state UPSERT, structured JSON logging, systemd service unit file, alerting on threshold breach.
**Uses:** APScheduler 3.11.x, mysqlclient + DBUtils pool, structlog, prometheus-client.
**Implements:** Monitoring Service Polling Loop pattern (Architecture Pattern 2).
**Avoids:** Stale session inflation pitfall, polling without sleep (100% CPU), SELECT * on radacct (index-aware queries only).

### Phase 3: FreeRADIUS Hook

**Rationale:** The hook depends on vlan_state being populated (Phase 2). Building the hook after the daemon means integration testing against real pre-computed data, not mocks. This is also where race condition prevention (atomic VLAN capacity tracking) must be implemented correctly.
**Delivers:** vlan_balancer.py (rlm_python authorize hook), session-count-based VLAN selection algorithm, Tunnel attribute return, per-user rate limiting attributes, graceful fallback (hash-based assignment when cache stale or MySQL down), FreeRADIUS site configuration, install.sh symlink script.
**Addresses:** VLAN assignment at auth time (P1), session-count selection (P1), health snapshot cache read (P1), per-user rate limiting (P1), graceful fallback (P1).
**Avoids:** rlm_exec (never; rlm_python only), live radacct queries in hook (reads vlan_state only), race condition on assignment (atomic UPDATE pattern), EAP inner-tunnel attribute placement if WPA2-Enterprise is in use.

### Phase 4: Load Testing and Production Hardening

**Rationale:** All pitfalls that only manifest under concurrent load (connection pool exhaustion, VLAN over-assignment race, authentication storms) must be verified before the first real event. This phase cannot be skipped or deferred to the event itself.
**Delivers:** Load test suite (100+ parallel radtest invocations), verified connection pool sizing (SHOW STATUS confirms no exhaustion), confirmed InnoDB on radacct with composite indexes, stale session simulation (AP reboot test), VLAN capacity enforcement test (concurrent authentications must not exceed max), prometheus metrics scraping confirmed.
**Avoids:** All pitfalls in the "Looks Done But Isn't" checklist from PITFALLS.md.

### Phase 5: v1.x Enhancements (Post-First-Event)

**Rationale:** These features improve the system materially but are not required to prove value. Add after v1 is validated in a real event. Emergency CoA requires hardware verification against actual venue NAS before implementation.
**Delivers:** Bandwidth-aware VLAN selection (radacct interim-update octets as weight), VLAN exclusion / maintenance mode, sticky assignment for reconnects (hash tiebreaker), emergency CoA rebalancing with rate-limited Disconnect-Request dispatch (NAS support must be confirmed first).
**Addresses:** Bandwidth-aware selection (P2), VLAN exclusion (P2), sticky assignment (P2), emergency CoA (P3 — defer unless NAS CoA support confirmed).
**Avoids:** Mass disconnect storm (rate-limited dispatch required), CoA without NAS verification (verify RFC 5176 support before implementing).

### Phase Ordering Rationale

- Schema before daemon before hook is mandated by the data dependency chain documented in ARCHITECTURE.md's build order section.
- The MyISAM and connection pool pitfalls are catastrophic in production but trivially preventable at schema setup time — Phase 1 is the correct and only place to address them.
- Load testing is a separate phase because it requires all components to exist and requires active verification of concurrent behavior that unit tests cannot catch.
- v1.x enhancements are deferred because bandwidth-aware selection requires proven interim-update data from real events, and CoA requires hardware verification that cannot be done in development.

### Research Flags

Phases likely needing deeper research during planning:
- **Phase 3 (FreeRADIUS Hook):** rlm_python threading model varies between FreeRADIUS 3.x (THREAD_UNSAFE) and 4.x. Confirm which FreeRADIUS version is deployed before designing the hook's connection pool initialization strategy. The `instantiate()` function and pool lifecycle must be verified against the actual server version.
- **Phase 5 (CoA Rebalancing):** RFC 5176 CoA support varies significantly by AP vendor and firmware version. This must be verified against actual venue hardware before Phase 5 is planned. Do not assume support.

Phases with standard patterns (skip research-phase):
- **Phase 1 (Schema):** MySQL InnoDB table creation, composite index patterns, and DBUtils pool configuration are thoroughly documented with official sources.
- **Phase 2 (Monitoring Daemon):** APScheduler BackgroundScheduler + mysqlclient + structlog are standard Python patterns with extensive documentation.
- **Phase 4 (Load Testing):** radtest parallel invocation and MySQL SHOW STATUS verification are standard FreeRADIUS operational procedures.

## Confidence Assessment

| Area | Confidence | Notes |
|------|------------|-------|
| Stack | HIGH | Core Python libraries verified on PyPI with exact versions; FreeRADIUS integration strategy cross-referenced against official docs and mailing list archives |
| Features | MEDIUM | No direct open-source analogues; features synthesized from FreeRADIUS docs, vendor best practices (Aruba/Cisco), and RADIUS RFCs. MVP definition is well-reasoned but not validated against a real deployment |
| Architecture | MEDIUM | FreeRADIUS hook mechanisms and MySQL table interactions are officially documented; VLAN-balancing-specific architecture is a custom design pattern with no direct published reference |
| Pitfalls | MEDIUM | FreeRADIUS-specific pitfalls (exec module, connection pool, MyISAM) have official documentation; scale-specific behavior at 10,000+ concurrent users is extrapolated from smaller verified findings |

**Overall confidence:** MEDIUM

### Gaps to Address

- **FreeRADIUS version installed on target server:** The hook threading model, rlm_python API, and connection pool lifecycle differ between v3.x and v4.x. Confirm the exact version before implementing Phase 3.
- **NAS/AP vendor and firmware support for RFC 5176 CoA:** Emergency rebalancing via CoA is planned for Phase 5 but cannot be designed without knowing which access points are in use at the venue and whether they support Disconnect-Request. Verify before Phase 5 planning.
- **MariaDB vs MySQL on target server:** mysqlclient works with both, but the system library dependency differs (`libmariadb-dev` vs `default-libmysqlclient-dev`). Run `mysql --version` on the server before Phase 1 to confirm.
- **Acct-Interim-Interval configuration on NAS:** Bandwidth-aware selection (v1.x) depends on NAS sending interim accounting updates. Confirm that the access points are configured to send `Acct-Interim-Interval` at a reasonable interval (60-300s) before planning Phase 5.
- **Authentication type in use (WPA2-Personal vs WPA2-Enterprise/EAP):** If WPA2-Enterprise (PEAP/EAP-TTLS) is used, Phase 3 must handle inner-tunnel vs outer-server VLAN attribute placement. Confirm with the network team before Phase 3 planning.

## Sources

### Primary (HIGH confidence)
- FreeRADIUS official docs v4.0.0 (rlm_python, rlm_sql, CoA, Tuning Guide): https://www.freeradius.org/documentation/freeradius-server/4.0.0/
- RFC 5176 — CoA/Disconnect extensions: https://www.freeradius.org/rfc/rfc5176.html
- RFC 4675 — VLAN Tunnel attributes: https://www.freeradius.org/rfc/rfc4675.html
- mysqlclient 2.2.8 on PyPI (Python >=3.10): https://pypi.org/project/mysqlclient/
- DBUtils 3.1.2 on PyPI: https://pypi.org/project/DBUtils/
- prometheus-client 0.24.1 on PyPI: https://pypi.org/project/prometheus-client/
- structlog 25.5.0 on PyPI: https://pypi.org/project/structlog/

### Secondary (MEDIUM confidence)
- FreeRADIUS wiki (rlm_sql, rlm_python, virtual server sections): https://wiki.freeradius.org/
- FreeRADIUS Connection Pool docs: https://www.networkradius.com/doc/3.0.10/raddb/mods-available/pool.html
- Aruba VLAN pooling documentation (MAC hash stickiness): https://arubanetworking.hpe.com/techdocs/
- Cisco large public WiFi design guide 2024: https://www.cisco.com/c/en/us/support/docs/wireless/catalyst-9800-series-wireless-controllers/222000-design-guide-cx-wireless-for-large-pub.html
- FreeRADIUS mailing list — exec module load warning, rlm_python GIL serialization: https://lists.freeradius.org/pipermail/freeradius-users/
- FreeRADIUS exec module warning: https://networkradius.com/doc/3.0.10/raddb/mods-available/exec.html

### Tertiary (LOW confidence)
- Dynamic VLAN assignment with FreeRADIUS (third-party blog, cross-verified): https://ridgeline.pl/2024/10/08/dynamic-vlan-assignment-with-extremecloudiq-and-freeradius/
- radacct stale session handling — Mikrotik community blog: https://aacable.wordpress.com/2017/11/01/mikrotik-with-freeradiusmysql-dealing-with-stale-sessions-in-fr-part-5/
- mysqlclient vs PyMySQL benchmark comparison (industry blog, multiple sources agree on conclusion): https://medium.com/connecteam-engineering/pymysql-vs-mysqlclient-vs-asyncmy-vs-aiomysql-76c497e5596d

---
*Research completed: 2026-02-24*
*Ready for roadmap: yes*
