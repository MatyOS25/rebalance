# Stack Research

**Domain:** FreeRADIUS VLAN rebalancing backend service
**Researched:** 2026-02-24
**Confidence:** MEDIUM (core stack HIGH, FreeRADIUS hook threading concerns require validation)

## Recommended Stack

### Core Technologies

| Technology | Version | Purpose | Why Recommended |
|------------|---------|---------|-----------------|
| Python | 3.12 | Runtime for both hook script and monitoring daemon | Default on Ubuntu 24.04 LTS; mysqlclient 2.2.x requires >=3.10; good balance of LTS support and performance. Python 3.13 is too new for production Linux deployments. |
| mysqlclient | 2.2.8 | MySQL access from Python | C-extension driver — 4-5x faster than pure-Python PyMySQL or mysql-connector-python in benchmarks. Required for a service that writes VLAN assignments per every authentication event. |
| DBUtils (PooledDB) | 3.1.2 | Thread-safe connection pooling over mysqlclient | Pooled connections across threads without per-auth connection overhead; DB-API 2 compatible with mysqlclient; avoids the "too many connections" failure mode under burst load. |
| structlog | 25.5.0 | Structured logging | Production-grade JSON logging with context binding (VLAN ID, user, event). Standard library `logging` has no structured context; structlog integrates with it cleanly while adding key=value or JSON output. |
| prometheus-client | 0.24.1 | Metrics exposure for monitoring daemon | Official Prometheus Python client. Exposes VLAN utilization, auth rate, rebalance event counters as Prometheus metrics scraped by Grafana. Zero-dependency approach — start_http_server() is enough. |
| tomllib (stdlib) | Python 3.11+ built-in | Configuration file parsing | Built into Python 3.11+; no extra dependency for TOML config files. For Python <3.11, use tomli 2.x as drop-in. TOML is more expressive than INI and cleaner than YAML for nested config (VLAN definitions, thresholds). |

### FreeRADIUS Integration Strategy

**Critical architectural decision:** How the Python code is invoked by FreeRADIUS.

There are three options with very different performance characteristics:

| Approach | How It Works | Performance | Verdict |
|----------|-------------|-------------|---------|
| `rlm_exec` (external script) | FreeRADIUS forks a new process per auth event | Very slow — FreeRADIUS docs explicitly warn this will make the server unresponsive under load | **Do NOT use** |
| `rlm_python` (embedded interpreter) | Python runs inside FreeRADIUS process via rlm_python module | GIL causes serialization issues; v3.0.x was THREAD_UNSAFE; v3.1.x improved but still limited concurrency | **Use with caution — keep hook code minimal** |
| MySQL-only hook (no Python in FreeRADIUS) | FreeRADIUS post-auth writes to MySQL via rlm_sql; Python daemon reads and reacts | Hook is pure SQL (fast, no GIL), daemon is independent Python service | **Preferred architecture for this project** |

**Recommended approach: MySQL-mediated hook.** FreeRADIUS post-auth uses `rlm_sql` (already present in daloRADIUS setups) to query the rebalancer's VLAN assignment table. The Python service writes assignments to MySQL; FreeRADIUS reads them via SQL query. This eliminates rlm_python GIL concerns entirely.

