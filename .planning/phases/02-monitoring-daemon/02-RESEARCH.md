# Phase 2: Monitoring Daemon - Research

**Researched:** 2026-02-24
**Domain:** Python polling daemon — APScheduler, FreeRADIUS radacct SQL, systemd lifecycle
**Confidence:** HIGH (core stack), MEDIUM (radacct VLAN join approach)

---

<phase_requirements>
## Phase Requirements

| ID | Description | Research Support |
|----|-------------|-----------------|
| MON-01 | Background daemon polls radacct for active sessions per VLAN at configurable interval (default 30s) | APScheduler BlockingScheduler with interval trigger; radacct query with acctstoptime IS NULL + radusergroup/radreply join |
| MON-02 | Daemon tracks bandwidth usage per VLAN from radacct interim-update octets | SUM(acctinputoctets) + SUM(acctoutputoctets) per VLAN; convert bytes to Mbps using acctinterval or poll window |
| MON-03 | Stale session detection and cleanup (sessions without AcctUpdateTime beyond configurable threshold) | acctupdatetime < NOW() - INTERVAL :threshold SECOND in WHERE filter |
| MON-04 | Threshold alerting via structured logs when VLAN exceeds configurable capacity percentage | Post-UPSERT check: if bandwidth_pct or session_pct >= warning_threshold_pct, emit structlog WARN event |
| MON-05 | VLAN exclusion mode — mark VLAN as out-of-rotation without service restart | SIGHUP handler sets a threading.Event flag; main loop re-calls load_config() and updates vlan_state.is_active accordingly |
| MON-06 | Daemon runs as systemd service with auto-restart and journal logging | systemd unit with Type=simple, Restart=on-failure, PYTHONUNBUFFERED=1; stdout captured by journald automatically |
| RATE-03 | Per-VLAN aggregate bandwidth tracked in monitoring service as input for selection algorithm | bandwidth_in_mbps + bandwidth_out_mbps written to vlan_state; bandwidth_pct = (total_mbps / max_bandwidth_mbps) * 100 |
</phase_requirements>

---

## Summary

Phase 2 builds the standalone monitoring daemon that polls the FreeRADIUS `radacct` table, aggregates active session counts and bandwidth per VLAN, and writes results into `rebalancer.vlan_state` (the table created in Phase 1). This is the component the Phase 3 auth hook reads from on every authentication request, so correctness and efficiency of the poll query is the most important concern.

The daemon uses **APScheduler 3.x BlockingScheduler** as the scheduler (not BackgroundScheduler — BlockingScheduler is appropriate when the scheduler IS the process). The polling loop runs as a single-threaded interval job with `max_instances=1` to prevent concurrent DB queries. Signal handling (SIGTERM, SIGINT, SIGHUP) is registered before `scheduler.start()`, which blocks.

The critical architectural question for Phase 2 is: **how does the daemon identify which VLAN each radacct session belongs to?** The auth hook (Phase 3) has not been built yet, so VLAN assignment is derived by joining `radacct.username` through `radusergroup` and `radgroupreply` where `Attribute = 'Tunnel-Private-Group-Id'`. The `groupname` column in `radacct` is NOT auto-populated by FreeRADIUS — it requires explicit accounting query configuration. Until Phase 3 populates it via the hook, the `radusergroup` join is the reliable approach.

systemd integration is achieved by running the process as `Type=simple` with stdout going to journald automatically. The project already uses structlog with `JSONRenderer` on stdout in production mode (`dev_mode=False`), which means all log output is structured JSON in journald. No python-systemd package is required.

**Primary recommendation:** Use APScheduler 3.x BlockingScheduler, poll radacct via a JOIN with radusergroup/radgroupreply to identify VLAN, UPSERT vlan_state with computed counters, and handle SIGHUP by setting a flag that triggers config reload between scheduler ticks.

---

## Standard Stack

### Core

