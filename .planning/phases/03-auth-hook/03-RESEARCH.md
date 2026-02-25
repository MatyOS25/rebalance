# Phase 3: Auth Hook - Research

**Researched:** 2026-02-25
**Domain:** FreeRADIUS rlm_python hook, VLAN selection algorithm, rate-limit RADIUS attributes, in-memory snapshot cache, hash-based fallback, atomic MySQL race prevention
**Confidence:** MEDIUM (rlm_python API verified from official docs and community; GIL serialization behavior from mailing list 2015 — still applies to FR 3.x; FreeRADIUS 3.x vs 4.x API difference is a known open question)

---

<phase_requirements>
## Phase Requirements

| ID | Description | Research Support |
|----|-------------|-----------------|
| HOOK-01 | FreeRADIUS post-auth hook assigns user to least-loaded VLAN in <100ms under load | rlm_python loaded once at startup — no process fork overhead; GIL serializes Python calls (see Pitfall 1); vlan_state read is a single-row index scan (sub-ms); pool_timeout=5.0 ensures fast failure on exhaustion |
| HOOK-02 | Hook writes Tunnel-Type, Tunnel-Medium-Type, Tunnel-Private-Group-ID to radreply | rlm_python return 3-tuple: `(RLM_MODULE_UPDATED, reply_attrs, config_attrs)`; verified attribute names and values (Tunnel-Type=13, Tunnel-Medium-Type=6, Tunnel-Private-Group-Id=str(vlan_id)) |
| HOOK-03 | VLAN selection considers both session count AND bandwidth usage per VLAN | vlan_state already has `current_users`, `max_users`, `bandwidth_pct`, `is_active`; selection reads pre-computed snapshot; weighted score formula using normalized session_pct + bandwidth_pct |
| HOOK-04 | Health snapshot cache provides sub-millisecond reads for auth hook decisions | Module-level Python dict (e.g., `_vlan_cache: dict`) refreshed from vlan_state every N seconds via background thread OR refreshed on each auth call with TTL guard; GIL serialization makes module-level dict safe |
| HOOK-05 | Hash-based deterministic fallback when cache is stale or MySQL is unavailable | `hashlib.md5(username.encode()).hexdigest()` → modulo len(active_vlans) → deterministic stable VLAN; never returns None, never blocks auth |
| HOOK-06 | Atomic MySQL UPDATE prevents race conditions on concurrent auth | `UPDATE rebalancer.vlan_state SET current_users = current_users + 1 WHERE vlan_id = :vlan_id AND current_users < max_users` — returns rowcount; if 0 rows affected, VLAN is at capacity, pick next candidate |
| RATE-01 | Per-user download/upload rate limits in RADIUS reply (Mikrotik-Rate-Limit, WISPr-Bandwidth, or Cisco-AVPair) | Mikrotik-Rate-Limit = vendor 14988 attr 8 type string, format "Xk/Yk" (down/up); WISPr-Bandwidth-Max-Down/Up = vendor 14122; both returned in reply 3-tuple; requires vendor dictionary in FreeRADIUS |
| RATE-02 | Rate limit profiles configurable per-VLAN or per-user-group in config file | VLANConfig model needs `rate_limit_down_kbps` and `rate_limit_up_kbps` fields; hook reads from config dict keyed by vlan_id; format "Xk/Yk" for Mikrotik-Rate-Limit |
</phase_requirements>

---

## Summary

Phase 3 is the core deliverable of the entire system: the FreeRADIUS authentication hook that assigns each authenticating user to the least-loaded VLAN and returns RADIUS reply attributes in under 100ms. The hook runs as an `rlm_python` module loaded into the FreeRADIUS process at startup — no process fork per request, shared Python interpreter, module-level globals are safe to use as cache.

The critical architecture insight from prior research (STATE.md, ARCHITECTURE.md) is confirmed: the hook reads `rebalancer.vlan_state` (the pre-computed snapshot written by the Phase 2 monitoring daemon), not live `radacct` data. This keeps auth latency sub-10ms even at 10K concurrent sessions. The Phase 2 daemon does all the heavy aggregation on a 30-second cycle; the hook benefits from it.

The main challenges in Phase 3 are: (1) the rlm_python API is **version-specific** — FreeRADIUS 3.x uses `radiusd.RLM_MODULE_*` constants and a 3-tuple return format, while FreeRADIUS 4.x (alpha) uses a different attribute access API (`p.reply['attr'].value`); the target server version is unconfirmed and is a blocker; (2) the hash-based fallback (HOOK-05) must be designed carefully to always succeed even when the config list is empty; (3) the atomic `UPDATE WHERE current_users < max_users` pattern (HOOK-06) requires the hook to have write access to `rebalancer.vlan_state`, which the `radius` MySQL user already has (granted in Phase 1 DDL).

**Primary recommendation:** Implement the hook as `src/hook/vlan_balancer.py` with a module-level in-memory cache (plain Python dict, TTL-guarded) refreshed from vlan_state. Use the rlm_python 3-tuple return to inject Tunnel attributes and rate-limit attributes. Implement hash-based fallback against the static config VLANs list (never requires DB). Use atomic UPDATE for race prevention, with fallback to next candidate on 0 rowcount.

---

## Standard Stack

### Core

