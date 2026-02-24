# Feature Research

**Domain:** RADIUS VLAN rebalancing system for large-scale event networks
**Researched:** 2026-02-24
**Confidence:** MEDIUM — No direct open-source analogues found; findings synthesized from FreeRADIUS docs, vendor best practices (Aruba/Cisco/Fortinet), RADIUS RFCs, and community deployments

---

## Feature Landscape

### Table Stakes (Users Expect These)

Features the operator assumes exist. Missing these = system is not functional.

| Feature | Why Expected | Complexity | Notes |
|---------|--------------|------------|-------|
| VLAN assignment at authentication time | Core value: assign user to least-loaded VLAN at the moment they connect via FreeRADIUS post-auth hook | MEDIUM | Implemented by writing Tunnel-Type/Tunnel-Medium-Type/Tunnel-Private-Group-ID to radreply or radgroupreply at auth time; the hook must execute in <100ms or RADIUS times out |
| Least-loaded VLAN selection algorithm | Without this, assignment is random and VLANs still saturate unevenly | HIGH | Must count active sessions per VLAN from radacct WHERE acctstoptime IS NULL + group by VLAN; must also incorporate bandwidth headroom; pure session count ignores heavy vs light users |
| Configurable VLAN capacity thresholds | Operators need to set max users and max bandwidth per VLAN — no defaults make sense for all hardware | LOW | YAML/JSON config file; per-VLAN: max_sessions, max_bandwidth_mbps, warning_threshold_pct |
| Per-user rate limiting (download/upload) | Standard expectation for multi-tenant shared WiFi; prevents single user from consuming all bandwidth | MEDIUM | Delivered via RADIUS reply attributes (vendor-specific: Mikrotik-Rate-Limit, Cisco-AVPair rate-limit, or WISPr-Bandwidth attributes depending on AP vendor) |
| Continuous VLAN health monitoring | Must detect saturation before it causes failures; polling loop watching radacct active sessions | MEDIUM | Background service, not the auth hook; queries radacct every N seconds; tracks session count and (if available) interim-update bandwidth deltas |
| Alerting on threshold breach | Operator must know when a VLAN is approaching saturation so they can investigate | LOW | Log-based at minimum; stderr + structured JSON log line; no dashboard required |
| MySQL integration with existing FreeRADIUS schema | System must work with radcheck, radreply, radgroupreply, radusergroup, radacct as-is | MEDIUM | Direct MySQL queries; must not break daloRADIUS by corrupting shared tables; use transactions for writes |
| Configurable file (no code changes for new events) | Each event may have different VLAN layout, capacity, and rate limits | LOW | Single config file; VLANs defined as list with per-VLAN attributes; rate-limit profiles defined once and referenced |
| Graceful degradation on monitoring service failure | If monitoring is down, auth hook must still work using last-known state or fallback assignment | MEDIUM | Cache last VLAN health snapshot in shared memory/file; auth hook reads cache; if cache stale > X seconds, fall back to hash-based assignment |

### Differentiators (Competitive Advantage)

Features that go beyond table stakes and make this system materially better.

| Feature | Value Proposition | Complexity | Notes |
|---------|-------------------|------------|-------|
| Bandwidth-aware selection (not just session count) | 100 light mobile users != 100 laptop users streaming video; counting sessions equally is naive | HIGH | Requires NAS to send Acct-Interim-Interval updates; monitoring service sums acctinputoctets + acctoutputoctets deltas per VLAN from radacct; divides by interval to get throughput; uses throughput headroom as primary weight |
| Emergency rebalancing via RADIUS CoA | When a VLAN is truly saturated and new connections are blocked, forced migration of a subset of users is the escape valve | HIGH | FreeRADIUS supports originating CoA Disconnect-Request (RFC 5176); NAS must support RFC 3576/5176; sends Disconnect to N users on saturated VLAN; they re-auth and get placed on a healthier VLAN; must be minimally disruptive (move least-recently-connected users) |
| Sticky assignment for reconnecting clients | Hash-based fallback ensures a reconnecting client goes to the same VLAN it left, preventing DHCP pool exhaustion caused by clients bouncing across VLANs | MEDIUM | Store user->VLAN mapping in a small state table or use MAC/username hash mod VLAN_count as tiebreaker when VLANs are roughly equal; Aruba's commercial implementation validates this pattern |
| Per-VLAN aggregate bandwidth enforcement | RADIUS sets per-user limits, but a VLAN can still saturate if it has many users each at their individual cap | HIGH | Requires external traffic shaping (tc/iptables on gateway, or AP vendor feature); RADIUS alone cannot enforce aggregate VLAN bandwidth; this is a "configure the network layer" feature, not a RADIUS feature |
| Dry-run/simulation mode | Operators can test assignment logic against real data without affecting live sessions before deploying to production | LOW | CLI flag; reads current radacct state and simulates VLAN assignments for N hypothetical new users using the configured algorithm; prints distribution |
| Structured JSON logging | Enables log aggregation and post-event analysis; grep-friendly for debugging at 3am during an event | LOW | Every assignment decision logged as JSON: {timestamp, username, vlan_id, vlan_session_count, vlan_bandwidth_pct, reason} |
| VLAN exclusion list (maintenance mode per VLAN) | During an event, a VLAN may need to be taken out of rotation without restarting the service | LOW | Config reload without restart, or runtime command; excluded VLANs are skipped in selection; existing sessions on that VLAN are not affected unless CoA rebalancing triggers |