| Library | Version | Purpose | Why Standard |
|---------|---------|---------|--------------|
| APScheduler | `>=3.10,<4.0` | Interval polling loop with misfire/overlap protection | Mature, stable 3.x API; 4.x is a complete rewrite with breaking changes — not appropriate for this use case |
| SQLAlchemy | `>=2.0` (already in project) | DB connection pool, query execution | Already in pyproject.toml; reuse `create_db_engine()` from Phase 1 |
| structlog | `>=25.0` (already in project) | Structured JSON logging, alerts | Already configured in Phase 1 with `configure_logging()`; stdout captured by journald |

### Supporting

| Library | Version | Purpose | When to Use |
|---------|---------|---------|-------------|
| `signal` (stdlib) | Python 3.11 stdlib | SIGTERM, SIGINT, SIGHUP handlers | Always — no external dependency needed |
| `threading` (stdlib) | Python 3.11 stdlib | `threading.Event` for SIGHUP reload flag | Use `threading.Event` as the flag; do NOT use `threading.Lock` inside signal handlers |

### Alternatives Considered

| Instead of | Could Use | Tradeoff |
|------------|-----------|----------|
| APScheduler 3.x BlockingScheduler | `schedule` library | `schedule` has no built-in misfire/overlap protection; APScheduler 3.x is more robust for production |
| APScheduler 3.x BlockingScheduler | APScheduler 4.x | APScheduler 4.x is a full rewrite with async-first API, new data model (Task/Schedule/Job split), breaking changes; 3.x is stable and appropriate |
| APScheduler 3.x BlockingScheduler | `threading.Timer` loop | More complex to implement misfire protection, coalescing, and graceful shutdown |
| stdout to journald (automatic) | `python-systemd` JournaldLogHandler | python-systemd requires `libsystemd-dev` system package; stdout capture is simpler and sufficient |

**Installation:**
```bash
pip install "apscheduler>=3.10,<4.0"
```

Add to `pyproject.toml`:
```toml
[project]
dependencies = [
    "sqlalchemy>=2.0",
    "pymysql>=1.1",
    "pydantic>=2.0",
    "pydantic-settings>=2.0",
    "structlog>=25.0",
    "apscheduler>=3.10,<4.0",   # <-- add this
]
```

---

## Architecture Patterns

### Recommended Project Structure

Phase 2 adds one new module:
```
src/
├── config/         # (existing) load_config()
├── db/             # (existing) engine, queries, schema
├── logging_setup/  # (existing) configure_logging()
├── models/         # (existing) AppConfig, VLANConfig
└── monitor/        # NEW
    ├── __init__.py
    ├── daemon.py   # BlockingScheduler setup, signal handlers, main()
    └── poller.py   # poll_and_update(): radacct query + vlan_state UPSERT
```

A top-level entry point is also needed:
```
src/
└── monitor/
    └── daemon.py   # contains if __name__ == "__main__": main()
```

The systemd ExecStart points directly to the Python interpreter: `ExecStart=/path/to/venv/bin/python -m src.monitor.daemon` or via a console_scripts entry point.

### Pattern 1: BlockingScheduler Daemon with Signal Handling

**What:** BlockingScheduler runs in the main thread. Signal handlers are registered before `scheduler.start()`. SIGTERM/SIGINT call `scheduler.shutdown(wait=True)`. SIGHUP sets a `threading.Event` that the poll job checks at the start of each tick.

**When to use:** When the scheduler IS the process (daemon mode, systemd service). BlockingScheduler is the correct choice — BackgroundScheduler is for embedding in an application that has other work to do.