| Library | Version | Purpose | Why Standard |
|---------|---------|---------|--------------|
| `radiusd` (built-in) | FreeRADIUS 3.x module | rlm_python API: RLM_MODULE_* constants, freeradius.log(), freeradius.config | Provided by FreeRADIUS at runtime; not a PyPI package; imported as `import radiusd` in FR 3.x or `import freeradius` in FR 4.x |
| SQLAlchemy | `>=2.0` (already in project) | Read vlan_state, atomic UPDATE counter | Already in pyproject.toml; reuse `create_db_engine()` and `get_connection()` from Phase 1 |
| PyMySQL | `>=1.1` (already in project) | MySQL driver for SQLAlchemy | Already in pyproject.toml |
| structlog | `>=25.0` (already in project) | Structured JSON logging of every assignment decision | Already configured; FOUN-03 requires structured assignment log |
| `hashlib` (stdlib) | Python 3.11 stdlib | Hash-based deterministic VLAN fallback | No install required; `hashlib.md5(username.encode()).hexdigest()` → stable int → VLAN index |
| `threading` (stdlib) | Python 3.11 stdlib | `threading.Lock` for cache refresh safety (if background thread used) | No install required; GIL alone is sufficient for simple dict reads but explicit lock is safer for cache swap |
| `time` (stdlib) | Python 3.11 stdlib | TTL guard for cache refresh: `time.monotonic()` | No install required |

### Supporting

| Library | Version | Purpose | When to Use |
|---------|---------|---------|-------------|
| `pydantic` (already in project) | `>=2.0` | VLANConfig model extension for rate_limit fields | Already in pyproject.toml; add rate limit fields to VLANConfig |

### Alternatives Considered

| Instead of | Could Use | Tradeoff |
|------------|-----------|----------|
| Module-level dict cache | `rlm_cache` (FreeRADIUS built-in) | rlm_cache is a FreeRADIUS module; configuring it for vlan_state requires unlang policy; Python dict in module-level is simpler and avoids adding another FreeRADIUS module dependency |
| Atomic UPDATE WHERE | Advisory lock `GET_LOCK()` | Advisory locks add round-trip latency; conditional UPDATE is a single statement and naturally atomic in InnoDB; simpler |
| hashlib.md5 for fallback | hashlib.sha256 | Same semantics; md5 is faster and collision resistance is not a security requirement here (just stable distribution) |

**Installation:**
```bash
# No new pip packages needed — all dependencies already in pyproject.toml
# Only new additions to VLANConfig model (pydantic, already installed)
```

---

## Architecture Patterns

### Recommended Project Structure

Phase 3 adds one new module:

```
src/
├── config/         # (existing) load_config()
├── db/             # (existing) engine, queries, schema
├── logging_setup/  # (existing) configure_logging()
├── models/         # (existing) AppConfig, VLANConfig — extend for rate limits
├── monitor/        # (existing) daemon.py, poller.py
└── hook/           # NEW
    ├── __init__.py
    └── vlan_balancer.py  # rlm_python module: instantiate(), post_auth(), fallback logic

freeradius/                      # NEW — FreeRADIUS configuration files
├── sites-available/
│   └── rebalancer               # Virtual server or post-auth section addition
├── mods-available/
│   └── python-rebalancer        # rlm_python module config pointing to vlan_balancer
└── mods-config/
    └── python-rebalancer/       # Symlink target for hook module

scripts/
└── install.sh                   # NEW — symlinks freeradius/ configs into /etc/freeradius/3.0/
```

### Pattern 1: rlm_python Module Structure (FreeRADIUS 3.x)

**What:** FreeRADIUS calls named Python functions per processing section. `instantiate()` runs once at server startup (init DB engine, load config, pre-warm cache). `post_auth()` runs after authentication succeeds — this is where VLAN assignment is most reliable (credentials already validated). Returns a 3-tuple: `(status_code, reply_tuple, config_tuple)`.

**Why post_auth over authorize:** The authorize stage runs before credential validation. A user who fails authentication would still trigger a VLAN slot increment. The post_auth stage only fires on successful authentication, so VLAN assignment and slot increment are correct. This is the standard pattern for VLAN assignment.

**FR 3.x API (confirmed target):**
```python
# src/hook/vlan_balancer.py
# Import: 'radiusd' in FreeRADIUS 3.x; 'freeradius' in FR 4.x (see Open Questions)
import radiusd   # provided by FreeRADIUS at runtime, not from PyPI

def instantiate(p):
    """Called once at FreeRADIUS startup. Init DB engine + pre-warm cache."""
    _init_engine()   # create SQLAlchemy engine from config
    _refresh_cache() # load vlan_state into _vlan_cache dict
    return radiusd.RLM_MODULE_OK

def post_auth(p):
    """Called after each successful authentication.
    Returns Tunnel attributes and rate limit attributes in reply tuple.
    """
    username = p[0][1] if p else "unknown"  # p is tuple of (attr_name, attr_value) pairs

    vlan = _select_vlan(username)  # reads cache, falls back to hash if needed
    if vlan is None:
        radiusd.log(radiusd.L_WARN, f"vlan_balancer: no VLAN available for {username}")
        return radiusd.RLM_MODULE_OK  # no VLAN to assign; don't reject auth

    reply = (
        ("Tunnel-Type",             "13"),   # VLAN
        ("Tunnel-Medium-Type",      "6"),    # IEEE-802
        ("Tunnel-Private-Group-Id", str(vlan["vlan_id"])),
        ("Mikrotik-Rate-Limit",     vlan["rate_limit"]),  # "Xk/Yk" format
    )
    return (radiusd.RLM_MODULE_UPDATED, reply, ())

def detach(p):
    """Called on FreeRADIUS shutdown. Dispose engine."""
    _engine.dispose()
    return radiusd.RLM_MODULE_OK
```

