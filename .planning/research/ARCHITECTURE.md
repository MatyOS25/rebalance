# Architecture Research

**Domain:** RADIUS VLAN rebalancing backend system
**Researched:** 2026-02-24
**Confidence:** MEDIUM — FreeRADIUS hook mechanisms and MySQL table interactions are well-documented; VLAN-balancing-specific architectures are absent from the literature (this is a custom problem domain, not a standardized product category)

## Standard Architecture

### System Overview

```
┌─────────────────────────────────────────────────────────────────────┐
│                    Network Access Layer                              │
│   ┌──────────────────────────────────────────────────────────┐      │
│   │  NAS / Access Points (WiFi Controllers, Switches)        │      │
│   │  Sends: Access-Request, Accounting-Request               │      │
│   └──────────────────────┬───────────────────────────────────┘      │
└──────────────────────────┼──────────────────────────────────────────┘
                           │ RADIUS protocol (UDP 1812/1813)
┌──────────────────────────▼──────────────────────────────────────────┐
│                    FreeRADIUS Server Process                         │
│                                                                      │
│  ┌──────────────────────────────────────────────────────────────┐   │
│  │ Virtual Server: sites-enabled/default                        │   │
│  │                                                              │   │
│  │  [1] authorize {}                                            │   │
│  │       └── rlm_python (vlan_balancer.py)                      │   │
│  │            └── Queries MySQL for active sessions per VLAN    │   │
│  │            └── Selects least-loaded VLAN meeting thresholds  │   │
│  │            └── Returns Tunnel-* attributes in reply          │   │
│  │                                                              │   │
│  │  [2] authenticate {}                                         │   │
│  │       └── rlm_sql (validates credentials via MySQL)          │   │
│  │                                                              │   │
│  │  [3] post-auth {}                                            │   │
│  │       └── rlm_sql (writes VLAN group to radusergroup)        │   │
│  │       └── rlm_python (confirms assignment, logs)             │   │
│  │                                                              │   │
│  │  [4] accounting {}                                           │   │
│  │       └── rlm_sql (writes session data to radacct)           │   │
│  └──────────────────────────────────────────────────────────────┘   │
└──────────────────────────┬──────────────────────────────────────────┘
                           │ Direct MySQL queries
┌──────────────────────────▼──────────────────────────────────────────┐
│                    MySQL Database (daloRADIUS schema)                │
│                                                                      │
│   ┌────────────┐  ┌────────────┐  ┌────────────┐  ┌────────────┐   │
│   │  radcheck  │  │  radreply  │  │radusergroup│  │  radacct   │   │
│   │ (auth creds│  │(user attrs)│  │(VLAN groups│  │(accounting │   │
│   │  & checks) │  │            │  │ per user)  │  │  sessions) │   │
│   └────────────┘  └────────────┘  └────────────┘  └────────────┘   │
│   ┌────────────────────┐  ┌──────────────────────────────────────┐  │
│   │   radgroupreply    │  │      vlan_state (custom table)       │  │
│   │ (VLAN Tunnel attrs │  │  (capacity, thresholds, current load)│  │
│   │  per VLAN group)   │  │                                      │  │
│   └────────────────────┘  └──────────────────────────────────────┘  │
└──────────────────────────┬──────────────────────────────────────────┘
                           │ READ (polling)
┌──────────────────────────▼──────────────────────────────────────────┐
│                    Monitoring Service (Python daemon)                │
│                                                                      │
│   ┌──────────────────────────────────────────────────────────────┐  │
│   │  Poll loop (e.g., every 30s)                                  │  │
│   │   - Query radacct for active sessions (acctstoptime IS NULL) │  │
│   │   - Aggregate session counts and bandwidth per VLAN group    │  │
│   │   - Detect threshold violations                              │  │
│   │   - Update vlan_state table (health snapshot)                │  │
│   │   - Trigger emergency rebalance if critical threshold hit    │  │
│   └──────────────────────────────────────────────────────────────┘  │
└─────────────────────────────────────────────────────────────────────┘
```

### Component Responsibilities