**Example:**
```python
# Source: APScheduler 3.x docs + Python signal stdlib
import signal
import threading
from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.executors.pool import ThreadPoolExecutor

_reload_flag = threading.Event()

def handle_sigterm(signum, frame):
    # Signal-safe: only call scheduler.shutdown()
    scheduler.shutdown(wait=True)

def handle_sigint(signum, frame):
    scheduler.shutdown(wait=False)

def handle_sighup(signum, frame):
    # Signal-safe: set a flag, NOT file I/O or locks
    _reload_flag.set()

scheduler = BlockingScheduler(
    executors={"default": ThreadPoolExecutor(max_workers=1)},
    job_defaults={"max_instances": 1, "coalesce": True},
)
scheduler.add_job(
    poll_and_update,
    "interval",
    seconds=30,
    id="radacct_poll",
    replace_existing=True,
    args=[engine, config, _reload_flag],
)

signal.signal(signal.SIGTERM, handle_sigterm)
signal.signal(signal.SIGINT, handle_sigint)
signal.signal(signal.SIGHUP, handle_sighup)

scheduler.start()  # blocks until shutdown()
```

### Pattern 2: radacct Aggregation Query (VLAN Join)

**What:** A single SQL query joins `radacct` with `radusergroup` and `radgroupreply` to count active (non-stale) sessions and sum octets per VLAN ID. `acctstoptime IS NULL` identifies open sessions; `acctupdatetime > NOW() - INTERVAL :stale_threshold SECOND` excludes stale sessions.

**Critical context:** The `groupname` column in `radacct` is NOT automatically populated by FreeRADIUS. It requires explicit configuration of the accounting SQL queries in FreeRADIUS (which is out of scope until Phase 3/4 and would require modifying FreeRADIUS config). Therefore, the join goes through `radusergroup` (which maps `username` to `groupname`) and `radgroupreply` (which maps `groupname` to VLAN ID via `Tunnel-Private-Group-Id`).

**When to use:** Every poll tick. This query replaces the entire vlan_state for active VLANs.

**Example:**
```sql
-- Source: FreeRADIUS schema analysis + project design
-- Count active non-stale sessions and sum octets per VLAN
SELECT
    CAST(rgr.value AS UNSIGNED)       AS vlan_id,
    COUNT(ra.radacctid)               AS session_count,
    SUM(ra.acctinputoctets)           AS total_input_bytes,
    SUM(ra.acctoutputoctets)          AS total_output_bytes
FROM radius.radacct ra
JOIN radius.radusergroup rug
    ON ra.username = rug.username
JOIN radius.radgroupreply rgr
    ON rug.groupname = rgr.groupname
   AND rgr.attribute = 'Tunnel-Private-Group-Id'
WHERE
    ra.acctstoptime IS NULL                        -- session not closed
    AND ra.acctupdatetime > NOW() - INTERVAL :stale_threshold SECOND
GROUP BY
    CAST(rgr.value AS UNSIGNED)
```

**Note:** This join is read-only against the FreeRADIUS `radius` database. No writes to `radius.*`.

### Pattern 3: vlan_state UPSERT with Computed Metrics

**What:** After the aggregation query, for each VLAN in config, write the computed session count and bandwidth into `rebalancer.vlan_state`. VLANs with zero sessions (not returned by the aggregation query) get zeroed out. VLANs marked excluded (`is_active = 0`) in config are written as inactive.

**Example:**
```sql
-- Source: Project queries.py pattern (Phase 1), extended for monitoring
INSERT INTO rebalancer.vlan_state (
    vlan_id, vlan_name, current_users, max_users,
    bandwidth_in_mbps, bandwidth_out_mbps, bandwidth_pct,
    max_bandwidth_mbps, warning_threshold_pct, priority, is_active
) VALUES (
    :vlan_id, :vlan_name, :current_users, :max_users,
    :bandwidth_in_mbps, :bandwidth_out_mbps, :bandwidth_pct,
    :max_bandwidth_mbps, :warning_threshold_pct, :priority, :is_active
)
ON DUPLICATE KEY UPDATE
    current_users      = VALUES(current_users),
    bandwidth_in_mbps  = VALUES(bandwidth_in_mbps),
    bandwidth_out_mbps = VALUES(bandwidth_out_mbps),
    bandwidth_pct      = VALUES(bandwidth_pct),
    is_active          = VALUES(is_active)
```

**Bandwidth Mbps calculation:** `bandwidth_in_mbps = (total_input_bytes * 8) / (poll_interval_seconds * 1_000_000)`. This gives average Mbps over the poll window, using octet values from the latest interim-update packets. `bandwidth_pct = ((in_mbps + out_mbps) / max_bandwidth_mbps) * 100`, capped at 100.