### Anti-Features (Commonly Requested, Often Problematic)

Features that seem useful but create more problems than they solve in this context.

| Feature | Why Requested | Why Problematic | Alternative |
|---------|---------------|-----------------|-------------|
| Web dashboard / UI | Operators want visibility during events | Adds a web server, authentication, deployment complexity; the event is the wrong time to debug UI bugs; this is a backend reliability tool | Structured JSON logs + any existing log viewer (tail, grep, Kibana); daloRADIUS already provides a management UI |
| Real-time VLAN reassignment for all users on threshold breach | Seems like it would fix saturation fast | Moving connected users triggers IP release/renew, breaking active TCP sessions (VoIP drops, uploads fail); Cisco recommends against this; causes "authentication storms" where everyone re-auths simultaneously, overloading FreeRADIUS at exactly the wrong moment | Emergency CoA for a small subset (5-10% of users on the saturated VLAN); new connections routed to healthy VLANs naturally drains the saturated one over time |
| Per-user session time limits / quota enforcement | Seems fair for shared networks | Time-based accounting creates massive radacct table growth at 10K+ users; Cisco explicitly warns "avoid time-based accounting at all costs"; quota enforcement adds state that makes the auth hook slower | Rate limiting per user achieves fairness without quota complexity; if users disconnect after X hours naturally, DHCP leases expire |
| SNMP polling of AP/switch for bandwidth metrics | "Real" bandwidth data is better than accounting estimates | SNMP polling requires access credentials to all APs, increases surface area, and is not available in all deployments; SNMP MIB for per-VLAN throughput varies by vendor | Use radacct interim-update packets as the bandwidth signal; configure NAS to send Acct-Interim-Interval = 60 (seconds); this is standardized across all RADIUS-compatible NAS devices |
| Direct FreeRADIUS config file modification | Seems like the most native integration | FreeRADIUS config files are complex; modifying them at runtime risks breaking the RADIUS server entirely; daloRADIUS manages these files and could conflict | Write only to MySQL tables (radreply, radusergroup, radgroupreply); FreeRADIUS reads these at auth time without any config reload |
| Captive portal / login page integration | Some operators want a branded experience | Out of scope; daloRADIUS/existing infrastructure already handles this; adding a captive portal means owning that user flow and all its edge cases | Defer to existing daloRADIUS functionality |
| User-facing rate limit negotiation | Let users request higher speeds | Requires a UI, user accounts with upgraded tiers, and billing logic | Define rate limit tiers in config; assign users to tiers in daloRADIUS; the rebalancer enforces the tier's rate attributes |

---

## Feature Dependencies

```
[MySQL connection + schema access]
    └──required by──> [VLAN assignment at auth time]
    └──required by──> [VLAN health monitoring]
    └──required by──> [Assignment algorithm]

[VLAN health monitoring (background service)]
    └──required by──> [Bandwidth-aware selection]
    └──required by──> [Alerting on threshold breach]
    └──required by──> [VLAN exclusion / maintenance mode]
    └──feeds──> [Assignment algorithm] (via health snapshot cache)

[VLAN assignment at auth time (post-auth hook)]
    └──requires──> [Assignment algorithm]
    └──requires──> [Health snapshot cache] (for sub-100ms reads)

[Assignment algorithm]
    └──requires──> [Configurable VLAN capacity thresholds]
    └──enhanced by──> [Bandwidth-aware selection]
    └──enhanced by──> [Sticky assignment for reconnects]

[Per-user rate limiting]
    └──requires──> [VLAN assignment at auth time] (rate limit is returned in same auth reply)
    └──requires──> [Configurable rate limit profiles in config]

[Emergency CoA rebalancing]
    └──requires──> [VLAN health monitoring] (must know which VLAN is saturated)
    └──requires──> [NAS CoA support] (RFC 3576/5176 — verify against actual AP hardware)
    └──conflicts with──> [Real-time mass reassignment] (do CoA on subset only, never all)

[Configurable file]
    └──required by──> [All features] (system cannot start without valid config)

[Dry-run/simulation mode]
    └──requires──> [Assignment algorithm]
    └──requires──> [MySQL access] (reads live radacct state)
```

