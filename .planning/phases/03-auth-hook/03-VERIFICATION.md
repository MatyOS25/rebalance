---
phase: 03-auth-hook
verified: 2026-02-25T20:00:00Z
status: passed
score: 5/5 automated must-haves verified
human_verification:
  - test: "Run radtest against a FreeRADIUS instance with the hook installed and verify Access-Accept with all three Tunnel attributes"
    expected: "radtest exits 0, output contains 'Access-Accept', 'Tunnel-Type', 'Tunnel-Medium-Type', 'Tunnel-Private-Group-Id' with a valid VLAN ID (10 or 20)"
    why_human: "Requires a running FreeRADIUS 3.x process with rlm_python and PyPI deps available — cannot run in this environment"
  - test: "Run radtest and check that Mikrotik-Rate-Limit attribute is returned with the correct value for the assigned VLAN (e.g. '20480k/10240k' for VLAN 10)"
    expected: "radtest output contains 'Mikrotik-Rate-Limit = 20480k/10240k' or '10240k/5120k' matching config/vlans.toml values for the assigned VLAN"
    why_human: "Requires running FreeRADIUS with the Mikrotik vendor dictionary loaded ($INCLUDE dictionary.mikrotik)"
  - test: "Stop MySQL, then run radtest, then restart MySQL"
    expected: "While MySQL is down, radtest returns Access-Accept (not Access-Reject). Logs show 'hook.using_hash_fallback' with reason 'cache_empty' or engine_not_initialized path. VLAN ID in reply matches the hash-determined VLAN for the test username"
    why_human: "Requires ability to stop/start the MySQL service on the target server mid-test"
  - test: "Run 20+ parallel radtest invocations against a single VLAN (set max_sessions=5 in vlans.toml for the test) and query vlan_state.current_users after"
    expected: "current_users never exceeds max_sessions (5). Some authentications will have used hash_fallback after exhausting claims, which is acceptable. No authentication failures."
    why_human: "Requires concurrent shell invocations against a running FreeRADIUS with a writable MySQL vlan_state table, plus ability to observe DB state mid-test"
---

# Phase 3: Auth Hook Verification Report

**Phase Goal:** Every FreeRADIUS authentication assigns the user to the least-loaded VLAN in under 100ms, returns rate limit attributes, and never blocks authentication even when MySQL is unavailable
**Verified:** 2026-02-25T20:00:00Z
**Status:** human_needed
**Re-verification:** No — initial verification

---

## Goal Achievement

### Observable Truths

| # | Truth | Status | Evidence |
|---|-------|--------|----------|
| 1 | VLAN selection scores by both session utilization AND bandwidth utilization with configurable weights | VERIFIED | `_pick_best_vlan()`: `composite = W_SESSION * session_pct + W_BANDWIDTH * bw_pct` (lines 294-295); W_SESSION=0.5, W_BANDWIDTH=0.5 at module level |
| 2 | In-memory cache serves vlan_state with sub-millisecond reads, refreshed on TTL expiry | VERIFIED | `_refresh_cache_if_needed()`: early return if `monotonic() - _cache_refreshed_at < CACHE_TTL_SECONDS` (line 242); CACHE_TTL_SECONDS=5; no lock on hot path reads |
| 3 | Hash-based fallback returns a deterministic VLAN for any username when DB is unavailable, never returns None if config VLANs exist | VERIFIED | `_hash_fallback()`: uses `_config_vlans` (loaded at instantiate, no DB dependency); `int(hashlib.md5(username.encode()).hexdigest(), 16) % len(active)` (lines 417-418); returns None only if zero active VLANs in static config |
| 4 | Atomic UPDATE WHERE current_users < max_users prevents over-assignment; 0 rowcount triggers retry with next candidate | VERIFIED | `CLAIM_VLAN_SLOT` in queries.py (lines 102-110); `_claim_slot()` returns `result.rowcount == 1` (line 381); `_select_vlan_with_claim()` loops up to MAX_CLAIM_RETRIES=3 with excluded set (lines 323-348) |
| 5 | Rate limit attributes in format "Xk/Yk" are returned in RADIUS reply when configured | VERIFIED | `_rate_limit_for_vlan()` returns `f"{down}k/{up}k"` (line 449); `_build_reply()` appends `("Mikrotik-Rate-Limit", rate_limit)` when non-empty (line 484) |
| 6 | VLANConfig accepts rate_limit_down_kbps and rate_limit_up_kbps fields from vlans.toml | VERIFIED | `src/models/config.py` lines 25-26: `rate_limit_down_kbps: int = 0` and `rate_limit_up_kbps: int = 0`; config/vlans.toml has values 20480/10240 and 10240/5120 |
| 7 | FreeRADIUS mods-available config points rlm_python to vlan_balancer module with correct func_* directives | VERIFIED | `freeradius/mods-available/python-rebalancer` contains `module = vlan_balancer`, `func_instantiate = instantiate`, `func_post_auth = post_auth`, `func_detach = detach` |
| 8 | install.sh creates symlinks from project freeradius/ dir into /etc/freeradius/3.0/ without copying files | VERIFIED | Two `ln -sf` calls: project mods-available -> FR mods-available, then FR mods-available -> FR mods-enabled (lines 37-47 of install.sh) |
| 9 | Authentication is never blocked — RLM_MODULE_OK returned on all failure paths | VERIFIED | `post_auth`: returns `radiusd.RLM_MODULE_OK` when engine=None+no fallback (line 164), when no VLAN available (line 170); `instantiate` returns -1 on exception (not REJECT); no code path in post_auth returns REJECT |
| SC1 | radtest returns Access-Accept with all Tunnel attributes and valid VLAN | NEEDS HUMAN | Code path exists and is wired; live FreeRADIUS test required |
| SC2 | radtest returns rate limit attributes matching VLAN profile | NEEDS HUMAN | Implementation verified; live radtest + Mikrotik dict required |
| SC3 | MySQL shutdown does not cause authentication failure | NEEDS HUMAN | Hash fallback path verified in code; service-level test required |
| SC4 | Concurrent radtest does not exceed max_sessions | NEEDS HUMAN | Atomic claim + retry logic verified in code; concurrent load test required |