**VALUES() compatibility:** VALUES() in ON DUPLICATE KEY UPDATE is deprecated in MySQL 8.0.20+ but NOT in MariaDB 10.x. Phase 1 already uses this pattern. Maintain consistency — do not use the MySQL 8.0.19+ alias syntax as MariaDB does not support it.

### Pattern 4: SIGHUP Config Reload

**What:** The poll job checks `_reload_flag.is_set()` at the start of each tick. If set, call `load_config()` again, update the local config reference, sync is_active flags to DB, clear the flag.

**When to use:** When operator edits `vlans.toml` (adding `active = false` or similar field) and sends `kill -HUP <pid>` or `systemctl kill --signal=HUP radius-rebalancer`.

**Implementation constraint:** SIGHUP handler MUST only set a flag. Do NOT call `load_config()` or any I/O inside the handler itself — that can deadlock with Python's import lock or stdlib I/O operations.

```python
# In poll_and_update():
def poll_and_update(engine, config_ref, reload_flag):
    if reload_flag.is_set():
        new_config = load_config()   # safe here — outside signal handler
        config_ref[0] = new_config   # use a list as a mutable container
        reload_flag.clear()
        log.info("daemon.config_reloaded")
    # ... rest of poll logic
```

**Config extension needed:** The `VLANConfig` model in `src/models/config.py` needs an `active: bool = True` field to support exclusion without code changes. Operator sets `active = false` in `vlans.toml` and sends SIGHUP.

### Anti-Patterns to Avoid

- **Calling load_config() inside the SIGHUP signal handler:** Causes deadlock via Python's import lock and stdlib I/O. Set a flag only.
- **Using threading.Lock inside any signal handler:** Can deadlock. Signal handlers must be lock-free.
- **Using BackgroundScheduler instead of BlockingScheduler:** BackgroundScheduler runs the scheduler in a daemon thread — the main thread would exit immediately unless you add a `while True: sleep(1)` loop. BlockingScheduler is cleaner for a standalone daemon.
- **APScheduler 4.x:** The API is completely different (add_schedule not add_job, async-first, data store redesign). Stick with 3.x for this project.
- **Querying radacct.groupname directly:** This column is blank by default unless FreeRADIUS accounting SQL queries are customized. Use the radusergroup JOIN instead.
- **Converting octets to Mbps without a time window:** Raw octet values from radacct are cumulative for the session, not per-interval. Use `acctinputoctets / acctsessiontime` to get rate, or average over the poll interval.

---

## Don't Hand-Roll

| Problem | Don't Build | Use Instead | Why |
|---------|-------------|-------------|-----|
| Interval scheduling with misfire protection | Custom `threading.Timer` loop | APScheduler 3.x `BlockingScheduler` | Misfire detection, coalescing, max_instances=1, graceful shutdown are built in |
| Overlap prevention (slow DB query) | Manual lock around job function | `job_defaults={"max_instances": 1}` in APScheduler | APScheduler tracks running instances and drops/coalesces misfires automatically |
| Daemon lifecycle (auto-restart on crash) | Python daemonize + PID files | systemd `Restart=on-failure` | systemd provides restart, logging, dependency ordering, socket activation — no code needed |
| Log delivery to journald | `python-systemd` JournaldLogHandler | `PYTHONUNBUFFERED=1` + stdout | systemd captures stdout/stderr automatically; structlog already writes JSON to stdout in production mode |

**Key insight:** APScheduler's `max_instances=1` is the critical setting. Without it, if one poll tick takes longer than 30s (slow DB query, lock contention), the next tick fires in a concurrent thread, creating two overlapping DB writers. `max_instances=1` drops the second execution (treated as a misfire).

---

## Common Pitfalls

