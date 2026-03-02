# Phase 4: Hardening - Research

**Researched:** 2026-03-02
**Domain:** Concurrent load testing (radclient/bash), MySQL connection pool verification, VLAN capacity enforcement under concurrency, stale session simulation, Prometheus metrics exposition
**Confidence:** MEDIUM (radclient `-p` flag and bash parallelism verified from official docs; rlm_python GIL serialization confirmed from FreeRADIUS mailing list; prometheus_client API verified via Context7 HIGH confidence source; stale session simulation approach derived from documented radacct SQL patterns)

---

<phase_requirements>
## Phase Requirements

This phase adds no new requirements. All 19 v1 requirements are validated under concurrent load.

| ID | Description | Research Support |
|----|-------------|-----------------|
| FOUN-01 | Pool exhaustion handled gracefully | `SHOW STATUS LIKE 'Max_used_connections'` and `SHOW STATUS LIKE 'Threads_connected'` confirm peak pool usage; `get_connection()` already returns None on `SQLATimeoutError` — hardening verifies this under 100-concurrent load |
| FOUN-02 | VLAN definitions loaded from config | Already implemented; no new work — load test must not corrupt config state |
| FOUN-03 | Structured JSON log per assignment | Load test output file captures assignment logs; grep/count to verify every auth produces a log line |
| FOUN-04 | vlan_state InnoDB table with indexes | InnoDB row-level locking is what makes HOOK-06 safe under concurrency; this phase proves it |
| HOOK-01 | <100ms auth latency under load | `time` wrapper on radclient batch; verify no timeouts at `-p 100` |
| HOOK-02 | Tunnel attributes in reply | Already verified by integration test (03-02); load test confirms attributes present in every reply |
| HOOK-03 | Composite score selection | vlan_state counters must spread across VLANs — assert no VLAN gets >max_sessions in DB after load |
| HOOK-04 | Sub-ms cache reads | GIL serializes rlm_python calls; 5s TTL means cache refresh at most once per 5s during 100-concurrent burst |
| HOOK-05 | Hash fallback when DB unavailable | Tested by stopping MySQL mid-run; verify Access-Accept still returned |
| HOOK-06 | Atomic UPDATE prevents over-assignment | Core verification: `SELECT SUM(current_users) FROM rebalancer.vlan_state` must equal authenticated count after load test |
| RATE-01 | Rate limit attributes in reply | Load test output; spot-check Mikrotik-Rate-Limit presence |
| RATE-02 | Per-VLAN rate limit config | Config already correct; no new work |
| RATE-03 | Per-VLAN aggregate bandwidth in monitoring | Daemon running during load test writes bandwidth_pct; Prometheus gauge exposes it |
| MON-01 | Daemon polls at interval | Daemon runs alongside load test; `journalctl` shows `monitor.poll_complete` events |
| MON-02 | Bandwidth tracking | Prometheus vlan_utilization gauge reflects load test session counts |
| MON-03 | Stale session cleanup | Success Criterion 3: simulate AP reboot, verify sessions expire within threshold window |
| MON-04 | Threshold alerting | Load test may push past 80% warning_threshold; verify `vlan.session_threshold_exceeded` log events fire |
| MON-05 | VLAN exclusion via SIGHUP | Not re-tested in this phase; already verified in Phase 2 |
| MON-06 | systemd service | Daemon stays running throughout load test; auto-restart if it crashes (verifies MON-06 under stress) |
</phase_requirements>

---

## Summary

Phase 4 is a validation phase, not an implementation phase. All application code already exists. The goal is to prove the system survives event-scale concurrent authentication without pool exhaustion, VLAN over-assignment, or auth failures. Four success criteria drive three plans: (1) parallel radclient load test + pool status check, (2) VLAN capacity enforcement assertion, (3) stale session simulation + Prometheus metrics confirmation.

The critical technical context is rlm_python's GIL serialization: despite FreeRADIUS running multiple worker threads, the Python interpreter holds a module-level lock that serializes all `post_auth` calls through a single queue. This means 100 concurrent radclient requests do NOT exercise Python concurrency — they queue against the GIL. The concurrency test that matters is the InnoDB atomic UPDATE (HOOK-06): multiple radclient requests arriving while the GIL is briefly released during DB I/O can race on `CLAIM_VLAN_SLOT`, and the atomic `WHERE current_users < max_users` guard is the correctness mechanism. Success Criterion 2 (no VLAN over-assignment) is the proof that this guard works.

