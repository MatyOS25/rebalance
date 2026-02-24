# Pitfalls Research

**Domain:** RADIUS VLAN Rebalancing System (FreeRADIUS + MySQL + daloRADIUS)
**Researched:** 2026-02-24
**Confidence:** MEDIUM — FreeRADIUS-specific pitfalls verified via official docs and mailing list archives; scale-specific behavior at 10,000+ concurrent users extrapolated from smaller-scale verified findings. Some claims are MEDIUM rather than HIGH due to limited publicly documented large-event post-mortems.

---

## Critical Pitfalls

### Pitfall 1: Using exec Module for the Authentication Hook

**What goes wrong:**
The FreeRADIUS `rlm_exec` module (shell script invocation) is used for the VLAN allocation hook because it's the most obvious integration point. Under load — even moderate load — the server spawns processes per-request. When many authentication requests arrive simultaneously, thread workers pile up waiting for slow processes, the FreeRADIUS internal queue fills, and new authentication packets are silently dropped. The NAS (access point) retransmits, creating a compounding request storm that brings the server to its knees.

**Why it happens:**
The exec module is simple to prototype with. One or two test authentications work fine. The failure only manifests under concurrent load. The FreeRADIUS mailing list explicitly documents this: "The exec module may look like it works for one or two tests, but in a live situation it can cause the server to become unresponsive under load. Executing programs is very slow."