**Source:** [FreeRADIUS wiki rlm_python](https://wiki.freeradius.org/modules/Rlm_python), [FreeRADIUS mailing list VLAN example](https://lists.freeradius.org/pipermail/freeradius-users/2015-March/076392.html)

### Pattern 2: Module-Level In-Memory Cache (HOOK-04)

**What:** A module-level dict `_vlan_cache` holds the last-read vlan_state rows, keyed by `vlan_id`. A module-level `_cache_refreshed_at` float (from `time.monotonic()`) tracks freshness. On every `post_auth()` call, if `time.monotonic() - _cache_refreshed_at > CACHE_TTL_SECONDS`, the cache is refreshed from vlan_state. This gives sub-millisecond reads for the 99.9% case where the cache is fresh.

**Why safe with GIL:** rlm_python in FreeRADIUS 3.x serializes Python execution via the GIL (confirmed: 2015 mailing list, consistent with CPython threading model). Module-level dicts are safe to read/write without an explicit lock. However, using a `threading.Lock` for cache swap makes intent clear and is future-safe.

```python
import time
import threading

_vlan_cache: dict = {}         # {vlan_id: {vlan_id, current_users, max_users, bandwidth_pct, ...}}
_cache_refreshed_at: float = 0.0
_cache_lock = threading.Lock()
CACHE_TTL_SECONDS = 5          # re-read DB if cache older than 5s; configurable

def _refresh_cache_if_needed():
    """Refresh _vlan_cache from rebalancer.vlan_state if TTL expired."""
    global _cache_refreshed_at
    now = time.monotonic()
    if now - _cache_refreshed_at < CACHE_TTL_SECONDS:
        return  # cache fresh — no DB query
    rows = _read_vlan_state()   # single SELECT on small table (16 rows typical)
    with _cache_lock:
        _vlan_cache.clear()
        for row in rows:
            _vlan_cache[row["vlan_id"]] = row
        _cache_refreshed_at = time.monotonic()
```

**Confidence:** HIGH — module-level globals in rlm_python are shared across auth calls (confirmed by GIL serialization evidence). Pattern verified with threading.local() mention in official docs.

### Pattern 3: VLAN Selection Algorithm (HOOK-03)

**What:** Read active VLANs from cache, compute a composite load score, pick the VLAN with lowest score below capacity. Score formula: `score = (current_users / max_users) * W_SESSION + (bandwidth_pct / 100) * W_BANDWIDTH` where `W_SESSION + W_BANDWIDTH = 1.0`. Default: W_SESSION=0.5, W_BANDWIDTH=0.5 (equal weight). Tiebreak by `priority` field (lower = preferred).

```python
W_SESSION = 0.5
W_BANDWIDTH = 0.5
CAPACITY_THRESHOLD = 0.95  # reject VLANs at >= 95% capacity

def _select_vlan(username: str) -> dict | None:
    """Select least-loaded VLAN. Returns None only if all VLANs are at capacity."""
    _refresh_cache_if_needed()

    candidates = [
        v for v in _vlan_cache.values()
        if v["is_active"]
        and (v["current_users"] / v["max_users"]) < CAPACITY_THRESHOLD
    ]

    if not candidates:
        return None  # all VLANs at capacity or inactive — hash fallback

    def score(v):
        session_pct = v["current_users"] / v["max_users"] if v["max_users"] > 0 else 1.0
        bw_pct = v["bandwidth_pct"] / 100.0
        return W_SESSION * session_pct + W_BANDWIDTH * bw_pct, v["priority"]

    return min(candidates, key=score)
```

### Pattern 4: Hash-Based Deterministic Fallback (HOOK-05)

**What:** When the DB is unreachable (cache empty and DB call fails), fall back to a stable VLAN assignment based on `hashlib.md5(username)`. Use the static VLAN list from the Python module's config (loaded from vlans.toml at `instantiate()` time — no DB dependency). This ensures authentication always succeeds.

**Critical design constraint:** The fallback must use data that was loaded at `instantiate()` time, not from the cache (which may be empty). Keep a module-level `_config_vlans` list populated from `load_config()` in `instantiate()`.

```python
import hashlib

_config_vlans: list = []  # populated in instantiate() from load_config()

def _hash_fallback_vlan(username: str) -> dict | None:
    """Deterministic VLAN assignment from username hash when DB unavailable."""
    active = [v for v in _config_vlans if v.active]
    if not active:
        return None  # no active VLANs configured at all — rare edge case

    h = int(hashlib.md5(username.encode("utf-8")).hexdigest(), 16)
    vlan = active[h % len(active)]
    return {"vlan_id": vlan.vlan_id, "rate_limit": _rate_limit_str(vlan)}
```

**Confidence:** HIGH — hashlib.md5 is stable stdlib; modulo len is a well-known consistent hashing approximation; acceptable for fallback (no distribution perfection required).

### Pattern 5: Atomic Race Prevention (HOOK-06)

**What:** After selecting a VLAN, atomically increment `current_users` only if the VLAN is still under capacity. If the UPDATE affects 0 rows (another concurrent auth already filled it), pick the next-best candidate and retry. This prevents two simultaneous authentications both reading "VLAN has 2499/2500" and both assigning — which would push it to 2501.

**Note on GIL vs. atomic UPDATE:** GIL serializes Python execution within one FreeRADIUS process, but multiple FreeRADIUS worker threads (each holding the GIL in turn) can all read the cache and decide on the same VLAN before any of them execute the UPDATE. The atomic UPDATE at the MySQL level is the correct defense — GIL is not sufficient.

```python
CLAIM_SLOT_SQL = text("""
    UPDATE rebalancer.vlan_state
    SET current_users = current_users + 1
    WHERE vlan_id = :vlan_id
      AND is_active = 1
      AND current_users < max_users
""")

def _claim_vlan_slot(vlan_id: int) -> bool:
    """Atomically claim a slot on the VLAN. Returns True if slot claimed."""
    conn = get_connection(_engine)
    if conn is None:
        return False  # pool exhaustion — caller uses hash fallback
    try:
        with conn:
            result = conn.execute(CLAIM_SLOT_SQL, {"vlan_id": vlan_id})
            conn.commit()
            return result.rowcount == 1
    except Exception as exc:
        radiusd.log(radiusd.L_ERR, f"vlan_balancer: claim_slot error: {exc}")
        return False
```

**Usage:** If `_claim_vlan_slot()` returns False, re-run `_select_vlan()` excluding the failed VLAN (mark as temporarily excluded in a local set). Retry up to N times (default 3) before falling back to hash-based assignment.

### Pattern 6: Rate Limit Attributes (RATE-01, RATE-02)

**What:** The reply tuple returned by `post_auth()` includes vendor-specific rate limit attributes. Mikrotik-Rate-Limit is the primary target (most common for WiFi hotspot deployments with Mikrotik APs). The format is `"DownloadKbps/UploadKbps"` as a string.

**Attribute definitions (confirmed from FreeRADIUS dictionary):**
- `Mikrotik-Rate-Limit` — Vendor 14988, Attribute 8, type String, format: `"1024k/512k"` (down/up in kbps, or `"1M/512k"` in Mbps)
- `WISPr-Bandwidth-Max-Down` — Vendor 14122, type Integer, value in bps (not kbps)
- `WISPr-Bandwidth-Max-Up` — Vendor 14122, type Integer, value in bps

**VLANConfig model extension needed:**
```python
class VLANConfig(BaseModel):
    # ... existing fields ...
    rate_limit_down_kbps: int = 0   # 0 = no rate limit
    rate_limit_up_kbps: int = 0     # 0 = no rate limit

def _rate_limit_str(vlan: VLANConfig) -> str:
    """Format Mikrotik-Rate-Limit string from VLANConfig."""
    if vlan.rate_limit_down_kbps == 0 and vlan.rate_limit_up_kbps == 0:
        return ""  # no rate limit configured
    return f"{vlan.rate_limit_down_kbps}k/{vlan.rate_limit_up_kbps}k"
```

**vlans.toml extension:**
```toml
[[vlans]]
vlan_id = 10
name = "VLAN-Events-A"
max_sessions = 2500
max_bandwidth_mbps = 1000.0
warning_threshold_pct = 80
priority = 1
active = true
rate_limit_down_kbps = 20480   # 20 Mbps down
rate_limit_up_kbps = 10240     # 10 Mbps up
```

### Pattern 7: FreeRADIUS Configuration Files

**mods-available/python-rebalancer:**
```
python python-rebalancer {
    module = vlan_balancer
    python_path = /opt/radius-rebalancer/src/hook

    func_instantiate = instantiate
    func_post_auth   = post_auth
    func_detach      = detach

    config {
        config_dir = /etc/radius-rebalancer
    }
}
```

**sites-enabled/default (minimal addition to post-auth section):**
```
post-auth {
    # ... existing sql module call ...
    python-rebalancer   # add this line

    Post-Auth-Type REJECT {
        # handle rejections
    }
}
```

**install.sh (key steps):**
```bash
#!/bin/bash
FR_DIR=/etc/freeradius/3.0
PROJ_DIR=/opt/radius-rebalancer

# Symlink module config
ln -sf "$PROJ_DIR/freeradius/mods-available/python-rebalancer" \
       "$FR_DIR/mods-available/python-rebalancer"
ln -sf "$FR_DIR/mods-available/python-rebalancer" \
       "$FR_DIR/mods-enabled/python-rebalancer"

# Symlink hook Python script
mkdir -p "$FR_DIR/mods-config/python-rebalancer"
ln -sf "$PROJ_DIR/src/hook/vlan_balancer.py" \
       "$FR_DIR/mods-config/python-rebalancer/vlan_balancer.py"

systemctl restart freeradius
```

### Anti-Patterns to Avoid

- **Using rlm_exec instead of rlm_python:** Forks a new process per authentication. Causes server failure under event load. Categorically prohibited (from STATE.md decisions).
- **Querying radacct live in post_auth:** Aggregation on large table inside the auth response path. Under 10K concurrent sessions = 100s of queries/second on radacct. Always read the pre-computed vlan_state snapshot.
- **Calling load_config() on every auth request:** File I/O inside the hot path. Config is loaded once in `instantiate()` and stored in module-level variables.
- **Using `authorize` section instead of `post_auth`:** Authorize fires before credential validation. A failing auth would still trigger VLAN slot increment. Always hook into `post_auth`.
- **Rejecting authentication when no VLAN is available:** Must return `RLM_MODULE_OK` (not `RLM_MODULE_REJECT`) even if VLAN assignment fails — HOOK-05 requirement states "never blocks authentication."
- **Ignoring rowcount on atomic UPDATE:** If rowcount == 0 the VLAN is at capacity. Must retry with next candidate or fall back.

---

## Don't Hand-Roll

| Problem | Don't Build | Use Instead | Why |
|---------|-------------|-------------|-----|
| Per-thread DB connections | Custom ThreadLocal wrapper | SQLAlchemy QueuePool (already in `get_connection()`) | Already handles GIL interleaving, pool exhaustion, pre-ping, recycle |
| Hash-based distribution | Custom CRC or random-seed hash | `hashlib.md5` modulo len | Stable across Python versions, deterministic, already stdlib |
| Rate limit attribute encoding | Custom AVP serializer | Return string in Mikrotik-Rate-Limit format "Xk/Yk" — FreeRADIUS encodes the vendor attribute | FreeRADIUS handles AVP encoding from the reply tuple; only the value string needs formatting |
| FreeRADIUS module symlinks | Copying files to /etc/freeradius | Symlinks via install.sh | Symlinks make updates immediate (no re-copy on code change) |
| Concurrent auth counting | Application-level lock | InnoDB row-level locking via conditional UPDATE | Database-level atomicity is the only correct solution when FreeRADIUS has multiple worker threads |

**Key insight:** The rlm_python module's return 3-tuple handles all RADIUS packet encoding. The Python code only needs to produce the right attribute name strings and values — FreeRADIUS translates them to the wire format. Do not attempt to manually serialize RADIUS AVPs.

---

## Common Pitfalls

### Pitfall 1: rlm_python GIL Serialization Under Load (HOOK-01)

**What goes wrong:** Authentication throughput is far below expected. Under 20 concurrent radtest invocations, auth takes 5-6 req/s instead of 100+.

**Why it happens:** FreeRADIUS 3.x rlm_python serializes all Python calls through the GIL — effectively single-threaded. A module that does a live MySQL query (80ms) on every auth can only serve ~12 auths/second regardless of FreeRADIUS thread pool size. The 2015 mailing list measured 275 req/s for pure-Python (no I/O) and 5-6 req/s with 80ms DB queries.

**How to avoid:** Keep the hot path (post_auth) as fast as possible — read from the module-level in-memory cache (no DB query), only do DB work for the atomic UPDATE. The cache read is a Python dict lookup: sub-microsecond. The atomic UPDATE is the only DB round-trip on the critical path; target <5ms with pool_timeout=5.0 and indexed vlan_state table.

**Warning signs:** Authentication latency increases with concurrent load; `radmin` shows FreeRADIUS worker threads idle but auth rate is low.

**Confidence:** MEDIUM — 2015 data for FR 3.x; behavior in newer patch releases may differ slightly but GIL is inherent to CPython.

### Pitfall 2: Wrong FreeRADIUS Processing Section

**What goes wrong:** VLAN assignment works but users who fail authentication (wrong password) still get VLAN slot incremented, inflating `current_users` incorrectly.

**Why it happens:** Hook placed in `authorize` section fires before credential validation.

**How to avoid:** Use `post_auth` section exclusively. Post-auth only fires on successful Access-Accept. For EAP, if using WPA2-Enterprise, the `post_auth` of the *outer* virtual server (not inner-tunnel) must be where the hook is called (see Pitfall 3).

**Warning signs:** `current_users` in vlan_state grows faster than `session_count` from radacct.

### Pitfall 3: EAP Inner-Tunnel Attribute Loss (Pre-Phase 3 Blocker)

**What goes wrong:** VLAN attributes are set by the hook in post_auth but users always land on default VLAN with WPA2-Enterprise. radtest with PAP works fine.

**Why it happens:** EAP-PEAP/TTLS has an inner-tunnel virtual server. Attributes set in the inner-tunnel post-auth do NOT automatically propagate to the outer Access-Accept. The outer server must copy them via `update { &reply := &session-state }` or via the `use_tunneled_reply = yes` EAP config option.

**How to avoid:** Confirm authentication type with the operator before implementation. If MAC-based (non-EAP), hook in outer post_auth is sufficient. If WPA2-Enterprise: add `use_tunneled_reply = yes` to the EAP module config AND uncomment the outer session-state copy block in inner-tunnel post-auth.

**This is a confirmed pre-Phase 3 blocker** (documented in STATE.md): "Authentication type (WPA2-Personal vs WPA2-Enterprise/EAP) must be confirmed — EAP inner-tunnel requires different VLAN attribute placement."

**Warning signs:** `radiusd -X` shows Tunnel-Private-Group-Id in inner-tunnel post-auth reply but NOT in final Access-Accept.

### Pitfall 4: FreeRADIUS 3.x vs 4.x API Incompatibility

**What goes wrong:** `import radiusd` raises ImportError on the target server running FreeRADIUS 4.x. OR `p[0][1]` for accessing User-Name fails because 4.x uses `p.request['User-Name']`.

**Why it happens:** FreeRADIUS 4.x rewrote rlm_python with a new attribute access API (dictionary-style `p.reply['attr'].value`) vs 3.x tuple-style `p = ((attr, value), ...)`. The module import name also changes from `radiusd` to `freeradius`.

**How to avoid:** Confirm FreeRADIUS version on target server with `freeradius -v` or `radiusd -v` before implementing. This is a confirmed pre-Phase 3 blocker (STATE.md). Design the hook for 3.x (stable, widely deployed). If 4.x: update import and attribute access style.

**FR 3.x:** `import radiusd`, `p = ((attr, value), ...)`, return `(radiusd.RLM_MODULE_UPDATED, reply_tuple, ())`
**FR 4.x:** `import freeradius`, `p.request['User-Name']`, `p.reply['Tunnel-Type'].value = 13`

**Warning signs:** ImportError on `import radiusd`; `AttributeError: 'tuple' object has no attribute 'request'`.

### Pitfall 5: Module-Level Engine Not Initialized

**What goes wrong:** `post_auth()` crashes with `NameError: _engine is not defined` or `AttributeError: NoneType`.

**Why it happens:** The `instantiate()` function was not called (wrong FreeRADIUS module config), or `instantiate()` raised an exception that was swallowed.

**How to avoid:** Add a guard at the top of `post_auth()` and `_refresh_cache_if_needed()`: `if _engine is None: return _hash_fallback_only(username)`. `instantiate()` returning -1 causes FreeRADIUS to log an error and not load the module — log clearly.

**Warning signs:** `radiusd -X` shows rlm_python module loaded but every auth returns NOOP or crashes.

### Pitfall 6: Mikrotik-Rate-Limit Vendor Dictionary Not Loaded

**What goes wrong:** Returning `("Mikrotik-Rate-Limit", "1024k/512k")` in the reply tuple causes FreeRADIUS to log "Unknown attribute Mikrotik-Rate-Limit" and omit it from the Access-Accept.

**Why it happens:** FreeRADIUS must have the vendor dictionary loaded to know how to encode the vendor-specific attribute. The Mikrotik dictionary is in `/usr/share/freeradius/dictionary.mikrotik` (or in the FreeRADIUS package's share/ directory). It must be included via the main dictionary file.

**How to avoid:** Verify `/etc/freeradius/3.0/dictionary` includes `$INCLUDE dictionary.mikrotik`. If not, add it. Confirm with `grep -i mikrotik /etc/freeradius/3.0/dictionary`. Test with `radiusd -X` — missing vendor attributes cause "Unknown attribute" log lines.

**Warning signs:** `radiusd -X` shows "Unknown attribute Mikrotik-Rate-Limit"; Access-Accept does not contain rate limit attribute.

### Pitfall 7: Cache Staleness During High-Load Connect Storm

**What goes wrong:** All 10,000 users authenticate within 5 minutes of event start (connect storm). The hook reads cached `current_users` values that are up to `CACHE_TTL_SECONDS` stale. Multiple users get assigned to a VLAN that is already full per the live DB.

**Why it happens:** Cache-based reads trade freshness for speed. The atomic UPDATE (HOOK-06) is the defense against actual over-assignment — even if the cache says "room available," the UPDATE will fail if the live DB shows full.

**How to avoid:** The atomic UPDATE is the correct correctness mechanism. The cache only determines which VLAN to TRY first — the UPDATE determines if the slot is actually available. With retry logic (try up to 3 VLANs before hash fallback), the system converges correctly. Consider reducing CACHE_TTL_SECONDS to 2s during connect-storm detection.

---

## Code Examples

Verified patterns from official sources and project conventions:

### rlm_python Module Structure (FR 3.x)

```python
# Source: https://wiki.freeradius.org/modules/Rlm_python + project conventions
# src/hook/vlan_balancer.py

import time
import hashlib
import threading
import radiusd   # FreeRADIUS 3.x built-in module (NOT a PyPI package)

from src.config.loader import load_config
from src.db.engine import create_db_engine, get_connection
from sqlalchemy import text
import structlog

# --- Module-level state ---
_engine = None
_config_vlans: list = []   # VLANConfig list from load_config() — for hash fallback
_vlan_cache: dict = {}     # {vlan_id: row_dict} — refreshed from vlan_state
_cache_refreshed_at: float = 0.0
_cache_lock = threading.Lock()
CACHE_TTL_SECONDS = 5

log = structlog.get_logger(__name__)


def instantiate(p):
    """Called once at FreeRADIUS startup. Initialize engine and pre-warm cache."""
    global _engine, _config_vlans
    try:
        config = load_config()
        _config_vlans = config.vlans
        _engine = create_db_engine(config.database)
        _refresh_cache()
        radiusd.log(radiusd.L_INFO, "vlan_balancer: initialized successfully")
        return radiusd.RLM_MODULE_OK
    except Exception as exc:
        radiusd.log(radiusd.L_ERR, f"vlan_balancer: instantiate failed: {exc}")
        return -1  # causes FreeRADIUS to refuse to start with this module

def post_auth(p):
    """Called on every successful authentication."""
    # Extract User-Name from request tuple: p = (("User-Name","bob"), ("User-Password","..."), ...)
    attrs = dict(p) if p else {}
    username = attrs.get("User-Name", "unknown")

    vlan = _select_vlan_with_claim(username)
    if vlan is None:
        # No VLAN available — log and allow auth without assignment
        log.warning("hook.no_vlan_available", username=username)
        return radiusd.RLM_MODULE_OK

    rate_limit = vlan.get("rate_limit", "")
    reply = [
        ("Tunnel-Type",             "13"),
        ("Tunnel-Medium-Type",      "6"),
        ("Tunnel-Private-Group-Id", str(vlan["vlan_id"])),
    ]
    if rate_limit:
        reply.append(("Mikrotik-Rate-Limit", rate_limit))

    log.info(
        "hook.vlan_assigned",
        username=username,
        vlan_id=vlan["vlan_id"],
        source=vlan.get("source", "cache"),
        rate_limit=rate_limit,
    )
    return (radiusd.RLM_MODULE_UPDATED, tuple(reply), ())

def detach(p):
    global _engine
    if _engine:
        _engine.dispose()
    return radiusd.RLM_MODULE_OK
```

### Atomic Slot Claim with Retry

```python
# Source: Project design (HOOK-06) + InnoDB conditional UPDATE pattern

CLAIM_SLOT_SQL = text("""
    UPDATE rebalancer.vlan_state
    SET current_users = current_users + 1
    WHERE vlan_id = :vlan_id
      AND is_active = 1
      AND current_users < max_users
""")

def _select_vlan_with_claim(username: str, max_retries: int = 3) -> dict | None:
    """Select VLAN and claim slot atomically. Falls back to hash on exhaustion."""
    _refresh_cache_if_needed()

    excluded = set()
    for _ in range(max_retries):
        vlan = _pick_best_vlan(excluded)
        if vlan is None:
            break  # all VLANs at capacity per cache

        if _claim_slot(vlan["vlan_id"]):
            vlan["source"] = "cache"
            return vlan
        excluded.add(vlan["vlan_id"])

    # Fall back to hash-based deterministic assignment (no DB write on fallback)
    fallback = _hash_fallback(username)
    if fallback:
        fallback["source"] = "hash_fallback"
    return fallback
```

### Mikrotik-Rate-Limit format

```python
# Source: https://wiki.mikrotik.com/Manual:RADIUS_Client
# Format: "download/upload" in k (kbps) or M (Mbps)
# Examples: "1024k/512k", "20M/10M", "0/0" (unlimited)

def _rate_limit_str(down_kbps: int, up_kbps: int) -> str:
    if down_kbps == 0 and up_kbps == 0:
        return ""  # no rate limit
    return f"{down_kbps}k/{up_kbps}k"
```

### radtest verification command

```bash
# Source: FreeRADIUS documentation
# Test that Access-Accept contains VLAN attributes:
radtest username password localhost 0 testing123

# Expected Access-Accept output should contain:
#   Tunnel-Type:0 = VLAN
#   Tunnel-Medium-Type:0 = IEEE-802
#   Tunnel-Private-Group-Id:0 = "10"
#   Mikrotik-Rate-Limit = "20480k/10240k"

# Debug mode to trace hook execution:
# Stop freeradius service, then:
freeradius -X   # verbose debug shows every module call and return value
```

### FreeRADIUS mods-available/python-rebalancer

```
# /etc/freeradius/3.0/mods-available/python-rebalancer
# Source: FreeRADIUS wiki + project conventions

python python-rebalancer {
    module = vlan_balancer

    # python_path must include the project root so "from src.hook..." imports work
    python_path = /opt/radius-rebalancer

    func_instantiate = instantiate
    func_post_auth   = post_auth
    func_detach      = detach

    config {
        # Passed to the Python module as freeradius.config['config_dir']
        # Not currently used (load_config() uses default path)
        config_dir = /etc/radius-rebalancer
    }
}
```

---

## State of the Art

| Old Approach | Current Approach | When Changed | Impact |
|--------------|------------------|--------------|--------|
| rlm_exec shell script for VLAN hook | rlm_python (no fork per request) | FreeRADIUS 2.x era | Critical: exec forks per auth, causes server failure under load |
| Live radacct query in hook | Pre-computed vlan_state snapshot | FR 3.x era — pattern established by community | 1000x faster reads; decouples load computation from auth path |
| Static radreply/radgroupreply VLAN | Dynamic Python hook in post_auth | Project decision (Phase 3) | Enables real-time load balancing without changing static DB entries |
| FR 4.x rlm_python (new API) | FR 3.x rlm_python (tuple-based API) | FR 4.x in alpha since 2023 | FR 4.x rewrites attribute access; not stable for production; use 3.x |

**Deprecated/outdated:**
- `rlm_python` returning just status code (integer): Still works but loses ability to inject reply attributes. Must use 3-tuple `(status, reply, config)` to set Tunnel attributes.
- `Tunnel-Private-Group-Id` as integer vs string: Some documentation shows integer, some string. FreeRADIUS translates both; use `str(vlan_id)` to be safe across NAS vendor implementations.

---

## Open Questions

1. **FreeRADIUS version on target server**
   - What we know: FreeRADIUS 3.x uses `import radiusd` and tuple-based attribute access. FreeRADIUS 4.x uses `import freeradius` and dict-style `p.reply['attr'].value`. The two APIs are incompatible.
   - What's unclear: The target server's FreeRADIUS version is not confirmed (STATE.md blocker). `freeradius -v` on the target will reveal 3.x or 4.x.
   - Recommendation: Implement for 3.x (stable, widely deployed on Debian/Ubuntu LTS). If target is 4.x, the hook module needs to be adapted; the architecture is identical, only the rlm_python API calls change. Add version detection in `instantiate()` as a guard.

2. **Authentication type: MAC-based vs WPA2-Enterprise (EAP)**
   - What we know: EAP inner-tunnel requires different configuration (outer session-state copy). MAC-based or captive portal auth goes directly to post_auth in the outer/default virtual server.
   - What's unclear: The deployment auth type is unconfirmed (STATE.md blocker).
   - Recommendation: Implement for non-EAP first (simpler). Document the EAP inner-tunnel configuration as a separate documented step in 03-04 plan. The hook code itself does not change — only which virtual server's post_auth section includes the python module.

3. **python_path and virtualenv access from rlm_python**
   - What we know: `python_path` in mods-available/python sets `sys.path` for the module. The project uses a virtualenv at `/opt/radius-rebalancer/venv/`. rlm_python uses the system Python interpreter embedded in FreeRADIUS.
   - What's unclear: Whether FreeRADIUS's embedded Python interpreter can use the project's virtualenv packages (SQLAlchemy, structlog, etc.) or whether they must be installed system-wide.
   - Recommendation: Add the virtualenv's site-packages to `python_path`: `python_path = /opt/radius-rebalancer:/opt/radius-rebalancer/venv/lib/python3.XX/site-packages`. Verify with `radiusd -X` that `import sqlalchemy` succeeds in the hook. This is a deployment concern for 03-04 plan.

4. **Decrement current_users on session end**
   - What we know: The hook increments `current_users` atomically on auth. The monitoring daemon refreshes counters from radacct every 30 seconds, overwriting `current_users` with the live count. This means the atomic increment is self-correcting — no explicit decrement needed.
   - What's unclear: In the first 30 seconds after auth, `current_users` will be slightly higher than the radacct count if users disconnect quickly. Acceptable for load balancing purposes.
   - Recommendation: No explicit decrement in the hook. The monitoring daemon's UPDATE_VLAN_STATE_COUNTERS query is the authoritative counter refresh. This is the correct design per the two-process architecture.

---

## Sources

### Primary (HIGH confidence)
- [FreeRADIUS wiki rlm_python](https://wiki.freeradius.org/modules/Rlm_python) — function signatures, 3-tuple return format, RLM_MODULE constants, mods-available/python config
- [FreeRADIUS 4.x Python module docs](https://www.freeradius.org/documentation/freeradius-server/4.0.0/howto/modules/python/index.html) — FR 4.x API (p.reply dict style), threading.local() note
- [FreeRADIUS 4.x alpha mods-available/python](https://www.freeradius.org/documentation/freeradius-server/4.0~alpha1/raddb/mods-available/python.html) — module config format, func_* directives
- [MikroTik RADIUS Client reference dictionary](https://wiki.mikrotik.com/wiki/Manual:RADIUS_Client/reference_dictionary) — Mikrotik-Rate-Limit vendor 14988 attr 8 type string format "Xk/Yk"
- [FreeRADIUS rlm_python threading mailing list 2015](https://lists.freeradius.org/pipermail/freeradius-users/2015-March/076392.html) — GIL serialization confirmed; 275 req/s pure Python, 5-6 req/s with 80ms DB query
- Project source: `src/db/engine.py`, `src/db/queries.py`, `src/models/config.py` — existing patterns to reuse/extend
- Project state: `.planning/STATE.md`, `.planning/REQUIREMENTS.md` — confirmed decisions, blockers

### Secondary (MEDIUM confidence)
- [FreeRADIUS mailing list — VLAN example return tuple](https://lists.freeradius.org/pipermail/freeradius-users/2015-March/076392.html) — `(radiusd.RLM_MODULE_UPDATED, (('Tunnel-Private-Group-Id', 92), ...), ())` pattern
- [FreeRADIUS FR 3.0 Tunnel attributes not in Access-Accept fix](https://lists.freeradius.org/pipermail/freeradius-users/2022-January/101306.html) — root cause (inner-tunnel attribute propagation) and fix (`update { &reply := &session-state }`)
- [Dynamic VLAN assignment with ExtremeCloudIQ and FreeRADIUS (2024)](https://ridgeline.pl/2024/10/08/dynamic-vlan-assignment-with-extremecloudiq-and-freeradius/) — Tunnel-Type=13, Tunnel-Medium-Type=6 in Access-Accept
- [daloRADIUS issue #576 — Dynamic VLAN with MariaDB](https://github.com/lirantal/daloradius/issues/576) — radreply approach and attribute values confirmed

### Tertiary (LOW confidence)
- Various community blog posts on rlm_python VLAN hooks — cross-verified with official wiki; patterns consistent
- FreeRADIUS 4.x `p.reply` dict-style access — from official docs but 4.x is alpha; behavior subject to change

---

## Metadata

**Confidence breakdown:**
- Standard stack: HIGH — reuses Phase 1/2 stack (SQLAlchemy, structlog, pydantic); only new element is rlm_python API which is documented
- Architecture (hook structure, cache, fallback): HIGH — patterns derived from official docs, existing project conventions, confirmed GIL behavior
- FreeRADIUS version compatibility: LOW — cannot confirm target server version; both 3.x and 4.x designs documented; planner should treat version confirmation as Wave 0 prerequisite
- Rate limit attributes (Mikrotik-Rate-Limit format): HIGH — verified from official MikroTik RADIUS dictionary docs
- Atomic UPDATE race prevention: HIGH — InnoDB conditional UPDATE is standard pattern; verified concept from MySQL docs and existing vlan_state InnoDB table

**Research date:** 2026-02-25
**Valid until:** 2026-03-25 (30 days; FreeRADIUS 3.x and 4.x stable; MikroTik RADIUS dictionary stable)