The Prometheus metrics endpoint (Success Criterion 4) requires adding `prometheus-client` as a new dependency and writing a small metrics exporter module. This is a new code deliverable, unlike the other three criteria which are pure test/verification work. The exporter can be a standalone HTTP server started by the daemon, or a separate process — the simplest approach for this architecture is `start_http_server(port)` in a daemon thread from within the monitoring daemon's `main()`.

**Primary recommendation:** Three-plan structure matching the roadmap: (1) parallel load test + pool status, (2) capacity enforcement assertion query, (3) stale session simulation + Prometheus exporter. Total new code: Prometheus exporter module + metrics integration into daemon.py. Everything else is test scripts and SQL queries.

---

## Standard Stack

### Core

| Library | Version | Purpose | Why Standard |
|---------|---------|---------|--------------|
| `radclient` (CLI) | freeradius-utils (already installed) | Send 100 parallel RADIUS auth requests with `-p` flag | Built into FreeRADIUS utils; `-p N` sends N requests in parallel without waiting for each response — the correct tool for RADIUS load testing |
| `prometheus-client` | `>=0.20` (new dep) | Expose vlan_utilization and auth_rate metrics over HTTP | Official Prometheus Python client; `start_http_server()` launches metrics endpoint in daemon thread in 2 lines |
| `bash` + `seq` + `&` + `wait` | stdlib (always available) | 100-parallel radtest invocations as background jobs | When radclient -p is insufficient (needs distinct users), `seq 1 100 | xargs -P100 -I{} radtest user{} pass localhost 0 secret` achieves true parallelism |
| MySQL CLI (`mysql`) | already installed | `SHOW STATUS LIKE 'Max_used_connections'` connection pool verification | Native MySQL introspection; no additional install |

### Supporting

| Library | Version | Purpose | When to Use |
|---------|---------|---------|-------------|
| `xargs -P` | GNU coreutils (always available) | Parallel process spawning for 100 concurrent radtest calls | Use when needing 100 distinct usernames (not 100 repeats of one user) — `seq 1 100 \| xargs -P100 -n1 bash -c 'radtest user$0 pass host 0 secret'` |
| `wsgiref.simple_server` | Python stdlib | Serve Prometheus metrics endpoint without extra deps | Used internally by `prometheus_client.start_http_server()` — no separate install |

### Alternatives Considered

| Instead of | Could Use | Tradeoff |
|------------|-----------|----------|
| `radclient -p 100` | RadPerf (NetworkRADIUS) | RadPerf is more feature-complete for benchmarking but requires separate download; radclient ships with freeradius-utils already on the system |
| `prometheus-client start_http_server` | Push to Pushgateway | Pushgateway adds complexity; pull model via `start_http_server` is simpler and correct for a long-running daemon |
| bash + xargs parallelism | Python `threading` / `asyncio` | Python test scripts add complexity; bash + xargs is self-contained and has no dependencies |

**Installation:**

```bash
pip install prometheus-client>=0.20
```

---

## Architecture Patterns

### Plan Structure

The three plans map directly to the four success criteria:

```
04-01: Load test suite + pool status
       - radclient input file with 100+ unique users
       - bash/xargs parallel invocation
       - MySQL SHOW STATUS verification
       - Covers SC1

04-02: VLAN capacity enforcement test
       - radclient input file with users > total max_sessions
       - SQL assertion: SELECT vlan_id, current_users, max_users FROM vlan_state
       - Log analysis: grep for hash_fallback_no_vlans (should be 0 occurrences)
       - Covers SC2

04-03: Stale session simulation + Prometheus metrics
       - radclient accounting-start packets to populate radacct
       - Stop sending accounting updates (simulate AP reboot)
       - Wait stale_session_threshold_seconds, verify daemon clears them
       - Prometheus exporter module + daemon.py integration
       - Covers SC3, SC4
```

### Pattern 1: radclient Parallel Load Test

**What:** Use `radclient -p N` to send N authentication requests in parallel to FreeRADIUS, measuring total time and checking for any Access-Reject responses.

**When to use:** Success Criterion 1 — 100+ parallel auths without any authentication failure.

**Example:**