If direct rlm_python integration is required (e.g., to implement logic that can't be expressed in SQL), keep the hook script to under 5ms of pure computation — do all heavy work in the separate monitoring daemon.

### Supporting Libraries

| Library | Version | Purpose | When to Use |
|---------|---------|---------|-------------|
| APScheduler | 3.11.x | Periodic task scheduling in monitoring daemon | Drives the VLAN health polling loop (every N seconds). BackgroundScheduler variant runs in a thread inside the daemon process. Use interval triggers for polling, not cron, to avoid drift. |
| tomli | 2.2.x | TOML parsing on Python <3.11 | Only needed if deployment target runs Python 3.10 (Ubuntu 22.04 default). On Python 3.12 (Ubuntu 24.04), use stdlib tomllib instead. |
| python-dotenv | 1.x | Secrets from environment / .env file | For MySQL credentials — keep DB password out of the TOML config file. Minimal; loads .env into `os.environ`. |

### Development Tools

| Tool | Purpose | Notes |
|------|---------|-------|
| pytest | Test runner | Standard Python test framework; use pytest-mock for mocking MySQL calls |
| pytest-mock | Mock MySQL calls in tests | Avoids needing a real MySQL server for unit tests of balancing logic |
| black | Code formatter | Enforces consistent style; run in CI |
| mypy | Static type checking | Run against hook script and daemon; catches config schema errors early |
| systemd unit file | Process management | Run the monitoring daemon as a systemd service (Type=simple, Restart=on-failure). No supervisor or Docker needed — systemd is already present on the Linux target. |

## Installation

```bash
# System-level (Ubuntu 24.04)
sudo apt install python3.12 python3.12-venv python3-dev default-libmysqlclient-dev build-essential

# Create virtualenv
python3.12 -m venv /opt/radius-rebalancer/venv
source /opt/radius-rebalancer/venv/bin/activate

# Core runtime dependencies
pip install mysqlclient==2.2.8 DBUtils==3.1.2 structlog==25.5.0 prometheus-client==0.24.1 APScheduler==3.11.2 python-dotenv

# Dev dependencies
pip install pytest pytest-mock black mypy
```

## Alternatives Considered

| Recommended | Alternative | When to Use Alternative |
|-------------|-------------|-------------------------|
| mysqlclient 2.2.8 | PyMySQL 1.x | If C compiler unavailable at install time (e.g., locked-down Docker image). Pure-Python but 4-5x slower under load. |
| mysqlclient 2.2.8 | mysql-connector-python 9.x | If Oracle official support is a requirement. Benchmarks show ~4x slower than mysqlclient for high-throughput workloads. |
| mysqlclient + DBUtils | SQLAlchemy 2.x Core | If the codebase grows complex enough to benefit from query building. Adds unnecessary abstraction overhead for this use case — raw SQL queries against known FreeRADIUS schema are clearer and faster. |
| APScheduler | asyncio + asyncio.sleep loop | If adopting full async architecture. Pure asyncio daemon is viable but adds complexity (aiomysql driver, async context managers). Stick with threaded APScheduler + sync mysqlclient unless async is needed elsewhere. |
| systemd | Supervisor / PM2 | If the team has existing Supervisor infrastructure. systemd is present on every modern Linux server and handles restart, journald logging, and dependency ordering natively. |
| tomllib (stdlib) | PyYAML / python-dotenv config | YAML indentation errors cause silent misconfigs. TOML is stricter, has native Python 3.11+ support, and maps naturally to nested VLAN configuration. |
| rlm_python (minimal hook) | rlm_exec (fork per auth) | Never: rlm_exec is documented as making FreeRADIUS unresponsive under load. FreeRADIUS docs explicitly warn against it for live systems. |

## What NOT to Use

| Avoid | Why | Use Instead |
|-------|-----|-------------|
| `rlm_exec` for VLAN assignment | FreeRADIUS official docs state it "can cause the server to become unresponsive under load" — forks a new process for every auth event. At 10,000 concurrent users this will collapse the RADIUS server. | MySQL-mediated hook via rlm_sql, or minimal rlm_python |
| mysql-connector-python (pure Python mode) | ~4-5x slower than mysqlclient in benchmarks. The C extension mode requires the same native libs as mysqlclient anyway. | mysqlclient |
| PyMySQL for the hot path | Pure Python — no C extension. Fast enough for low-throughput scripts, not for a service processing thousands of auth events. | mysqlclient |
| asyncio + aiomysql (unless full async) | Adds async complexity without benefit if the rest of the daemon is synchronous. asyncmy (Cython-based) is the async choice if async is adopted, not aiomysql. | Sync mysqlclient + DBUtils thread pool |
| Direct database polling from the rlm_python hook | Opening a new MySQL connection inside the FreeRADIUS hook on every auth event causes connection exhaustion. Connection pool lives in the monitoring daemon, not the hook. | Pre-computed VLAN assignment table that hook queries with a single fast SELECT |
| SQLAlchemy ORM | Adds a significant abstraction layer for an app whose only data model is the FreeRADIUS schema. Migrations, sessions, and ORM overhead not justified. | Raw SQL with mysqlclient cursor |

## Stack Patterns by Variant

**If FreeRADIUS version is 3.x (daloRADIUS typical):**
- Use rlm_python 3.0.x which is THREAD_UNSAFE — keep hook logic to a single fast SELECT against a pre-computed table
- Monitoring daemon runs as separate systemd service; writes VLAN decisions to rebalancer table
- FreeRADIUS hook reads from rebalancer table, not from monitoring daemon directly

**If FreeRADIUS version is 4.x (newer deployment):**
- rlm_python was reworked with separate interpreters per instance — threading improved
- Still prefer MySQL-mediated approach for isolation, but rlm_python 4.x is safer for light logic
- Python 3.8+ required by FreeRADIUS 4.x rlm_python

**If deployment target is Ubuntu 22.04 (Python 3.10 default):**
- Add `tomli==2.2.x` as dependency (tomllib not in stdlib until 3.11)
- mysqlclient 2.2.8 still requires Python >=3.10, so 22.04 is fine
- Install Python 3.12 via deadsnakes PPA if newer Python desired (with caveat: no guaranteed security backports)

**If MySQL is MariaDB (common with daloRADIUS on Debian/Ubuntu):**
- mysqlclient works transparently with MariaDB via libmysqlclient or libmariadb
- Verify with `mysql --version` on the server — if it says MariaDB, install `libmariadb-dev` instead of `default-libmysqlclient-dev`
- All SQL queries in this project use standard FreeRADIUS schema, no MySQL-specific extensions

## Version Compatibility

| Package | Compatible With | Notes |
|---------|-----------------|-------|
| mysqlclient 2.2.8 | Python >=3.10, libmysqlclient or libmariadb | Requires `build-essential` and `default-libmysqlclient-dev` (or `libmariadb-dev`) at install time |
| DBUtils 3.1.2 | Python 3.7-3.14, any DB-API 2 driver | Works with mysqlclient unchanged — pass `MySQLdb` as the creator |
| APScheduler 3.11.x | Python 3.8+, any thread-based runtime | v4.x has different API — stay on 3.x branch for stable BackgroundScheduler interface |
| prometheus-client 0.24.1 | Python 3.9+, CPython and PyPy | `start_http_server()` opens port in daemon thread; conflicts with anything else on the same port |
| structlog 25.5.0 | Python 3.8+ | Integrates with stdlib `logging` via `structlog.stdlib` processors — no need to replace existing log calls |

## Sources

- FreeRADIUS official docs (4.0.0) — rlm_python module, Python 3.8+ requirement, threading model: https://www.freeradius.org/documentation/freeradius-server/4.0.0/howto/modules/python/index.html
- FreeRADIUS exec module warning ("unresponsive under load"): https://networkradius.com/doc/3.0.10/raddb/mods-available/exec.html
- FreeRADIUS mailing list on rlm_python threading (GIL serialization confirmed): https://lists.freeradius.org/pipermail/freeradius-users/2015-March/076392.html
- mysqlclient 2.2.8 on PyPI (Python >=3.10, released 2026-02-10): https://pypi.org/project/mysqlclient/
- DBUtils 3.1.2 on PyPI (Python 3.7-3.14, released 2025-09-07): https://pypi.org/project/DBUtils/
- prometheus-client 0.24.1 on PyPI (Python 3.9+, released 2026-01-14): https://pypi.org/project/prometheus-client/
- structlog 25.5.0 on PyPI (Python 3.8+, released 2025-10-27): https://pypi.org/project/structlog/
- mysqlclient vs PyMySQL vs asyncmy comparison (MEDIUM confidence — industry blog, multiple sources agree on C-extension performance advantage): https://medium.com/connecteam-engineering/pymysql-vs-mysqlclient-vs-asyncmy-vs-aiomysql-76c497e5596d
- PingCAP MySQL driver comparison 2024: https://www.pingcap.com/article/comparing-python-libraries-mysql-integration-2024/
- Ubuntu Python version availability (24.04=3.12 default, 22.04=3.10 default): https://documentation.ubuntu.com/ubuntu-for-developers/reference/availability/python/

---
*Stack research for: RADIUS VLAN Rebalancer backend service*
*Researched: 2026-02-24*