### Pitfall 1: acctstoptime IS NULL Not Sufficient for Active Sessions
**What goes wrong:** NAS devices (APs, switches) sometimes fail to send Accounting-Stop packets (power loss, crash, reboot). Sessions appear open in radacct indefinitely because `acctstoptime` is never set.
**Why it happens:** RADIUS accounting relies on NAS sending Stop packets. If the NAS dies, no Stop is sent.
**How to avoid:** Always combine `acctstoptime IS NULL AND acctupdatetime > NOW() - INTERVAL :threshold SECOND`. This is the stale session protection from MON-03. The threshold should be configurable (e.g., default `300` seconds = 5 minutes, meaning if no interim-update in 5 minutes, exclude from count).
**Warning signs:** VLAN session counts don't drop even after an event ends or APs are rebooted.

### Pitfall 2: Python stdout Buffering Swallows Logs in systemd
**What goes wrong:** journalctl shows no output from the daemon even though the process is running.
**Why it happens:** Python buffers stdout (4KB block buffer) when not connected to a terminal. systemd captures stdout, but buffered output isn't flushed until the buffer fills or the process exits.
**How to avoid:** Set `Environment=PYTHONUNBUFFERED=1` in the systemd unit file. Alternatively, run Python with `-u` flag: `ExecStart=/usr/bin/python3 -u -m src.monitor.daemon`.
**Warning signs:** Logs appear in batches or only when the daemon crashes.

### Pitfall 3: SIGHUP Handler Doing I/O — Deadlock
**What goes wrong:** Daemon hangs after receiving SIGHUP. No logs after the hang.
**Why it happens:** Signal handlers in Python run on the main thread and can interrupt any Python bytecode, including file I/O locks held by the logging or config loader. Calling `open()` or `json.loads()` inside a signal handler can deadlock against Python's internal import lock.
**How to avoid:** SIGHUP handler only sets a `threading.Event`. Config reload happens in the poll job function before the next query.
**Warning signs:** `systemctl kill --signal=HUP` causes the process to stop responding.

### Pitfall 4: APScheduler 4.x Imported Instead of 3.x
**What goes wrong:** `from apscheduler.schedulers.blocking import BlockingScheduler` raises ImportError. OR the scheduler starts but `add_job()` behaves differently (it creates one-off jobs in 4.x).
**Why it happens:** `pip install apscheduler` installs the latest version, which is 4.x (completely rewritten API). PyPI description page notes this is a "partial rewrite".
**How to avoid:** Pin to `apscheduler>=3.10,<4.0` in `pyproject.toml`. Verify with `python -c "import apscheduler; print(apscheduler.__version__)"` — must start with `3.`.
**Warning signs:** ImportError on BlockingScheduler, or `add_schedule()` instead of `add_job()` in examples.

### Pitfall 5: VLANs Not in radusergroup Return Zero and Get Wiped
**What goes wrong:** A VLAN exists in config but has no users assigned via radusergroup yet. The aggregation query returns no row for that VLAN. The UPSERT loop writes `current_users=0` and `is_active=1`. This is correct behavior, but if the logic naively skips VLANs with no aggregation result, those VLANs' counters go stale.
**How to avoid:** The poll function must iterate over ALL configured VLANs, not just those returned by the aggregation query. Use a dict keyed by vlan_id from the aggregation result, then write each configured VLAN with zero as the default.
**Warning signs:** VLANs that become empty appear to have stale session counts.

### Pitfall 6: Octets to Mbps Conversion Error
**What goes wrong:** bandwidth_pct shows values like 0.003% or 800000% — wrong scale.
**Why it happens:** `acctinputoctets` is bytes. To get Mbps: `(bytes * 8) / 1_000_000`. Dividing by poll interval gives average Mbps over the window. Forgetting the `* 8` gives Mbytes/s not Mbits/s; forgetting `/ 1_000_000` gives bits/s not Mbits/s.
**How to avoid:** Use named constants. `BITS_PER_BYTE = 8; BITS_PER_MEGABIT = 1_000_000`. Formula: `mbps = (total_bytes * BITS_PER_BYTE) / BITS_PER_MEGABIT`.
**Warning signs:** All VLANs show 0% bandwidth or absurdly high values.