```bash
# Generate input file: 100 unique users, blank-line separated
python3 -c "
for i in range(1, 101):
    print(f'User-Name = loadtest{i:03d}')
    print(f'User-Password = testpass')
    print(f'NAS-Identifier = loadtest')
    print()
" > /tmp/load100.txt

# Run 100 requests in parallel; -q suppresses per-packet output
time radclient -q -s -p 100 -f /tmp/load100.txt localhost auth testing123

# Check for any Access-Reject in the summary output (-s flag prints stats)
# Expected: "0 packets lost" and "0 Access-Rejects"
```

**Alternative — bash background jobs (100 distinct processes):**

```bash
# True parallel: each user is a separate radtest process
for i in $(seq 1 100); do
    radtest "loadtest$(printf '%03d' $i)" testpass localhost 0 testing123 &
done
wait
echo "All 100 auth requests completed"
```

**Alternative — xargs parallel (cleaner):**

```bash
seq 1 100 | xargs -P100 -I{} bash -c \
    'radtest "loadtest$(printf "%03d" {})" testpass localhost 0 testing123' \
    2>&1 | tee /tmp/load_results.txt
grep -c "Access-Accept" /tmp/load_results.txt  # must equal 100
grep -c "Access-Reject" /tmp/load_results.txt  # must equal 0
```

### Pattern 2: MySQL Connection Pool Status Verification

**What:** After the load test, query MySQL for connection pool health metrics to confirm pool was not exhausted.

**When to use:** Success Criterion 1 (second half) — `SHOW STATUS` confirms no pool exhaustion.

**Example:**

```bash
mysql -u radius -p"${RADIUS_PASS}" -e "
SHOW STATUS LIKE 'Max_used_connections';
SHOW STATUS LIKE 'Threads_connected';
SHOW STATUS LIKE 'Connection_errors_max_connections';
"
# Max_used_connections should be <= pool_size(10) + max_overflow(5) = 15
# Connection_errors_max_connections must be 0
```

### Pattern 3: VLAN Capacity Assertion

**What:** After a load test that pushes auth count toward max_sessions, query vlan_state to verify no VLAN's current_users exceeds its max_users.

**When to use:** Success Criterion 2.

**Example:**

```sql
-- Run after load test; all rows must show current_users <= max_users
SELECT
    vlan_id,
    vlan_name,
    current_users,
    max_users,
    CASE WHEN current_users > max_users THEN 'VIOLATION' ELSE 'OK' END AS status
FROM rebalancer.vlan_state
WHERE is_active = 1;

-- Assert: no VIOLATION rows
SELECT COUNT(*) AS violations
FROM rebalancer.vlan_state
WHERE current_users > max_users AND is_active = 1;
-- Expected: 0
```

**Note:** The daemon's 30-second poll overwrites `current_users` with the radacct truth. For the assertion to be meaningful, run it immediately after the load test completes (before the next daemon poll cycle resets counters from radacct).

### Pattern 4: Stale Session Simulation

**What:** Insert accounting-start records into radacct manually, then stop sending interim updates. Wait for the stale threshold window. Verify the monitoring daemon's next poll correctly excludes those sessions from current_users.

**When to use:** Success Criterion 3.

**Example:**

```bash
# Step 1: Send accounting-start packets to seed radacct
for i in $(seq 1 5); do
    echo "User-Name = staletest${i}
Acct-Status-Type = Start
Acct-Session-Id = stale${i}
Calling-Station-Id = AA:BB:CC:DD:EE:0${i}
NAS-IP-Address = 192.168.1.1" | \
        radclient localhost acct testing123
done

# Step 2: Record current_users count per VLAN
mysql -u radius -p"${PASS}" -e \
    "SELECT vlan_id, current_users FROM rebalancer.vlan_state;"

# Step 3: Wait for stale_session_threshold_seconds + one poll interval
# Default: 300s threshold + 30s poll = 330s total
# For test: set stale_session_threshold_seconds = 60 in monitoring.toml
# Then wait 60 + 30 = 90 seconds
sleep 90

# Step 4: Verify sessions are excluded from counts
# journalctl should show monitor.poll_complete with lower total_sessions
journalctl -u radius-rebalancer --since "5 minutes ago" \
    | grep monitor.poll_complete | tail -3
```