| Component | Responsibility | Typical Implementation |
|-----------|----------------|------------------------|
| FreeRADIUS virtual server | Receives RADIUS packets, orchestrates module pipeline | Config files in /etc/freeradius/3.0/sites-enabled/ |
| rlm_python (vlan_balancer.py) | VLAN selection logic called in authorize stage; reads MySQL, picks VLAN, sets Tunnel attributes | Python script loaded by FreeRADIUS at startup |
| rlm_sql | Credential lookup (radcheck/radreply), group assignment write (radusergroup), accounting write (radacct) | FreeRADIUS built-in module with MySQL driver |
| MySQL (daloRADIUS schema) | Single source of truth for users, credentials, VLAN group membership, session accounting | Existing daloRADIUS database — no schema replacement |
| vlan_state table (custom) | Pre-computed VLAN health snapshot: session count, bandwidth estimate, thresholds, locked flag | New table, written by monitoring service, read by rlm_python |
| Monitoring service (daemon) | Polls radacct, computes per-VLAN load, updates vlan_state, triggers emergency rebalance | Python daemon (systemd service), runs independently of FreeRADIUS |
| Config file | VLAN definitions, capacity limits, bandwidth thresholds, rebalance aggressiveness | YAML/TOML file; read by both rlm_python hook and monitoring service |

## Recommended Project Structure

```
rebalance/
├── freeradius/
│   ├── vlan_balancer.py        # rlm_python module: authorize hook, VLAN selection
│   └── radius_attrs.py         # RADIUS attribute constants (Tunnel-Type etc.)
├── monitor/
│   ├── monitor.py              # Entry point: polling loop daemon
│   ├── vlan_health.py          # Compute per-VLAN load from radacct
│   ├── rebalancer.py           # Emergency rebalance logic (radusergroup updates)
│   └── alert.py                # Alerting/logging when thresholds crossed
├── db/
│   ├── schema.sql              # vlan_state table DDL (additive, non-destructive)
│   ├── queries.py              # All SQL queries centralized (no scattered raw SQL)
│   └── connection.py           # MySQL connection pool (shared by hook + monitor)
├── config/
│   └── config.yaml             # VLAN definitions, thresholds, DB credentials
├── tests/
│   ├── test_balancer.py        # Unit tests for VLAN selection algorithm
│   ├── test_vlan_health.py     # Unit tests for load computation
│   └── test_rebalancer.py      # Unit tests for emergency rebalance logic
└── scripts/
    ├── install.sh              # Symlink vlan_balancer.py into /etc/freeradius/
    └── setup_db.sh             # Run schema.sql against existing daloRADIUS MySQL
```

### Structure Rationale

- **freeradius/:** Isolates FreeRADIUS-specific code; vlan_balancer.py is the only file FreeRADIUS touches. Symlinked rather than copied so updates are immediate.
- **monitor/:** Monitoring daemon is an independent process; should fail gracefully without affecting RADIUS authentication.
- **db/:** Centralizing all SQL in one module prevents schema drift and makes testing easier. Connection pooling is critical — rlm_python is called per authentication request.
- **config/:** Single config file consumed by both components avoids duplication of VLAN definitions. Monitoring service reloads on SIGHUP so config changes don't require daemon restart.
- **tests/:** The balancing algorithm is business-critical logic; unit tests must not require a live MySQL connection (use fixtures/mocks).

## Architectural Patterns

### Pattern 1: Authorize-Stage VLAN Selection (Hook Pattern)

**What:** rlm_python is registered in the FreeRADIUS `authorize {}` section. On every Access-Request, FreeRADIUS calls `authorize()` in vlan_balancer.py. The function reads the pre-computed vlan_state table (fast, single-row-per-VLAN), selects the VLAN with lowest load that has not exceeded capacity, then returns Tunnel-Type/Tunnel-Medium-Type/Tunnel-Private-Group-Id attributes in the reply tuple.

**When to use:** This is the primary assignment path. Every new connection goes through here. The function must be fast (< 5ms target) since it blocks the RADIUS response.

**Trade-offs:** Fast reads from vlan_state (not live radacct), which means the state can be up to one polling interval stale. Acceptable because the monitoring service updates vlan_state frequently.

**Example:**
```python
# freeradius/vlan_balancer.py
import freeradius
from db.queries import get_vlan_state

def authorize(p):
    """Called by FreeRADIUS in the authorize section for every Access-Request."""
    vlan = select_least_loaded_vlan()  # reads vlan_state table
    if vlan is None:
        freeradius.log(freeradius.L_WARN, "No VLAN available, rejecting")
        return freeradius.RLM_MODULE_REJECT

    reply = (
        ("Tunnel-Type",             "VLAN"),        # value 13
        ("Tunnel-Medium-Type",      "IEEE-802"),     # value 6
        ("Tunnel-Private-Group-Id", str(vlan.id)),
    )
    return (freeradius.RLM_MODULE_UPDATED, reply, ())

def instantiate(p):
    """Called once at FreeRADIUS startup — initialize DB connection pool here."""
    init_connection_pool()
    return freeradius.RLM_MODULE_OK
```