---

## Code Examples

### BlockingScheduler Daemon Entry Point

```python
# Source: APScheduler 3.x docs (https://apscheduler.readthedocs.io/en/3.x/userguide.html)
# src/monitor/daemon.py
import signal
import threading
import structlog
from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.executors.pool import ThreadPoolExecutor

from src.config.loader import load_config
from src.db.engine import create_db_engine
from src.db.schema import ensure_schema, sync_vlans_from_config
from src.logging_setup.setup import configure_logging
from src.monitor.poller import poll_and_update

log = structlog.get_logger(__name__)

_reload_flag = threading.Event()

def main():
    config = load_config()
    configure_logging(config.logging)
    engine = create_db_engine(config.database)
    ensure_schema(engine)
    sync_vlans_from_config(engine, config.vlans)

    config_ref = [config]  # mutable container for SIGHUP reload

    scheduler = BlockingScheduler(
        executors={"default": ThreadPoolExecutor(max_workers=1)},
        job_defaults={"max_instances": 1, "coalesce": True, "misfire_grace_time": 15},
    )
    scheduler.add_job(
        poll_and_update,
        "interval",
        seconds=config.monitoring.poll_interval_seconds,  # default 30
        id="radacct_poll",
        replace_existing=True,
        args=[engine, config_ref, _reload_flag],
    )

    def handle_sigterm(signum, frame):
        log.info("daemon.sigterm_received")
        scheduler.shutdown(wait=True)

    def handle_sigint(signum, frame):
        scheduler.shutdown(wait=False)

    def handle_sighup(signum, frame):
        _reload_flag.set()  # flag only — no I/O here

    signal.signal(signal.SIGTERM, handle_sigterm)
    signal.signal(signal.SIGINT, handle_sigint)
    signal.signal(signal.SIGHUP, handle_sighup)

    log.info("daemon.started", poll_interval=config.monitoring.poll_interval_seconds)
    scheduler.start()  # blocks here

if __name__ == "__main__":
    main()
```

### radacct Aggregation Query

```python
# Source: FreeRADIUS MySQL schema + project SQL conventions
from sqlalchemy import text

AGGREGATE_SESSIONS_BY_VLAN = text("""
    SELECT
        CAST(rgr.value AS UNSIGNED)            AS vlan_id,
        COUNT(ra.radacctid)                    AS session_count,
        COALESCE(SUM(ra.acctinputoctets), 0)   AS total_input_bytes,
        COALESCE(SUM(ra.acctoutputoctets), 0)  AS total_output_bytes
    FROM radius.radacct ra
    JOIN radius.radusergroup rug
        ON ra.username = rug.username
    JOIN radius.radgroupreply rgr
        ON rug.groupname = rgr.groupname
       AND rgr.attribute = 'Tunnel-Private-Group-Id'
    WHERE
        ra.acctstoptime IS NULL
        AND ra.acctupdatetime > NOW() - INTERVAL :stale_threshold SECOND
    GROUP BY
        CAST(rgr.value AS UNSIGNED)
""")
```

### vlan_state Update UPSERT (runtime fields only)

```python
# Source: Project queries.py pattern (Phase 1), extended for poll results
UPDATE_VLAN_STATE_COUNTERS = text("""
    INSERT INTO rebalancer.vlan_state (
        vlan_id, vlan_name, current_users, max_users,
        bandwidth_in_mbps, bandwidth_out_mbps, bandwidth_pct,
        max_bandwidth_mbps, warning_threshold_pct, priority, is_active
    ) VALUES (
        :vlan_id, :vlan_name, :current_users, :max_users,
        :bandwidth_in_mbps, :bandwidth_out_mbps, :bandwidth_pct,
        :max_bandwidth_mbps, :warning_threshold_pct, :priority, :is_active
    )
    ON DUPLICATE KEY UPDATE
        current_users      = VALUES(current_users),
        bandwidth_in_mbps  = VALUES(bandwidth_in_mbps),
        bandwidth_out_mbps = VALUES(bandwidth_out_mbps),
        bandwidth_pct      = VALUES(bandwidth_pct),
        is_active          = VALUES(is_active)
""")
```