**Shortcut for testing:** Set `stale_session_threshold_seconds = 60` in `config/monitoring.toml` for a 1-minute stale window instead of waiting 5 minutes. Reset to 300 after testing.

### Pattern 5: Prometheus Metrics Exporter

**What:** Add `prometheus-client` to the project and integrate `start_http_server()` into the monitoring daemon. Export two metrics: `vlan_utilization` (Gauge, labeled by vlan_id) and `auth_rate` (Counter, labeled by vlan_id).

**When to use:** Success Criterion 4.

**Architecture decision:** The Prometheus exporter belongs in the monitoring daemon (not the FreeRADIUS hook) because:
- The daemon already reads vlan_state on every 30s poll
- The daemon is a long-running process (suitable for HTTP server threads)
- The hook runs inside FreeRADIUS's process space — starting an HTTP server there would interfere with FreeRADIUS's own listeners

**Example (new file `src/monitor/metrics.py`):**

```python
# Source: Context7 /prometheus/client_python
from prometheus_client import Gauge, Counter, start_http_server

# vlan_utilization: current sessions / max sessions per VLAN (0.0 - 1.0+)
VLAN_UTILIZATION = Gauge(
    'vlan_utilization',
    'Current session utilization ratio per VLAN (current_users / max_users)',
    ['vlan_id', 'vlan_name'],
)

# auth_rate: total authentications processed by the hook, per vlan
AUTH_RATE = Counter(
    'vlan_auth_total',
    'Total authentication assignments per VLAN since daemon start',
    ['vlan_id', 'vlan_name'],
)

def update_metrics(vlan_state_rows: list[dict]) -> None:
    """Update Prometheus gauges from vlan_state poll results.

    Called from poll_and_update() after each successful DB read.
    """
    for row in vlan_state_rows:
        vlan_id = str(row['vlan_id'])
        vlan_name = row.get('vlan_name', vlan_id)
        max_users = row.get('max_users', 1) or 1
        utilization = row['current_users'] / max_users
        VLAN_UTILIZATION.labels(vlan_id=vlan_id, vlan_name=vlan_name).set(utilization)

def start_metrics_server(port: int = 9100) -> None:
    """Start Prometheus metrics HTTP server in a daemon thread.

    Call once from daemon.main() before scheduler.start().
    Metrics available at http://host:9100/metrics
    """
    start_http_server(port)
```

**Integration in `daemon.py`:**

```python
from src.monitor.metrics import start_metrics_server

# After Step 5 (sync_vlans_from_config), before Step 7 (build scheduler):
metrics_port = getattr(config.monitoring, 'metrics_port', 9100)
start_metrics_server(metrics_port)
log.info("daemon.metrics_server_started", port=metrics_port)
```

**Scrape verification:**

```bash
curl -s http://localhost:9100/metrics | grep vlan_utilization
# Expected output:
# vlan_utilization{vlan_id="10",vlan_name="VLAN-Events-A"} 0.0
# vlan_utilization{vlan_id="20",vlan_name="VLAN-Events-B"} 0.0
```

### Anti-Patterns to Avoid

- **Asserting current_users after daemon poll cycle:** The daemon's 30s poll writes radacct truth into current_users, resetting any hook-incremented value. SQL assertions must run before the next poll, or the test must use a radacct-consistent test (insert accounting records, not just auth records).
- **Using `radtest` (not `radclient`) for the `-p` parallel flag:** `radtest` is a convenience wrapper; only `radclient` supports `-p N` parallel sending. Verify with `man radclient` vs `man radtest`.
- **Starting Prometheus HTTP server inside the FreeRADIUS hook:** The hook runs inside FreeRADIUS's process. Starting an HTTP server there creates a port conflict and violates the design constraint of keeping hook side-effects minimal. The daemon owns the metrics endpoint.
- **Assuming rlm_python concurrency = test concurrency:** Due to the GIL, 100 concurrent radclient requests produce 100 sequential Python `post_auth` calls. The InnoDB CLAIM_VLAN_SLOT race is still testable because GIL is released during DB I/O (PyMySQL uses C extensions for socket I/O), but do not expect Python-level parallelism.
- **Not isolating test users from production users:** Load test usernames (`loadtest001` etc.) must exist in the RADIUS database (radcheck) or FreeRADIUS must accept them via a test-specific users file. Failure to pre-create test users causes Access-Reject for every request, making the test useless.