### Dependency Notes

- **Health monitoring requires MySQL access:** The monitoring loop queries radacct for active sessions. If the query takes > 1 second at 10K sessions, the polling interval must be increased or the query must be optimized with indexes on acctstoptime and the VLAN-identifying column.
- **Auth hook requires health snapshot cache:** The post-auth hook fires synchronously during authentication. A direct MySQL aggregate query at auth time would be too slow under load. The monitoring service writes a cache (in-process map, shared memory, or a small Redis-like key-value) that the hook reads in microseconds.
- **CoA requires NAS support:** Not all AP vendors support RFC 5176 CoA/Disconnect. This must be verified against the actual hardware in the event venue before relying on this feature. If NAS does not support CoA, emergency rebalancing is not possible.
- **Per-VLAN aggregate bandwidth enforcement conflicts with pure RADIUS approach:** RADIUS only controls per-user attributes in the auth reply. Enforcing a total VLAN bandwidth ceiling requires traffic shaping on the network layer (AP, gateway, or switch). This is out of scope for a RADIUS-level tool but should be documented as a network configuration prerequisite.

---

## MVP Definition

### Launch With (v1)

Minimum viable product — validates that automated VLAN assignment beats manual distribution.

- [ ] **MySQL connection with FreeRADIUS schema** — prerequisite for everything; must handle connection pooling and query timeouts gracefully
- [ ] **Session-count-based VLAN selection algorithm** — simpler than bandwidth-aware; least-occupied VLAN wins; sufficient for initial validation
- [ ] **Post-auth hook integration** — the core mechanism; FreeRADIUS calls this at every authentication; must return in <100ms; writes Tunnel-Private-Group-ID to radreply
- [ ] **Configurable VLAN definitions** — YAML/JSON config with per-VLAN max_sessions, vlan_id; without this, the algorithm has no capacity targets
- [ ] **Per-user rate limiting attributes in auth reply** — return WISPr-Bandwidth-Max-Up/Down or vendor equivalent alongside VLAN assignment
- [ ] **Health snapshot cache** — background thread polls radacct every 30s, writes in-memory snapshot; hook reads snapshot; prevents auth latency under load
- [ ] **Structured JSON logging** — every assignment decision logged; essential for post-event debugging and validation
- [ ] **Graceful fallback (hash-based)** — if cache is stale or MySQL is down, hash username/MAC to a VLAN deterministically; never block authentication

### Add After Validation (v1.x)

Add once v1 is proven in a real event.

- [ ] **Bandwidth-aware selection** — upgrade algorithm to weight VLANs by actual throughput from radacct interim updates; trigger: session-count balancing still leaves some VLANs saturated
- [ ] **Alerting / threshold breach notifications** — log + optional webhook when VLAN exceeds 80% capacity; trigger: operators want proactive warnings
- [ ] **VLAN exclusion / maintenance mode** — mark a VLAN as out-of-rotation without restart; trigger: discovered need during first event
- [ ] **Sticky assignment for reconnects** — improve reconnect behavior using hash tiebreaker when VLANs are within threshold of each other; trigger: DHCP pool exhaustion observed due to client bouncing

### Future Consideration (v2+)

Defer until v1 is validated in production.

- [ ] **Emergency CoA rebalancing** — why defer: requires verifying NAS CoA support in venue hardware; high implementation complexity; v1's "assign smart on connect" approach may make CoA unnecessary if saturation is rare
- [ ] **Dry-run / simulation mode** — why defer: useful for testing but not required for correctness; add when operators start asking "what would happen if..."
- [ ] **Per-VLAN aggregate bandwidth enforcement** — why defer: requires network layer configuration beyond RADIUS; needs hardware-specific implementation per venue

---

## Feature Prioritization Matrix

| Feature | User Value | Implementation Cost | Priority |
|---------|------------|---------------------|----------|
| VLAN assignment at auth time (hook) | HIGH | MEDIUM | P1 |
| Session-count VLAN selection algorithm | HIGH | MEDIUM | P1 |
| Health snapshot cache | HIGH | MEDIUM | P1 |
| Configurable VLAN thresholds | HIGH | LOW | P1 |
| Per-user rate limiting | HIGH | MEDIUM | P1 |
| Graceful fallback (hash-based) | HIGH | LOW | P1 |
| Structured JSON logging | MEDIUM | LOW | P1 |
| Bandwidth-aware selection | HIGH | HIGH | P2 |
| Alerting on threshold breach | MEDIUM | LOW | P2 |
| VLAN exclusion / maintenance mode | MEDIUM | LOW | P2 |
| Sticky assignment for reconnects | MEDIUM | MEDIUM | P2 |
| Emergency CoA rebalancing | HIGH | HIGH | P3 |
| Dry-run / simulation mode | MEDIUM | LOW | P3 |
| Per-VLAN aggregate bandwidth enforcement | HIGH | HIGH | P3 |