### Threshold Alert Logging

```python
# Source: structlog docs + project logging pattern
def check_and_alert(log, vlan: VLANConfig, current_users: int, bandwidth_pct: float):
    session_pct = (current_users / vlan.max_sessions) * 100 if vlan.max_sessions else 0
    if session_pct >= vlan.warning_threshold_pct:
        log.warning(
            "vlan.threshold_exceeded",
            vlan_id=vlan.vlan_id,
            vlan_name=vlan.name,
            current_users=current_users,
            max_users=vlan.max_sessions,
            session_pct=round(session_pct, 1),
            bandwidth_pct=round(bandwidth_pct, 1),
            warning_threshold_pct=vlan.warning_threshold_pct,
        )
```

### systemd Unit File

```ini
# /etc/systemd/system/radius-rebalancer.service
[Unit]
Description=RADIUS VLAN Rebalancer Monitoring Daemon
After=network.target mysql.service
Wants=mysql.service

[Service]
Type=simple
User=radius
WorkingDirectory=/opt/radius-rebalancer
ExecStart=/opt/radius-rebalancer/venv/bin/python -m src.monitor.daemon
Restart=on-failure
RestartSec=5s

# Disable Python's stdout buffering so logs appear immediately in journald
Environment=PYTHONUNBUFFERED=1

# Structlog writes JSON to stdout; systemd captures it automatically
StandardOutput=journal
StandardError=journal
SyslogIdentifier=radius-rebalancer

[Install]
WantedBy=multi-user.target
```

### Config Model Extension for MON-05

```python
# Extend src/models/config.py to support monitoring settings
class MonitoringConfig(BaseModel):
    poll_interval_seconds: int = 30
    stale_session_threshold_seconds: int = 300  # 5 minutes

class VLANConfig(BaseModel):
    vlan_id: int
    name: str
    max_sessions: int
    max_bandwidth_mbps: float
    warning_threshold_pct: int
    priority: int = 1
    active: bool = True  # NEW: set False to exclude VLAN without restart

class AppConfig(BaseModel):
    database: DatabaseConfig
    vlans: list[VLANConfig]
    logging: LoggingConfig
    monitoring: MonitoringConfig = MonitoringConfig()  # NEW: defaults work
```

---

## State of the Art

| Old Approach | Current Approach | When Changed | Impact |
|--------------|------------------|--------------|--------|
| APScheduler 4.x `add_schedule()` | APScheduler 3.x `add_job()` | 4.x is 2023+ rewrite | 4.x has completely different API — use 3.x for this project |
| `python-systemd` JournaldLogHandler | stdout → journald automatically | systemd 200+ (2013) | No system package dependency needed |
| `VALUES()` in ON DUPLICATE KEY UPDATE | Row alias syntax in MySQL 8.0.19+ | MySQL 8.0.20 deprecation | MariaDB 10.x still uses VALUES() — keep existing pattern for compatibility |
| Polling radacct.groupname | JOIN radusergroup + radgroupreply | Always (groupname is blank by default) | Must join through radusergroup to identify VLAN per session |

**Deprecated/outdated:**
- `APScheduler 4.x add_job()`: In 4.x `add_job()` creates one-off runs; use `add_schedule()` for recurring. But this project uses 3.x, so `add_job()` with interval trigger is correct.
- `StandardOutput=syslog`: Older unit files used syslog; use `StandardOutput=journal` for modern systemd (systemd 236+).

---

## Open Questions

1. **VLANs identified by groupname in radusergroup vs. directly in radreply**
   - What we know: `radusergroup` maps username to groupname; `radgroupreply` maps groupname to Tunnel-Private-Group-Id. Some deployments write VLAN directly to `radreply` per-user rather than via group membership.
   - What's unclear: Which approach does this specific deployment use? If VLAN is in `radreply` per-user (not `radgroupreply`), the join changes.
   - Recommendation: Write the query to join BOTH paths with UNION or LEFT JOIN and COALESCE. Primary plan: radusergroup + radgroupreply. If that returns zero rows after deployment, check radreply as fallback. Document both join paths in `queries.py` comments.