---

## Don't Hand-Roll

| Problem | Don't Build | Use Instead | Why |
|---------|-------------|-------------|-----|
| Prometheus metrics HTTP endpoint | Custom HTTP server (BaseHTTPServer, Flask) | `prometheus_client.start_http_server(port)` | Handles content-type negotiation, text/OpenMetrics format, concurrent scrapes, and daemon thread lifetime in 1 line |
| Parallel RADIUS request generation | Python asyncio test harness | `radclient -p 100` or `xargs -P100` + `radtest` | radclient is purpose-built; handles RADIUS packet encoding, shared secret, Access-Accept detection natively |
| MySQL connection pool exhaustion detection | Application-level counter | `SHOW STATUS LIKE 'Max_used_connections'` | MySQL tracks this natively; no instrumentation needed |
| Stale session counter reset | Custom Python script to delete radacct rows | Wait for daemon poll with short stale threshold | The daemon's existing stale-session logic (AGGREGATE_SESSIONS_BY_VLAN + stale_threshold) is already the mechanism; the test just accelerates the clock via config |

**Key insight:** Phase 4 is almost entirely about writing test scripts and running tools that already exist. The only new code is the Prometheus exporter module (< 50 lines). Everything else is bash scripts, SQL queries, and config tweaks.

---

## Common Pitfalls

### Pitfall 1: rlm_python GIL Serialization Masks DB Race Conditions
**What goes wrong:** Load test runs 100 concurrent radclient requests, all get Access-Accept, tester declares success — but the GIL serialized all Python calls so no actual concurrent DB access occurred. CLAIM_VLAN_SLOT race was never tested.
**Why it happens:** `rlm_python` in FreeRADIUS 3.0.x is marked `RLM_TYPE_THREAD_UNSAFE`. Even if FreeRADIUS has multiple worker threads, the rlm_python module serializes Python calls via a module-level lock. PyMySQL releases the GIL during socket I/O, which is when actual DB races can occur, but this depends on PyMySQL implementation details.
**How to avoid:** Push total auth count well above max_sessions for a single VLAN (e.g., send 3000+ auths to a VLAN with max_sessions=2500). If the atomic UPDATE is NOT working, current_users will exceed max_users. Run the SQL assertion query immediately after the load test.
**Warning signs:** All 100 requests succeed AND `SELECT current_users FROM vlan_state` shows values well below what was expected — this means the daemon already reset counters. Time the assertion carefully.

### Pitfall 2: Daemon Poll Resets current_users Before Assertion
**What goes wrong:** Load test completes, tester runs SQL assertion, all current_users show 0 — appears to pass but actually the daemon's 30s poll ran first and reset counters from radacct (which has no sessions, since radtest/radclient does not create accounting records).
**Why it happens:** radtest and radclient only send Access-Request (auth) packets. They do NOT send Accounting-Start packets. The daemon reads radacct and finds 0 sessions, writes current_users=0, overwriting the hook's incremented values.
**How to avoid:** Either (a) assert immediately after load test before the next poll cycle, or (b) use a full accounting flow (Acct-Status-Type=Start) to populate radacct so the daemon computes non-zero current_users. Option (b) is needed for Success Criterion 3 (stale session test) anyway.
**Warning signs:** vlan_state shows current_users=0 for all VLANs immediately after 100 auths complete.

### Pitfall 3: Test Users Must Exist in FreeRADIUS Database
**What goes wrong:** Load test sends 100 radtest/radclient requests, all return Access-Reject because `loadtest001` through `loadtest100` are not in the `radcheck` table.
**Why it happens:** FreeRADIUS denies unknown users unless the `users` file or a module grants them by default. Without pre-created test users or a `DEFAULT Auth-Type := Accept` rule, all requests fail.
**How to avoid:** Pre-create test users in radcheck before running the load test. SQL script to insert 100 test users:
```sql
INSERT IGNORE INTO radius.radcheck (username, attribute, op, value)
SELECT CONCAT('loadtest', LPAD(n, 3, '0')), 'Cleartext-Password', ':=', 'testpass'
FROM (SELECT @row := @row + 1 AS n FROM information_schema.columns, (SELECT @row := 0) r LIMIT 100) nums;
```
**Warning signs:** radclient output shows `Access-Reject` for every request; FreeRADIUS radiusd.log shows "unknown user" or "no Auth-Type found."