### Pattern 2: Monitoring Service Polling Loop

**What:** An independent Python daemon polls MySQL every N seconds (configurable, default 30s). It queries radacct for active sessions (acctstoptime IS NULL), groups them by VLAN (via radusergroup join), aggregates session count and estimated bandwidth, then writes the result to the vlan_state table. The authorize hook reads this pre-computed snapshot instead of doing live aggregation per authentication request.

**When to use:** Always running as a systemd service. The polling interval is the primary knob for balancing freshness vs. database load.

**Trade-offs:** Decouples expensive aggregation from the per-request RADIUS path. The downside is that vlan_state is always slightly stale (by at most one polling interval). At 30s intervals this is acceptable for a VLAN that takes seconds to saturate at 10,000-user events.

**Example:**
```python
# monitor/vlan_health.py
def compute_vlan_load(conn, config) -> list[VlanLoad]:
    """Query radacct and aggregate active sessions per VLAN group."""
    rows = conn.execute("""
        SELECT rug.groupname, COUNT(*) as session_count
        FROM radacct ra
        JOIN radusergroup rug ON ra.username = rug.username
        WHERE ra.acctstoptime IS NULL
        GROUP BY rug.groupname
    """)
    return [VlanLoad(vlan_id=r.groupname, sessions=r.session_count) for r in rows]

def update_vlan_state(conn, loads: list[VlanLoad]):
    """Write computed load snapshot to vlan_state table."""
    for load in loads:
        conn.execute("""
            INSERT INTO vlan_state (vlan_group, session_count, updated_at)
            VALUES (%s, %s, NOW())
            ON DUPLICATE KEY UPDATE session_count=%s, updated_at=NOW()
        """, (load.vlan_id, load.sessions, load.sessions))
```

### Pattern 3: Emergency Rebalance via radusergroup Update

**What:** When the monitoring service detects a VLAN is critically overloaded (above the critical threshold in config), it updates radusergroup rows for a subset of users on that VLAN, moving them to less-loaded VLANs. This does NOT disconnect existing sessions — changes only take effect on the user's next re-authentication (or CoA/Disconnect if NAS supports RFC 5176).

**When to use:** Only in emergency scenarios. Moving live users to a new VLAN is disruptive. This is the last-resort path, not the primary assignment mechanism.

**Trade-offs:** Low disruption (users finish their current session normally), but slow convergence (may take minutes until users re-auth). If immediate effect is required and the NAS supports RFC 5176, a CoA-Request (code 43) or Disconnect-Request (code 40) can force re-authentication. Implementing CoA is optional and requires NAS support — flag as Phase 2 or later.

## Data Flow

### Authentication Request Flow (Primary Path)

```
User connects to WiFi
    ↓
NAS sends Access-Request to FreeRADIUS (UDP 1812)
    ↓
[authorize section]
    ├─ rlm_python.authorize() called
    │   ├─ Reads vlan_state table (fast, pre-computed)
    │   ├─ Selects VLAN with lowest load under capacity limit
    │   └─ Sets Tunnel-Type, Tunnel-Medium-Type, Tunnel-Private-Group-Id in reply
    └─ rlm_sql checks radcheck (credential validation)
    ↓
[authenticate section]
    └─ rlm_sql validates password against radcheck
    ↓
[post-auth section]
    ├─ rlm_sql writes assigned VLAN group to radusergroup (for record-keeping)
    └─ Access-Accept returned to NAS with VLAN Tunnel attributes
    ↓
NAS assigns user to specified VLAN
    ↓
[accounting — async, separate packet]
    └─ rlm_sql writes session start to radacct (acctstoptime = NULL)
```

### Monitoring Service Flow (Background Loop)

```
systemd starts monitor.py daemon
    ↓
Poll loop (every N seconds):
    ├─ SELECT from radacct WHERE acctstoptime IS NULL (active sessions)
    ├─ JOIN radusergroup to map users to VLAN groups
    ├─ Aggregate: session count + bandwidth estimates per VLAN
    ├─ Compare against thresholds in config.yaml
    ├─ UPSERT vlan_state table with fresh snapshot
    └─ If critical threshold exceeded:
          ├─ Log alert (file + stderr)
          ├─ Select users to move (least-recently-connected first)
          └─ UPDATE radusergroup for selected users → new VLAN group
```