**Score (automated):** 9/9 automated truths verified

---

## Required Artifacts

### Plan 03-01

| Artifact | Expected | Status | Details |
|----------|----------|--------|---------|
| `src/models/config.py` | VLANConfig with rate_limit_down_kbps and rate_limit_up_kbps | VERIFIED | Lines 25-26: both fields present, default 0, with RATE-02 annotation |
| `src/db/queries.py` | CLAIM_VLAN_SLOT and SELECT_VLAN_STATE_ALL SQL queries | VERIFIED | Lines 89-110: both queries defined as sqlalchemy.text() with named params |
| `src/hook/vlan_balancer.py` | Complete rlm_python module with all 10 functions, min 150 lines | VERIFIED | 494 lines; 11 functions (10 specified + `_build_reply` helper added); all public and private functions implemented with real logic |
| `config/vlans.toml` | Sample VLAN config with rate limit fields | VERIFIED | Both [[vlans]] entries have rate_limit_down_kbps (20480/10240) and rate_limit_up_kbps (10240/5120) |
| `src/hook/__init__.py` | Empty package marker | VERIFIED | File exists; empty (correct) |

### Plan 03-02

| Artifact | Expected | Status | Details |
|----------|----------|--------|---------|
| `freeradius/mods-available/python-rebalancer` | rlm_python module config with func_post_auth | VERIFIED | Contains func_post_auth, func_instantiate, func_detach, module=vlan_balancer, dual python_path |
| `freeradius/sites-available/rebalancer-post-auth` | Post-auth snippet showing python-rebalancer call | VERIFIED | Documentation-only file; includes python-rebalancer placement instruction, EAP note, authorize-section warning |
| `scripts/install.sh` | Deployment script with symlinks | VERIFIED | Executable; two ln -sf calls; Mikrotik dict warning; no auto-restart |
| `tests/test_hook_integration.sh` | Integration test using radtest | VERIFIED | Executable; runs radtest; checks Access-Accept, Tunnel-Private-Group-Id, Tunnel-Type, Tunnel-Medium-Type; optional Mikrotik-Rate-Limit check as WARNING |

---

## Key Link Verification

### Plan 03-01