### Pitfall 4: Prometheus Exporter Port Conflict
**What goes wrong:** `start_http_server(9100)` fails with `Address already in use` because node_exporter (Prometheus Node Exporter) uses port 9100 by default.
**Why it happens:** Port 9100 is the default for node_exporter. If the target server runs node_exporter, this conflicts.
**How to avoid:** Make the metrics port configurable via `MonitoringConfig.metrics_port` (default 9101 or another port). Check `ss -tlnp | grep 9100` before deployment.
**Warning signs:** daemon fails to start after adding Prometheus integration; error log shows `OSError: [Errno 98] Address already in use`.

### Pitfall 5: radclient Input File Formatting Errors
**What goes wrong:** radclient sends 1 packet instead of 100; all packets sent as a single malformed request.
**Why it happens:** radclient input file requires a blank line between logical packet groups. Missing blank lines cause radclient to concatenate all attributes into one packet.
**How to avoid:** Generate the input file programmatically and verify with `wc -l` and by inspecting the first few lines. Each 3-line packet block must be followed by an empty line.
**Warning signs:** radclient reports sending 1 packet; `-s` summary shows "1 Access-Request sent."

### Pitfall 6: MariaDB vs MySQL SHOW STATUS Differences
**What goes wrong:** `SHOW STATUS LIKE 'Max_used_connections'` returns unexpected values or syntax error.
**Why it happens:** STATE.md records this as a known concern: "MariaDB vs MySQL on target server — library dependency differs." MariaDB has this status variable but some variable names differ between versions.
**How to avoid:** Run `mysql --version` to confirm MariaDB vs MySQL; use `SHOW STATUS` without filter first to see all available variables, then pick the correct names.

---

## Code Examples

Verified patterns from official sources:

### radclient Parallel Load Test (100 auths)

```bash
# Source: https://www.freeradius.org/radiusd/man/radclient.html (radclient -p flag)
# Source: https://www.gnu.org/software/parallel/parallel_tutorial.html (xargs -P)

# Method A: radclient -p flag (single process, N parallel packets)
# -p 100: send 100 packets in parallel
# -q: quiet (suppress per-packet output)
# -s: statistics summary at end
# -x: debug output (remove for production test)
radclient -q -s -p 100 -f /tmp/load100.txt 127.0.0.1 auth testing123

# Method B: xargs -P (100 separate radtest processes, true OS-level parallelism)
seq 1 100 | xargs -P 100 -I{} \
    radtest "loadtest$(printf '%03d' {})" testpass 127.0.0.1 0 testing123 \
    2>&1 | tee /tmp/load_results.txt

# Count results
accept_count=$(grep -c "Access-Accept" /tmp/load_results.txt || true)
reject_count=$(grep -c "Access-Reject" /tmp/load_results.txt || true)
echo "Accept: $accept_count / Reject: $reject_count"
```

### MySQL Pool Status Check

```bash
# Source: https://dev.mysql.com/doc/refman/8.0/en/server-status-variables.html
mysql -u radius -p"${DB_PASS}" radius -e "
SHOW STATUS LIKE 'Max_used_connections';
SHOW STATUS LIKE 'Threads_connected';
SHOW STATUS LIKE 'Connection_errors_max_connections';
SHOW VARIABLES LIKE 'max_connections';
"
# Max_used_connections <= pool_size(10) + max_overflow(5) = 15 means pool was not exhausted
```

### VLAN Over-Assignment Assertion

```sql
-- Source: Standard SQL, verified against queries.py schema
SELECT
    vlan_id,
    vlan_name,
    current_users,
    max_users,
    CASE WHEN current_users > max_users THEN 'OVER-ASSIGNED' ELSE 'OK' END AS status
FROM rebalancer.vlan_state
ORDER BY vlan_id;

-- Final gate: must return 0
SELECT COUNT(*) AS violations
FROM rebalancer.vlan_state
WHERE current_users > max_users AND is_active = 1;
```

### Prometheus Metrics Exporter Module