2. **MonitoringConfig section in TOML**
   - What we know: AppConfig currently has `database`, `vlans`, `logging` sections. `monitoring` is a new section.
   - What's unclear: Does adding `monitoring` to `AppConfig` require a new `monitoring.toml` file or can it be added to an existing file?
   - Recommendation: Add `[monitoring]` section to `logging.toml` or create a new `monitoring.toml`. The simplest approach is a new `monitoring.toml` (consistent with the split-file pattern from Phase 1), adding it to `config_files` dict in `loader.py`.

3. **Bandwidth Mbps calculation window**
   - What we know: `acctinputoctets` is cumulative for the session, not the last interval. Using raw SUM gives total data transferred by all active sessions since they started, not throughput in the last 30s.
   - What's unclear: Is cumulative total bytes or instantaneous throughput the right signal for capacity planning?
   - Recommendation: Use `SUM(acctinputoctets) / SUM(acctsessiontime)` to get average bytes/second per VLAN across all sessions, then convert to Mbps. This gives a load signal proportional to how hard the VLAN is being used, which is the right input for Phase 3's selection algorithm. Document the formula clearly.

---

## Sources

### Primary (HIGH confidence)
- [APScheduler 3.x User Guide](https://apscheduler.readthedocs.io/en/3.x/userguide.html) — BlockingScheduler, add_job, max_instances, coalesce, signal handling
- [FreeRADIUS MySQL Schema](https://github.com/FreeRADIUS/freeradius-server/blob/master/raddb/mods-config/sql/main/mysql/schema.sql) — radacct column names, types, indexes
- [Python signal stdlib docs](https://docs.python.org/3/library/signal.html) — SIGHUP handling, thread safety constraints
- Phase 1 source code (`src/db/queries.py`, `src/db/schema.py`) — UPSERT pattern already established; VALUES() already used
- Phase 1 source code (`src/models/config.py`) — AppConfig structure to extend

### Secondary (MEDIUM confidence)
- [FreeRADIUS groupname blank in radacct thread](https://freeradius-users.freeradius.narkive.com/43n5RLar/why-is-groupname-field-blank-in-radacct) — groupname not auto-populated confirmed
- [Thomas Stringer - Logging to systemd in Python](https://trstringer.com/systemd-logging-in-python/) — systemd unit file pattern, PYTHONUNBUFFERED=1
- [python-systemd-tutorial unit file](https://github.com/torfsen/python-systemd-tutorial/blob/master/python_demo_service.service) — unit file reference with Type=notify vs Type=simple
- [MySQL 8.0 VALUES() deprecation](https://dev.mysql.com/worklog/task/?id=13325) — deprecation confirmed; MariaDB 10.x still uses VALUES()

### Tertiary (LOW confidence)
- [Medium: Keep Your Python Running with SIGHUP](https://medium.com/@snnapys-devops/keep-your-python-running-reloading-configuration-on-the-fly-with-sighup-8cac1179c24d) — flag pattern recommended (consistent with Python stdlib docs)

---

## Metadata

**Confidence breakdown:**
- Standard stack (APScheduler 3.x, BlockingScheduler): HIGH — official docs confirm API, version pinning verified
- Architecture (poll query + UPSERT flow): HIGH — consistent with Phase 1 patterns, schema is authoritative
- radacct VLAN join via radusergroup: MEDIUM — confirmed groupname is blank by default; join path depends on deployment's radusergroup usage
- Pitfalls (stale sessions, stdout buffering, SIGHUP): HIGH — all independently verified via official docs and mailing list

**Research date:** 2026-02-24
**Valid until:** 2026-03-24 (APScheduler 3.x is stable; FreeRADIUS schema is stable)