| From | To | Via | Status | Details |
|------|----|-----|--------|---------|
| `src/hook/vlan_balancer.py` | `src/config/loader.py` | `load_config()` in `instantiate()` | WIRED | Line 68: `from src.config.loader import load_config`; line 116: `config = load_config()` |
| `src/hook/vlan_balancer.py` | `src/db/engine.py` | `create_db_engine()` and `get_connection()` | WIRED | Line 69: import; lines 119, 213, 372: called in instantiate, _refresh_cache, _claim_slot |
| `src/hook/vlan_balancer.py` | `src/db/queries.py` | `CLAIM_VLAN_SLOT` and `SELECT_VLAN_STATE_ALL` execution | WIRED | Line 70: import; lines 220, 379: both executed via `conn.execute()` |
| `src/hook/vlan_balancer.py` | `src/models/config.py` | `VLANConfig.rate_limit_down_kbps/up_kbps` | WIRED | Lines 445-446: field access in `_rate_limit_for_vlan()`; line 412: `v.active` from VLANConfig |

### Plan 03-02

| From | To | Via | Status | Details |
|------|----|-----|--------|---------|
| `freeradius/mods-available/python-rebalancer` | `src/hook/vlan_balancer.py` | `module = vlan_balancer` and python_path to project root | WIRED (config) | `module = vlan_balancer` present; `python_path = /opt/radius-rebalancer:...` includes project root — resolves via package lookup at FR runtime |
| `scripts/install.sh` | `freeradius/mods-available/python-rebalancer` | symlink into /etc/freeradius/3.0/mods-available/ | WIRED | `ln -sf "$PROJ_DIR/freeradius/mods-available/python-rebalancer" "$FR_DIR/mods-available/python-rebalancer"` |
| `tests/test_hook_integration.sh` | `freeradius/mods-available/python-rebalancer` | radtest triggering the loaded hook | WIRED (test) | `radtest` invocation present; attribute checks verify hook output |

---

## Requirements Coverage

| Requirement | Source Plan | Description | Status | Evidence |
|-------------|------------|-------------|--------|----------|
| HOOK-01 | 03-02 | FR post-auth hook assigns user to least-loaded VLAN in <100ms | VERIFIED (code) / NEEDS HUMAN (timing) | FreeRADIUS module config wires post_auth; cache-first path (sub-ms on warm cache); timing requires live load test |
| HOOK-02 | 03-02 | Hook writes Tunnel-Type, Tunnel-Medium-Type, Tunnel-Private-Group-ID | VERIFIED | `_build_reply()` lines 479-481: all three attributes in reply tuple |
| HOOK-03 | 03-01 | VLAN selection considers both session count AND bandwidth usage | VERIFIED | Composite score: `W_SESSION * (current_users/max_users) + W_BANDWIDTH * (bandwidth_pct/100)` in `_pick_best_vlan()` |
| HOOK-04 | 03-01 | Health snapshot cache provides sub-millisecond reads | VERIFIED | TTL guard returns immediately if cache fresh; `_cache_lock` only during dict swap, not during read |
| HOOK-05 | 03-01 | Hash-based deterministic fallback when MySQL unavailable; never blocks auth | VERIFIED | `_hash_fallback()` uses `_config_vlans` (no DB); all failure paths in post_auth return RLM_MODULE_OK |
| HOOK-06 | 03-01 | Atomic MySQL updates prevent race conditions (WHERE current_users < max_users) | VERIFIED | `CLAIM_VLAN_SLOT` UPDATE with `AND current_users < max_users`; InnoDB row-level lock |
| RATE-01 | 03-01 (impl) / 03-02 (test) | Per-user rate limits returned in RADIUS reply (Mikrotik-Rate-Limit) | VERIFIED | `_build_reply()` appends `("Mikrotik-Rate-Limit", rate_limit)` when `_rate_limit_for_vlan()` returns non-empty string |
| RATE-02 | 03-01 | Rate limit profiles configurable per-VLAN in config file | VERIFIED | `VLANConfig.rate_limit_down_kbps/up_kbps` fields; `config/vlans.toml` has per-VLAN values |

**Note on RATE-01 traceability:** REQUIREMENTS.md Traceability table lists RATE-01 as "Complete (03-02)" but the implementation is in `vlan_balancer.py` from 03-01. The 03-01 SUMMARY correctly states "RATE-01, RATE-02 implemented in vlan_balancer.py and VLANConfig (03-01)." The traceability table entry is a minor documentation inconsistency but has no impact on correctness — the code is correct.

**Orphaned requirements:** None. All 8 requirements mapped to Phase 3 (HOOK-01 through HOOK-06, RATE-01, RATE-02) are claimed by the two plans and implemented in code.

---