```python
# Source: Context7 /prometheus/client_python (HIGH confidence)
# File: src/monitor/metrics.py

from prometheus_client import Counter, Gauge, start_http_server

VLAN_UTILIZATION = Gauge(
    'vlan_utilization',
    'Session utilization ratio per VLAN (current_users / max_users)',
    ['vlan_id', 'vlan_name'],
)

VLAN_AUTH_TOTAL = Counter(
    'vlan_auth_total',
    'Total RADIUS authentications assigned to each VLAN',
    ['vlan_id', 'vlan_name'],
)

def update_vlan_metrics(rows: list[dict]) -> None:
    """Update vlan_utilization gauge from vlan_state poll results."""
    for row in rows:
        vid = str(row['vlan_id'])
        vname = row.get('vlan_name', vid)
        max_u = row.get('max_users', 1) or 1
        VLAN_UTILIZATION.labels(vlan_id=vid, vlan_name=vname).set(
            row['current_users'] / max_u
        )

def start_metrics_server(port: int = 9101) -> None:
    """Start Prometheus scrape endpoint in a daemon thread."""
    start_http_server(port)
```

### Stale Session Simulation

```bash
# Source: radclient man page + FreeRADIUS radacct schema
# Seed radacct with active sessions (send Accounting-Start)
for i in $(seq 1 10); do
    printf "User-Name = staletest%03d\nAcct-Status-Type = Start\nAcct-Session-Id = staleid%03d\nNAS-IP-Address = 192.168.1.1\n\n" \
        "$i" "$i" | radclient 127.0.0.1 acct testing123
done

# Record baseline
mysql -u radius -p"${DB_PASS}" -e \
    "SELECT vlan_id, current_users FROM rebalancer.vlan_state;"

# Stop sending accounting updates (simulate AP reboot: no more Interim-Update packets)
# Wait for stale_session_threshold_seconds (set to 60 for test) + one poll interval (30s)
echo "Waiting 90 seconds for stale session expiry..."
sleep 90

# Verify: daemon should have excluded stale sessions from current_users
journalctl -u radius-rebalancer --since "3 minutes ago" \
    | grep '"event":"monitor.poll_complete"' | tail -3
```

### Prometheus Scrape Verification

```bash
# Source: Context7 /prometheus/client_python start_http_server example
curl -s http://localhost:9101/metrics | grep -E '^vlan_'
# Expected:
# vlan_auth_total{vlan_id="10",vlan_name="VLAN-Events-A"} 0.0
# vlan_auth_total{vlan_id="20",vlan_name="VLAN-Events-B"} 0.0
# vlan_utilization{vlan_id="10",vlan_name="VLAN-Events-A"} 0.0
# vlan_utilization{vlan_id="20",vlan_name="VLAN-Events-B"} 0.0
```

---

## State of the Art

| Old Approach | Current Approach | Impact |
|--------------|------------------|--------|
| Manual per-request radtest calls | `radclient -p N` parallel batch | Correct tool for bulk RADIUS load testing; single process, N in-flight |
| Polling application state via log scraping | `prometheus_client` + `/metrics` endpoint | Industry standard for daemon observability; integrates with Grafana without custom parsers |
| Long stale session threshold (5 min default) | Configurable threshold in `monitoring.toml` | Test with short threshold (60s), reset to 300s for production |

**Note on rlm_python threading:** FreeRADIUS 3.0.x marks rlm_python as `RLM_TYPE_THREAD_UNSAFE`. Requests are serialized by a module-level lock. FreeRADIUS 4.x (alpha) uses a new async architecture that changes this model entirely. This project targets FreeRADIUS 3.x (confirmed by STATE.md and existing code using `import radiusd`). The GIL serialization is not a bug — it is the expected behavior and the system is designed around it (the atomic UPDATE is the race guard, not Python threading).

---

## Open Questions

1. **MariaDB vs MySQL on target server**
   - What we know: STATE.md records this as a known concern from pre-Phase 3. `pymysql` works with both but library names differ in apt packages.
   - What's unclear: Whether the target server uses MySQL 8.x or MariaDB 10.x. `SHOW STATUS` variable names are slightly different between them.
   - Recommendation: Run `mysql --version` at the start of Phase 4 plan execution. Document the version in STATE.md. If MariaDB, add a note to install.sh about `libmariadb-dev`.