### Key Data Flows

1. **VLAN assignment at connect:** Access-Request → authorize hook reads vlan_state → Tunnel attributes in Access-Accept → NAS puts user on VLAN.
2. **State freshness loop:** radacct (live sessions) → monitoring service aggregation → vlan_state (snapshot) → authorize hook reads next polling cycle.
3. **Emergency rebalance:** monitoring detects overload → updates radusergroup → next user re-auth picks up new VLAN group.
4. **Accounting close:** NAS sends Accounting-Stop → rlm_sql sets acctstoptime in radacct → monitoring service stops counting that session.

## Scaling Considerations

| Scale | Architecture Adjustments |
|-------|--------------------------|
| 0–1,000 users | Single MySQL instance, polling interval 60s, no connection pooling required |
| 1,000–10,000 users | Polling interval reduced to 15–30s; MySQL connection pool essential; vlan_state table indexed on vlan_group; consider read replica for monitoring queries |
| 10,000+ users (event peak) | Polling interval 10–15s; radacct query must use indexes on acctstoptime and username; vlan_state read must complete in < 2ms; monitoring queries routed to MySQL read replica if available |

### Scaling Priorities

1. **First bottleneck:** The authorize hook query against vlan_state is per-authentication. At 10,000 users hitting the network simultaneously, this can be hundreds of queries per second. The vlan_state table must be tiny (16 rows for 16 VLANs) with a primary key index — reads should be microseconds.
2. **Second bottleneck:** The monitoring service aggregation query on radacct (potentially millions of rows at large events) must have `acctstoptime` indexed. Stale sessions (acctstoptime IS NULL but NAS already dropped the user) inflate counts — implement a staleness cutoff (e.g., sessions with no acctupdate in 15+ minutes are treated as closed).

## Anti-Patterns

### Anti-Pattern 1: Live Aggregation in the Authorize Hook

**What people do:** Query radacct directly in the rlm_python authorize function to get real-time session counts before assigning a VLAN.

**Why it's wrong:** At 10,000 simultaneous connections, the authorize hook is called hundreds of times per second. A GROUP BY aggregation on a large radacct table inside a synchronous RADIUS response path will cause authentication latency to spike, timeouts, and NAS reconnect storms that make the problem worse.

**Do this instead:** Pre-compute the aggregation in the monitoring service and write to vlan_state. The authorize hook reads a single row per VLAN from a small, indexed table — effectively O(1).

### Anti-Pattern 2: Aggressive Live Rebalancing

**What people do:** When a VLAN exceeds its threshold, immediately update radusergroup for all users on that VLAN and send CoA/Disconnect to force re-authentication.

**Why it's wrong:** Mass re-authentication at a 10,000-user event causes a thundering herd: all displaced users hit FreeRADIUS simultaneously, saturating the new VLANs and potentially triggering the same condition there. Network disruption is also immediately visible to end users.

**Do this instead:** Rebalance gradually (move 10–20% of excess sessions at a time) and only use CoA/Disconnect if the NAS supports it and the situation is truly critical. The primary defense is getting new connections onto the right VLAN at connect time via the authorize hook.

### Anti-Pattern 3: Modifying daloRADIUS Core Tables Destructively

**What people do:** Drop or alter radcheck, radreply, radgroupreply, or radusergroup tables to add custom columns.

**Why it's wrong:** daloRADIUS manages these tables via its UI. Schema changes break daloRADIUS upgrades and can cause the UI to malfunction. The entire system was designed around not touching the existing infrastructure.

**Do this instead:** Add only net-new tables (vlan_state, optionally vlan_rebalance_log). Read existing tables without altering them. Write to radusergroup only in ways that daloRADIUS already supports (inserting/updating username-to-groupname rows).

### Anti-Pattern 4: Putting Business Logic in FreeRADIUS unlang

**What people do:** Write the VLAN selection algorithm directly as unlang (FreeRADIUS policy language) if/else chains in the site configuration file.

**Why it's wrong:** Unlang has no loops, no math, and no external query capability. VLAN balancing logic (sort VLANs by load, apply thresholds, handle edge cases) is impossible to express cleanly in unlang. Maintenance becomes impossible.

**Do this instead:** Use rlm_python for all balancing logic. unlang in the site config should only call the python module by name. Keep the site config minimal.

## Integration Points

### External Services