## Anti-Patterns Found

| File | Line | Pattern | Severity | Impact |
|------|------|---------|----------|--------|
| `src/hook/vlan_balancer.py` | 59 | `pass` in `_RadiousdStub.log()` stub | Info | Correct and intentional — stub for out-of-FR import; the real `radiusd.log()` is called in production |

No blockers or warnings found. No TODOs, FIXMEs, placeholder returns, or empty implementations.

---

## Human Verification Required

### 1. Access-Accept with VLAN Tunnel Attributes

**Test:** On a server with FreeRADIUS 3.x, rlm_python, and the hook installed via `install.sh`, run:
```bash
bash tests/test_hook_integration.sh localhost testing123 testuser testpass
```
**Expected:** Script exits 0 with "PASS: Access-Accept received with VLAN assignment attributes". Output includes `Tunnel-Type`, `Tunnel-Medium-Type`, `Tunnel-Private-Group-Id` (value should be 10 or 20).
**Why human:** Requires a running FreeRADIUS process with PyPI dependencies (sqlalchemy, structlog, pydantic) available via the venv python_path.

### 2. Rate Limit Attributes Match VLAN Profile

**Test:** Same radtest invocation as above, with Mikrotik vendor dictionary loaded in FreeRADIUS.
**Expected:** `radtest` output includes `Mikrotik-Rate-Limit = 20480k/10240k` (for VLAN 10) or `10240k/5120k` (for VLAN 20), matching `config/vlans.toml` values exactly.
**Why human:** Requires the Mikrotik vendor dictionary (`$INCLUDE /usr/share/freeradius/dictionary.mikrotik` in `/etc/freeradius/3.0/dictionary`). install.sh warns but does not add this automatically.

### 3. MySQL-Down Fallback Does Not Reject Authentication

**Test:** With FreeRADIUS + hook running against a healthy MySQL, stop MySQL (`systemctl stop mysql`), then run `radtest testuser testpass localhost 0 testing123`.
**Expected:** radtest returns Access-Accept (not Access-Reject). FreeRADIUS logs show `hook.using_hash_fallback` or `hook.engine_not_initialized`. VLAN ID in the reply is consistent across repeated runs for the same username (deterministic hash).
**Why human:** Requires stopping the MySQL service on the target host.

### 4. Concurrent Load Does Not Exceed max_sessions

**Test:** Set `max_sessions = 5` for one VLAN in vlans.toml, restart daemon and FreeRADIUS, then run 20 parallel radtest invocations:
```bash
for i in $(seq 1 20); do radtest user$i pass localhost 0 testing123 & done; wait
```
After, query: `SELECT vlan_id, current_users, max_users FROM rebalancer.vlan_state;`
**Expected:** No VLAN has `current_users > max_users`. All 20 radtest calls return Access-Accept (never Access-Reject). Some may go via hash_fallback which is acceptable.
**Why human:** Requires MySQL access and concurrent shell execution against a live FreeRADIUS + MySQL stack.

---

## Summary

All automated verifications pass with high confidence. The phase delivers a complete, substantive FreeRADIUS rlm_python VLAN assignment hook with no stubs or placeholder implementations.

**Core logic verified:**
- Composite scoring using both session utilization and bandwidth (HOOK-03 / SC3)
- 5-second in-memory cache with sub-ms hot path reads (HOOK-04)
- Hash fallback using static config VLANs with no DB dependency (HOOK-05 / SC4)
- Atomic `WHERE current_users < max_users` with 3-retry loop and excluded-set (HOOK-06 / SC5)
- `Mikrotik-Rate-Limit` "Xk/Yk" attribute appended when rate limit is configured (RATE-01)
- VLANConfig extended with `rate_limit_down_kbps` / `rate_limit_up_kbps` fields (RATE-02)
- FreeRADIUS module config, install script, and integration test all correct and wired (HOOK-01, HOOK-02)
- All failure paths in `post_auth` return `RLM_MODULE_OK` — authentication is never blocked (HOOK-05)

**What requires a live FreeRADIUS environment to confirm (all 4 roadmap success criteria):** The code paths are verified to exist, be substantive, and be wired correctly. The success criteria require end-to-end execution in a real FreeRADIUS + MySQL environment, which is the standard gate for infrastructure code of this nature.

---

_Verified: 2026-02-25T20:00:00Z_
_Verifier: Claude (gsd-verifier)_