**Priority key:**
- P1: Must have for launch — without these, system cannot perform its core function
- P2: Should have — add after v1 validated in first real event
- P3: Nice to have — defer until demonstrated need or until CoA/hardware support confirmed

---

## Competitor Feature Analysis

No direct open-source analogues were found for a purpose-built RADIUS VLAN rebalancer. The closest equivalents are:

| Feature | Aruba VLAN Pooling (commercial) | Cisco WLC VLAN Assignment | This System |
|---------|--------------------------------|---------------------------|-------------|
| VLAN selection algorithm | Hash (MAC-based, sticky) or Even (round-robin) | Round-robin by session count | Configurable: least-sessions with optional bandwidth weighting |
| Per-session stickiness | Yes — hash guarantees same VLAN on reconnect | Partial | Hash-based fallback on stale cache |
| Integration point | Controller firmware feature | Controller firmware feature | FreeRADIUS post-auth hook + MySQL |
| Bandwidth-aware balancing | No (session count only) | No (session count only) | Yes (v1.x, via radacct interim updates) |
| Emergency rebalancing / CoA | Yes (anchor AP migration) | Yes (CoA Disconnect) | Yes (v2, CoA Disconnect) |
| Configuration | Web UI / CLI on controller | WLC CLI / GUI | Config file (YAML/JSON) |
| daloRADIUS compatibility | N/A | N/A | Yes — writes only to shared MySQL tables |

**Key insight:** Commercial controller-based VLAN pooling uses MAC hash for stickiness and session count for distribution — not bandwidth. This system should use session count for v1 (matching commercial baseline) and bandwidth weighting as a differentiator in v1.x.

---

## Sources

- FreeRADIUS official docs — VLAN assignment via Tunnel attributes: https://www.freeradius.org/rfc/rfc4675.html
- FreeRADIUS CoA/Disconnect RFC 5176 support: https://www.freeradius.org/rfc/rfc5176.html and https://www.freeradius.org/documentation/freeradius-server/4.0.0/howto/protocols/radius/using_coa.html
- Cisco guide — Preventing RADIUS meltdowns at large scale (client exclusion, timeouts, avoid time-based accounting): https://www.cisco.com/c/en/us/support/docs/wireless-mobility/wireless-lan-wlan/118703-technote-wlc-00.html
- Aruba VLAN pooling hash vs round-robin community discussion: http://community.arubanetworks.com/t5/Wireless-Access/vlan-pooling-hash-vs-round-robin/td-p/65894
- Aruba VLAN pooling documentation (MAC hash stickiness): https://arubanetworking.hpe.com/techdocs/InstantWenger_Mobile/Advanced/Content/VLAN%20Pooling.htm
- FreeRADIUS hash-based VLAN distribution discussion (narkive): https://freeradius-users.freeradius.narkive.com/NcXCRnDP/hash-username-or-mac-address-to-assign-user-to-different-vlan
- FreeRADIUS radacct data usage and bandwidth reporting: https://wiki.freeradius.org/guide/Data-Usage-Reporting
- FreeRADIUS simultaneous session limit (Simultaneous-Use): https://wiki.freeradius.org/modules/Rlm_sqlcounter
- daloRADIUS MySQL schema and VLAN attributes: https://github.com/lirantal/daloradius
- Cisco CoA Disconnect for VLAN reassignment: https://www.cisco.com/c/en/us/support/docs/wireless-mobility/wireless-vlan/71683-dynamicvlan-config.html
- FreeRADIUS per-user rate limit via Cisco WLC: https://community.cisco.com/t5/network-access-control/freeradius-with-wlc-8-3-122-per-user-bandwidth-rate-limits/td-p/3839617
- Cisco large public WiFi design guide 2024: https://www.cisco.com/c/en/us/support/docs/wireless/catalyst-9800-series-wireless-controllers/222000-design-guide-cx-wireless-for-large-pub.html

---

*Feature research for: RADIUS VLAN rebalancing system (event WiFi, 10,000+ users, daloRADIUS/FreeRADIUS/MySQL)*
*Researched: 2026-02-24*