| Service | Integration Pattern | Notes |
|---------|---------------------|-------|
| FreeRADIUS | rlm_python module loaded at server startup; `vlan_balancer.py` symlinked into freeradius mods-config | Module must call `instantiate()` to init DB pool; FreeRADIUS owns the process lifecycle |
| MySQL (daloRADIUS) | Direct TCP connection using mysql-connector-python or PyMySQL with a connection pool | Connection pool size should match FreeRADIUS worker threads (default 16); pool init in `instantiate()` |
| systemd | Monitoring daemon managed as a systemd service unit | SIGHUP triggers config reload without restart; use Type=simple with Restart=always |
| NAS / Access Points | Read-only: NAS sends RADIUS packets, receives attributes. Optional write: CoA/Disconnect via radclient or RFC 5176 client | CoA requires NAS support; treat as optional enhancement |

### Internal Boundaries

| Boundary | Communication | Notes |
|----------|---------------|-------|
| vlan_balancer.py (hook) ↔ MySQL | Direct SQL read of vlan_state table only | The hook must NEVER write to radacct or perform heavy joins; reads only |
| monitoring service ↔ MySQL | Read radacct + radusergroup; write vlan_state; write radusergroup (emergency only) | All writes should use transactions; connection pool separate from the hook's pool |
| vlan_balancer.py ↔ monitoring service | Indirect: shared vlan_state table in MySQL | No direct IPC; the table is the message-passing channel between the two processes |
| config.yaml ↔ both components | File read at startup; monitoring service reloads on SIGHUP | Both components must read from the same file path; do not duplicate VLAN definitions |

## Build Order Implications

The architecture has a clear dependency chain that dictates build order:

1. **Database schema first** — vlan_state table must exist before either the hook or monitor can run. Schema migration must be non-destructive (additive only).
2. **Config file + VLAN definitions second** — both components depend on this; implement config loading and validation before anything else.
3. **Monitoring service third** — produces vlan_state data that the hook depends on. Build and test in isolation against MySQL before touching FreeRADIUS.
4. **FreeRADIUS hook fourth** — depends on vlan_state being populated by the monitor. Testing requires FreeRADIUS to be running; integration tests use radtest CLI.
5. **Emergency rebalancer last** — depends on monitoring service being stable and the hook being proven correct. This is the highest-risk component (it modifies live user assignments).

## Sources

- FreeRADIUS SQL Module documentation: [https://wiki.freeradius.org/modules/Rlm_sql](https://wiki.freeradius.org/modules/Rlm_sql) — MEDIUM confidence (official wiki, stable)
- FreeRADIUS virtual server sections: [https://wiki.freeradius.org/config/Virtual-server](https://wiki.freeradius.org/config/Virtual-server) — MEDIUM confidence (official wiki)
- rlm_python module: [https://wiki.freeradius.org/modules/Rlm_python](https://wiki.freeradius.org/modules/Rlm_python) — MEDIUM confidence (official wiki)
- FreeRADIUS SQL module (v4): [https://www.freeradius.org/documentation/freeradius-server/4.0.0/howto/modules/sql/index.html](https://www.freeradius.org/documentation/freeradius-server/4.0.0/howto/modules/sql/index.html) — HIGH confidence (official docs)
- Dynamic VLAN assignment with FreeRADIUS (2024 example): [https://ridgeline.pl/2024/10/08/dynamic-vlan-assignment-with-extremecloudiq-and-freeradius/](https://ridgeline.pl/2024/10/08/dynamic-vlan-assignment-with-extremecloudiq-and-freeradius/) — LOW confidence (third-party blog, verified against official docs)
- RFC 5176 — CoA/Disconnect extensions: [https://www.freeradius.org/rfc/rfc5176.html](https://www.freeradius.org/rfc/rfc5176.html) — HIGH confidence (RFC)
- radacct active session query patterns: [https://aacable.wordpress.com/2017/11/01/mikrotik-with-freeradiusmysql-dealing-with-stale-sessions-in-fr-part-5/](https://aacable.wordpress.com/2017/11/01/mikrotik-with-freeradiusmysql-dealing-with-stale-sessions-in-fr-part-5/) — LOW confidence (community blog)
- FreeRADIUS user group management: [https://systemzone.net/freeradius-user-group-management-with-mysql/](https://systemzone.net/freeradius-user-group-management-with-mysql/) — LOW confidence (third-party tutorial, cross-verified with official SQL module docs)

---
*Architecture research for: RADIUS VLAN rebalancing backend (daloRADIUS/FreeRADIUS/MySQL)*
*Researched: 2026-02-24*