**How to avoid:**
Use `rlm_perl` or `rlm_python` instead. Both load the interpreter once into the server process memory — there is no per-request process fork overhead. The FreeRADIUS wiki states: "Because the perl interpreter is loaded into memory including the script, it is very fast, and you will not waste time waiting for perl to start up like you would with Exec-Program-Wait." If the hook logic is simple enough (pure SQL reads), implement it directly in `unlang` (FreeRADIUS's native policy language) with the `sql` module — no external interpreter at all.

**Warning signs:**
- Authentication latency increases as concurrent users grow
- FreeRADIUS logs show "Delaying response" messages
- NAS logs show retransmit attempts
- `radmin` shows thread pool near `max_workers`
- Any authentication taking >100ms under moderate load

**Phase to address:** Hook implementation phase (the first phase that writes the VLAN allocation logic)

---

### Pitfall 2: MySQL Connection Pool Smaller Than the FreeRADIUS Thread Pool

**What goes wrong:**
FreeRADIUS spawns N worker threads. The SQL module connection pool is configured with fewer than N connections (the default pool size is often 10). When all SQL connections are in use, threads attempting to authenticate block. Under burst load at events — where 10,000+ users may authenticate within minutes of doors opening — threads stall waiting for a free SQL connection. FreeRADIUS logs "No connections available and at max connection limit." Authentication requests pile up, overflow the internal request queue, and are silently discarded (UDP — no retransmit guarantee at the RADIUS protocol level).

**Why it happens:**
The default SQL pool configuration ships for development environments, not 10,000-user events. The relationship between thread count and SQL pool size is non-obvious and not prominently documented. Developers tune thread count but forget to match SQL pool size.

**How to avoid:**
Set SQL pool `max` connections >= FreeRADIUS `num_workers` (thread pool size). A safe formula: `sql_pool_max = num_workers + (num_workers * 0.25)` to allow for bursts. Also set `pool.start` equal to `pool.min` at a reasonable pre-warmed value (e.g., 20) so the pool does not start cold. Verify with: `SELECT * FROM information_schema.processlist` during load testing to confirm connections are being used, not exhausted.

**Warning signs:**
- "No connections available and at max connection limit" in FreeRADIUS logs
- `radmin` shows requests being queued but not processed
- Authentication success rate drops while FreeRADIUS process is healthy
- MySQL `SHOW STATUS LIKE 'Threads_connected'` at max_connections during auth spikes

**Phase to address:** Database integration phase and load testing phase

---

### Pitfall 3: MyISAM Storage Engine on radacct (Accounting Table)

**What goes wrong:**
The radacct table uses MyISAM (historically the FreeRADIUS default schema). MyISAM uses table-level locking: every INSERT (Accounting-Start), UPDATE (Interim-Update), and DELETE (Accounting-Stop) takes an exclusive table lock. At 10,000 concurrent sessions with interim accounting updates every 60 seconds, this table becomes a global mutex. Authentication queries that join radacct for session checking block behind accounting writes. The whole system grinds to single-threaded throughput for anything touching radacct.

**Why it happens:**
The FreeRADIUS default MySQL schema files shipped with MyISAM for compatibility. Many operators install the schema without reading the tuning guide, which explicitly recommends InnoDB for radacct. daloRADIUS setups inherit the same issue.

**How to avoid:**
Convert radacct (and all RADIUS tables) to InnoDB before going live: `ALTER TABLE radacct ENGINE=InnoDB;`. Also add the composite indexes the FreeRADIUS tuning guide recommends: `(UserName, AcctStopTime)` and `(AcctUniqueId)`. For extreme scale, consider an in-memory HEAP table for live sessions only, flushing to InnoDB radacct on session close. The FreeRADIUS wiki documents this pattern explicitly.

**Warning signs:**
- MySQL `SHOW ENGINE INNODB STATUS` showing lock waits on radacct
- `SHOW TABLE STATUS LIKE 'radacct'` showing `Engine: MyISAM`
- Authentication latency spikes correlated with accounting interim-update intervals
- `SHOW PROCESSLIST` showing many threads in "Waiting for table level lock"

**Phase to address:** Database setup / schema phase (before any load testing)

---

### Pitfall 4: Live VLAN Rebalancing Causes Mass Disconnection and Re-authentication Storm

**What goes wrong:**
The monitoring service detects a saturated VLAN and triggers rebalancing by moving users via CoA (Change of Authorization) or Disconnect-Request. RADIUS CoA for VLAN changes requires a Disconnect-Request (not a CoA-Request) to force the client onto the new VLAN — the client must release its IP and re-authenticate. If 500 users are moved simultaneously, 500 Disconnect-Requests go out, 500 devices re-authenticate simultaneously, and the authentication server faces a sudden spike equal to a small event connect-storm. This spike can saturate the RADIUS server and MySQL, causing the very degradation the rebalance was meant to fix — plus user disruption.

**Why it happens:**
The instinct is "fix the overloaded VLAN now." The CoA documentation notes that for VLAN changes, Disconnect-Request is required (CoA-Request alone cannot force a new DHCP lease / IP on the new VLAN). Nobody models the re-auth storm that 500 simultaneous disconnects create.

**How to avoid:**
Rebalance gradually — never disconnect more than 5-10% of the VLAN population per minute. Implement a jittered staggered disconnect queue in the monitoring service: pick candidates, shuffle, dispatch disconnects with a random 0-5 second delay between each. The architecture decision in PROJECT.md ("rebalance ao vivo apenas crítico") is correct — enforce it in code with a rate limiter on Disconnect-Request dispatch. Only trigger live rebalancing when a VLAN is above a critical threshold (e.g., >95% capacity), not at moderate saturation.

**Warning signs:**
- Rebalancing code dispatches all CoA/Disconnect messages in a loop without delay
- No rate limit on disconnect dispatch in the monitoring service
- No "gradual rebalance" mode — only "move N users" without throttling

**Phase to address:** Monitoring service implementation phase and rebalancing algorithm design

---

### Pitfall 5: Race Condition Between Hook and Monitoring Service on VLAN Assignment

**What goes wrong:**
The hook (running at authentication time inside FreeRADIUS) reads current VLAN load from MySQL, selects the least-loaded VLAN, and writes the assignment to radreply/radusergroup. The monitoring service also writes to the same tables to move users between VLANs. Under high concurrency, two authentication requests for different users can simultaneously read the same "least-loaded VLAN" (the read-decide-write gap), assign both users to it, and over-fill it. Alternatively, the monitoring service updates a user's VLAN assignment in radreply while FreeRADIUS is mid-authentication for that same user, producing inconsistent state.

**Why it happens:**
The hook and monitoring service are two independent processes sharing the same MySQL tables without a locking protocol. In development, one user at a time makes the race invisible. Under 10,000 concurrent authentications, the race window is hit constantly.

**How to avoid:**
Use MySQL advisory locks (`GET_LOCK('vlan_assignment', timeout)`) or `SELECT ... FOR UPDATE` on the VLAN capacity counter row for the atomic read-increment-write operation in the hook. For VLAN capacity tracking, use a dedicated `vlan_load` table with atomic `UPDATE vlan_load SET current_users = current_users + 1 WHERE vlan_id = ? AND current_users < max_users` — this is naturally atomic in InnoDB. The monitoring service must use the same locking discipline when modifying assignments. Never read-then-write without holding a lock in concurrent contexts.

**Warning signs:**
- VLANs frequently exceeding their configured capacity despite limits
- Users ending up on the wrong VLAN after rebalancing
- Inconsistent counts between live radacct sessions and VLAN load tracking
- No transaction wrapping in hook or monitoring service DB writes

**Phase to address:** Hook implementation phase (database write path design)

---

### Pitfall 6: Stale Sessions in radacct Causing Incorrect VLAN Load Counts

**What goes wrong:**
Users disconnect without sending an Accounting-Stop (AP crash, power failure, network interruption). Their session remains "open" in radacct (AcctStopTime = NULL). The VLAN load counter (based on counting active sessions) is inflated. The balancing algorithm avoids the "overloaded" VLAN — which may actually have room — and piles users into other VLANs. Over a multi-hour event, stale sessions accumulate and skew the entire load picture. In the worst case, all VLANs appear full and the system stops assigning users.

**Why it happens:**
UDP accounting is fire-and-forget. Access points at events crash, reboot, or lose connectivity. The Accounting-Stop never arrives. FreeRADIUS has no built-in "session timeout" for radacct cleanup. At events, infrastructure reliability is lower than in ISP deployments.

**How to avoid:**
Implement session expiry in the monitoring service: any radacct session with AcctStopTime = NULL and last update (AcctUpdateTime) older than 2× the NAS interim-update interval should be treated as stale and expired. Configure access points to send `Acct-Status-Type = Accounting-On` on boot, which FreeRADIUS uses to clear stale sessions for that NAS. Derive VLAN load from a combination of radacct AND the monitoring service's own VLAN tracking table — use the monitoring table as ground truth and reconcile against radacct periodically. Do not use raw radacct session count as the only source of truth for VLAN load.

**Warning signs:**
- `SELECT COUNT(*) FROM radacct WHERE AcctStopTime IS NULL AND AcctUpdateTime < NOW() - INTERVAL 10 MINUTE` returns large numbers
- VLAN load counts drift above physical capacity during the event
- Users unable to authenticate even though the VLAN infrastructure has capacity

**Phase to address:** Monitoring service design phase

---

### Pitfall 7: EAP Inner-Tunnel / Outer-Server VLAN Attribute Propagation Failure

**What goes wrong:**
If the event uses WPA2-Enterprise (EAP-TTLS or PEAP) rather than MAC-based or captive-portal authentication, VLAN assignment attributes (Tunnel-Type, Tunnel-Medium-Type, Tunnel-Private-Group-Id) must be present in the *outer* Access-Accept, not the inner-tunnel reply. A common mistake is adding VLAN attributes in the `post-auth` section of the `inner-tunnel` virtual server. They appear to work in simple tests but fail with real clients because "the last packet of the inner-tunnel authentication may not be the last packet of the outer session." The outer Access-Accept goes out without VLAN attributes. Users authenticate successfully but land on the default VLAN.

**Why it happens:**
The two-phase EAP architecture (inner-tunnel + outer default server) is non-obvious. Development testing often uses PAP or CHAP (no inner tunnel), which masks the issue. The FreeRADIUS documentation calls this out explicitly but only in the inner-tunnel documentation — developers miss it.

**How to avoid:**
Place VLAN assignment logic in the `post-auth` section of the *outer* default virtual server, or copy attributes to `outer.session-state` from the inner-tunnel `post-auth` section. Confirm the outer Access-Accept contains the tunnel attributes by capturing with `tcpdump` or `radiusd -X` before deploying. If using EAP-TTLS/PEAP, also verify `use_tunneled_reply = yes` in the EAP module configuration.

**Warning signs:**
- VLAN attributes are set correctly in radreply/radusergroup but users always land on the default VLAN
- `radiusd -X` output shows VLAN attributes in the inner-tunnel reply but NOT in the final Access-Accept
- Test authentication with `radtest` (PAP) works but real WiFi client ignores VLAN assignment

**Phase to address:** Hook integration testing phase

---

## Technical Debt Patterns

| Shortcut | Immediate Benefit | Long-term Cost | When Acceptable |
|----------|-------------------|----------------|-----------------|
| Use exec module for hook instead of rlm_perl/rlm_python | Faster to prototype, any language works | Server becomes unresponsive under concurrent load; causes retransmit storms | Never in production |
| Track VLAN load with raw COUNT(*) on radacct | No extra table needed | Slow query, includes stale sessions, inaccurate under load | Development/testing only |
| Default SQL pool size (10 connections) | Zero configuration | Pool exhaustion at >10 concurrent auth threads | Never for production events |
| MyISAM on radacct | No migration step | Table-level locks create serialization bottleneck | Never |
| Single rebalancing threshold (move all at once) | Simple logic | Re-auth storm when triggered | Never in production |
| No transaction on hook DB write | Simpler code | Race conditions cause VLAN over-assignment | Never |

---

## Integration Gotchas

| Integration | Common Mistake | Correct Approach |
|-------------|----------------|------------------|
| FreeRADIUS hook → MySQL | Using exec module to call an external script that connects to MySQL | Use rlm_perl/rlm_python with a persistent DB connection, or use rlm_sql directly in unlang |
| Monitoring service → MySQL | Treating radreply/radusergroup as the single source of truth for load | Maintain a separate `vlan_load` table with atomic counters; use radacct only for reconciliation |
| CoA / Disconnect-Request → NAS | Sending all Disconnect-Requests in a tight loop during rebalancing | Rate-limit and jitter Disconnect-Request dispatch; never > 5-10 per second per VLAN |
| External service → FreeRADIUS MySQL | Modifying radreply while FreeRADIUS is authenticating without locking | Use `SELECT ... FOR UPDATE` or advisory locks; coordinate writes through the same transaction discipline |
| Monitoring service → stale sessions | Trusting AcctStopTime = NULL as "active" without timeout check | Expire sessions where AcctUpdateTime > 2× interim-update interval |
| daloRADIUS → direct MySQL writes | Assuming daloRADIUS will "see" and invalidate changes made outside it | daloRADIUS caches nothing critical for auth flow; writes to MySQL are effective; however, daloRADIUS UI will show stale data until page refresh — document this clearly |

---

## Performance Traps

| Trap | Symptoms | Prevention | When It Breaks |
|------|----------|------------|----------------|
| VLAN load query via full table scan on radacct | Auth latency >200ms even at low load | Add `(UserName, AcctStopTime)` and `(NASIPAddress, AcctStopTime)` composite indexes; use dedicated vlan_load counter table instead | ~100,000 rows in radacct (single-day event) |
| Polling loop in monitoring service with no sleep | 100% CPU on monitoring host, MySQL query storm | Add configurable poll interval (minimum 5s); use SLEEP() or scheduler | Immediately |
| Accounting interim-update interval too short | MySQL write storm from 10,000 sessions updating every 60s = 167 writes/sec sustained | Set interim-update to 300s for events; accounting is not billing-critical | ~5,000 concurrent users with 60s interval |
| SELECT * on radacct for load calculation | Slow queries; full table scan | SELECT only COUNT() with proper WHERE clause and indexes; use dedicated counter table | >1,000 rows |
| FreeRADIUS max_requests too low | "Ignoring request" in logs; authentications silently dropped | Set `max_requests = 65536` for event scale; formula: clients × expected_burst_factor | Queue fills at ~256 (default) during event connect-storm |
| No query cache / read replica for monitoring | Monitoring queries compete with auth queries on same MySQL instance | Run monitoring read queries against a replica or use query caching; auth reads must have priority | >5,000 concurrent sessions |

---

## Security Mistakes

| Mistake | Risk | Prevention |
|---------|------|------------|
| MySQL user for FreeRADIUS/monitoring has full DB privileges | Compromise of RADIUS host gives full database access | Create least-privilege MySQL users: auth user needs SELECT on radcheck/radreply/radusergroup/nas, INSERT/UPDATE on radacct; monitoring user needs SELECT on radacct, UPDATE on vlan_load only |
| VLAN load data stored in plain user-accessible table with no write protection | Malicious client or compromised script can set any VLAN's load to 0, forcing all users there | Restrict WRITE on vlan_load to monitoring service user only; auth hook user gets READ only on vlan_load |
| Hook script logs full RADIUS packet contents | Passwords or session keys in log files | Never log Attribute-Value pairs from the hook; log only VLAN decision and user identifier |
| Direct MySQL access from untrusted network | Database exposed to event WiFi segment | MySQL must bind only to localhost or management VLAN; never expose port 3306 to user-facing VLANs |

---

## "Looks Done But Isn't" Checklist

- [ ] **VLAN allocation hook:** Test with 50+ simultaneous `radtest` invocations — not just one. Verify no timeouts, no dropped requests, no over-assignment to a single VLAN.
- [ ] **SQL connection pool:** Verify `pool.max` >= FreeRADIUS `num_workers` in radiusd.conf. Run `SHOW STATUS LIKE 'Threads_connected'` during load test to confirm connections are being reused, not exhausted.
- [ ] **radacct engine:** Run `SHOW TABLE STATUS LIKE 'radacct'` and confirm `Engine: InnoDB`. Check that composite indexes exist on `(UserName, AcctStopTime)`.
- [ ] **Stale session handling:** Simulate an AP reboot (kill NAS without sending Accounting-Stop) and verify the monitoring service expires orphaned sessions within 2× interim-update intervals.
- [ ] **Live rebalancing rate limit:** Verify the monitoring service dispatches Disconnect-Requests with a delay between each — trace the code path, do not assume it's throttled.
- [ ] **EAP outer-server VLAN attributes:** If using WPA2-Enterprise, capture the actual Access-Accept packet with `tcpdump -i any -w capture.pcap port 1812` and verify Tunnel-Private-Group-Id is present in the *outer* reply.
- [ ] **Hook under load:** Run `radtest` in parallel (100 concurrent) while the monitoring service is also writing — verify no deadlocks, no "Lock wait timeout exceeded" MySQL errors.
- [ ] **VLAN capacity enforcement:** Verify the algorithm refuses to assign a user to a VLAN at >95% capacity even if concurrent authentications race — the atomic UPDATE must fail and the hook must fall back to the next-best VLAN.

---

## Recovery Strategies

| Pitfall | Recovery Cost | Recovery Steps |
|---------|---------------|----------------|
| exec module in production hook | HIGH — requires FreeRADIUS restart | Replace exec with rlm_perl/rlm_python; restart FreeRADIUS during low-traffic window; monitor thread pool immediately after |
| MySQL connection pool exhaustion | LOW — config change + reload | Increase pool.max in sql.conf; `radiusctl reload`; monitor with SHOW PROCESSLIST |
| MyISAM radacct under load | MEDIUM — ALTER TABLE while event is live | `ALTER TABLE radacct ENGINE=InnoDB;` (online DDL in MySQL 5.6+); monitor replication lag if replicas exist |
| Mass disconnect storm from rebalancing | HIGH — requires live traffic intervention | Stop monitoring service immediately; wait for re-auth storm to subside (~2-5 min); re-enable with rate limiting |
| Stale session accumulation | LOW — SQL cleanup | Run `UPDATE radacct SET AcctStopTime=NOW() WHERE AcctStopTime IS NULL AND AcctUpdateTime < NOW() - INTERVAL X MINUTE`; reset VLAN load counters from fresh radacct count |
| Race condition VLAN over-assignment | MEDIUM — requires VLAN rebalancing | Trigger manual rebalance (gradual) via monitoring service; add missing transaction logic in next deploy |

---

## Pitfall-to-Phase Mapping

| Pitfall | Prevention Phase | Verification |
|---------|------------------|--------------|
| exec module for hook | Hook implementation (early) | Load test with 100 parallel radtest before merging |
| SQL connection pool undersized | Database integration phase | SHOW STATUS during load test; no "No connections available" errors |
| MyISAM on radacct | Database schema phase (first) | SHOW TABLE STATUS confirms InnoDB before any load testing |
| Mass disconnect storm during rebalance | Monitoring service + rebalancing algorithm phase | Code review of dispatch path; integration test with rate-limit verification |
| Race condition on VLAN assignment | Hook implementation phase | Parallel auth test + VLAN count audit; no VLAN exceeds max |
| Stale sessions inflating load | Monitoring service phase | AP reboot simulation; verify stale session cleanup within 2× interim-update interval |
| EAP inner-tunnel VLAN attribute loss | Hook integration testing phase | tcpdump capture of actual Access-Accept packet; only relevant if using WPA2-Enterprise |

---

## Sources

- [FreeRADIUS Tuning Guide (v4.0)](https://www.freeradius.org/documentation/freeradius-server/4.0.0/howto/tuning/tuning_guide.html) — InnoDB recommendation, thread pool, SQL module in session section
- [FreeRADIUS SQL Module Documentation](https://www.freeradius.org/documentation/freeradius-server/3.2.9/tutorials/sql.html) — connection pool configuration
- [FreeRADIUS Connection Pool Documentation](https://www.networkradius.com/doc/3.0.10/raddb/mods-available/pool.html) — pool parameters, start/min/max behavior
- [FreeRADIUS Thread Pool Documentation](https://www.networkradius.com/doc/3.0.10/raddb/thread-pool.html) — worker count, queue behavior
- [FreeRADIUS Using CoA](https://www.freeradius.org/documentation/freeradius-server/4.0.0/howto/protocols/radius/using_coa.html) — silent failure on malformed CoA, Disconnect-Request requirement for VLAN change
- [FreeRADIUS rlm_perl Wiki](https://wiki.freeradius.org/modules/Rlm_perl) — persistent interpreter, performance vs exec
- [FreeRADIUS exec module mailing list](https://freeradius-users.freeradius.narkive.com/03cG7RHJ/rate-limit-radius-requests) — "exec module causes server to become unresponsive under load"
- [FreeRADIUS issue #4292 — delayed responses under high load](https://github.com/FreeRADIUS/freeradius-server/issues/4292)
- [FreeRADIUS "No connections available" mailing list](https://lists.freeradius.org/pipermail/freeradius-users/2021-June/100126.html)
- [FreeRADIUS radacct/stale session handling — Mikrotik blog](https://aacable.wordpress.com/2017/11/01/mikrotik-with-freeradiusmysql-dealing-with-stale-sessions-in-fr-part-5/)
- [daloRADIUS GitHub issue #576 — Dynamic VLAN assignment with MariaDB](https://github.com/lirantal/daloradius/issues/576)
- [FreeRADIUS inner-tunnel post-auth VLAN attribute mailing list](https://lists.freeradius.org/pipermail/freeradius-users/2019-December/097055.html)
- [FreeRADIUS Recommendations for SQL IP Pool (MariaDB vs MySQL SKIP LOCKED)](https://www.freeradius.org/documentation/freeradius-server/4.0.0/howto/modules/sqlippool/recommendations.html)
- [MySQL Avoiding Race Conditions with Named Locks](https://medium.com/@andy.tarpley/avoiding-race-conditions-with-mysql-named-locks-93662f2a1444)

---
*Pitfalls research for: RADIUS VLAN Rebalancing System (FreeRADIUS + daloRADIUS + MySQL, 10,000+ concurrent users)*
*Researched: 2026-02-24*