2. **Test user pre-creation in FreeRADIUS database**
   - What we know: radtest/radclient sends Access-Request; FreeRADIUS must authenticate the user against radcheck or an equivalent source.
   - What's unclear: Whether the target deployment already has test users configured, or whether the load test plan must include a SQL script to create them.
   - Recommendation: Include a SQL INSERT script in the load test plan (04-01) to create 100 `loadtest001`–`loadtest100` users in radcheck with Cleartext-Password. Mark them with a `loadtest-` comment prefix for easy cleanup.

3. **Prometheus port conflict with node_exporter**
   - What we know: Port 9100 is node_exporter default. The project should use a different port.
   - What's unclear: Whether node_exporter is installed on the target server.
   - Recommendation: Use port 9101 as default in `MonitoringConfig.metrics_port`. Make it configurable. Add `ss -tlnp | grep 9101` to the pre-deployment check in the plan.

4. **auth_rate counter location**
   - What we know: The Prometheus success criterion requires `auth_rate` counters. The daemon reads vlan_state (which has current_users but not an auth rate). The hook in vlan_balancer.py does not currently increment a Prometheus counter.
   - What's unclear: Whether `auth_rate` should be derived from vlan_state polling (rate of change of current_users over time, computed from two consecutive polls) or from a new counter incremented by the hook directly.
   - Recommendation: Derive it in the daemon from the poll: compute `delta_users = current_users_this_poll - current_users_last_poll` per VLAN, expose as a Gauge (not Counter). Alternatively, expose `current_users` directly as a Gauge and let Prometheus `rate()` compute the rate. This avoids adding a Prometheus dependency to the hook process. The simpler approach: `current_users` Gauge per VLAN (already readable from vlan_state) is sufficient — Prometheus can derive rate() over it. The `vlan_auth_total` Counter in the code example above would require the hook to import and update it, which adds FreeRADIUS-process coupling to prometheus_client. **Recommendation: use Gauge only in the daemon; skip Counter in the hook; mark this as a discretion decision for the planner.**

---

## Sources

### Primary (HIGH confidence)

- Context7 `/prometheus/client_python` — `start_http_server`, `Gauge`, `Counter`, `labels`, multiprocess mode
- https://www.freeradius.org/radiusd/man/radclient.html — radclient `-p` parallel flag, `-f` input file, `-q -s` flags
- https://dev.mysql.com/doc/refman/8.0/en/server-status-variables.html — `Max_used_connections`, `Threads_connected`, `Connection_errors_max_connections`
- Project source files — `src/db/engine.py` (pool_size=10, max_overflow=5), `src/models/config.py` (MonitoringConfig stale_session_threshold_seconds=300), `src/hook/vlan_balancer.py` (CLAIM_VLAN_SLOT, hash fallback), `src/monitor/poller.py` (AGGREGATE_SESSIONS_BY_VLAN + stale_threshold)

### Secondary (MEDIUM confidence)

- https://lists.freeradius.org/pipermail/freeradius-users/2020-January/097089.html — rlm_python GIL serialization, `RLM_TYPE_THREAD_UNSAFE` in 3.0.x, sequential auth processing; confirmed by Alan DeKok (FreeRADIUS maintainer)
- https://www.gnu.org/software/parallel/parallel_tutorial.html — `xargs -P` parallel process spawning
- https://manpages.debian.org/testing/freeradius-common/radclient.1.en.html — radclient input file format (blank line separator between packets)
- https://aacable.wordpress.com/2017/11/01/mikrotik-with-freeradiusmysql-dealing-with-stale-sessions-in-fr-part-5/ — stale session problem in FreeRADIUS (AP reboot scenario)

### Tertiary (LOW confidence)

- https://prometheus.github.io/client_python/ — HTTP exporting docs; consistent with Context7 findings (cross-verified, upgrading to MEDIUM)

---

## Metadata

**Confidence breakdown:**

- Standard stack: HIGH — radclient and prometheus-client are established tools with official documentation
- Architecture (load test patterns): MEDIUM — bash/xargs parallelism is well-documented; exact FreeRADIUS behavior under load is deployment-specific
- Pitfalls: MEDIUM — GIL serialization from official mailing list (FreeRADIUS maintainer); daemon/assertion timing pitfall from code analysis; others from general knowledge + cross-verification
- Prometheus integration: HIGH — Context7 source, official client library

**Research date:** 2026-03-02
**Valid until:** 2026-06-01 (radclient and prometheus-client are stable; FreeRADIUS 3.x API is not changing; bash patterns are permanent)
