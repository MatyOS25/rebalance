# Phase 1: Foundation - Research

**Researched:** 2026-02-24
**Domain:** Python database connectivity (MySQL/SQLAlchemy), TOML config loading (tomllib/pydantic-settings), structured JSON logging (structlog), MySQL InnoDB schema design
**Confidence:** HIGH (standard stack well-verified; rlm_python threading has one LOW-confidence area flagged)

---

<user_constraints>
## User Constraints (from CONTEXT.md)

### Locked Decisions

- **Config format:** TOML (overrides earlier JSON/YAML mention in requirements)
- **Config file structure:** Split files (database.toml, vlans.toml, logging.toml) rather than monolithic
- **Split files rationale:** Enables Phase 2's SIGHUP reload of VLAN definitions without touching other config
- **VLAN required fields per entry:** vlan_id, name, max_sessions, max_bandwidth_mbps, warning_threshold_pct
- **Additional VLAN field:** priority/weight field for selection algorithm tiebreaking
- **Startup behavior:** Reject config and exit if required fields are missing
- **Logging output:** Dual — stdout (for systemd journal) + log file (for direct access)
- **Log rotation:** Built-in Python RotatingFileHandler; no external logrotate dependency
- **Log level defaults:** DEBUG in development, INFO in production (environment-aware)
- **Decision log content:** All candidate VLANs with their current load + reason for selection, not just the result
- **Database placement:** vlan_state in a separate MySQL database (not the FreeRADIUS `radius` DB)
- **MySQL user:** Default FreeRADIUS `radius` user; no separate MySQL user created
- **Cross-database access:** Same user accesses both `radius` (radacct reads) and rebalancer DB (vlan_state writes)

### Claude's Discretion

- Config file path on disk (e.g., /etc/radius-rebalancer/ vs relative to install dir)
- Connection pool strategy: single pool with cross-database queries vs two separate pools
- DDL approach: plain SQL script vs Alembic migrations
- Exact log file location and rotation size/count

### Deferred Ideas (OUT OF SCOPE)

None — discussion stayed within phase scope
</user_constraints>

---

<phase_requirements>
## Phase Requirements

| ID | Description | Research Support |
|----|-------------|-----------------|
| FOUN-01 | System connects to FreeRADIUS MySQL with connection pooling (handles pool exhaustion gracefully) | SQLAlchemy 2.0 QueuePool with pool_timeout, pool_pre_ping, pool_recycle; TimeoutError catch pattern |
| FOUN-02 | System loads VLAN definitions from TOML config file (vlan_id, max_sessions, max_bandwidth_mbps, warning_threshold_pct per VLAN; rejects startup if required fields missing) | tomllib (stdlib, Python 3.11+) + pydantic-settings TomlConfigSettingsSource; ValidationError → sys.exit(1) |
| FOUN-03 | Every assignment decision logged as structured JSON (timestamp, username, vlan_id, session_count, bandwidth_pct, reason) | structlog with ProcessorFormatter; JSONRenderer to RotatingFileHandler; StreamHandler to stdout |
| FOUN-04 | Custom vlan_state table in MySQL (InnoDB) with proper indexes | InnoDB DDL with PRIMARY KEY on vlan_id, UNIQUE KEY, explicit ENGINE=InnoDB ROW_FORMAT=DYNAMIC |
</phase_requirements>

---

## Summary

This phase builds four independent pillars that all later phases depend on: database connectivity, schema creation, configuration loading, and structured logging. None of these require application logic — they are pure infrastructure setup. The Python ecosystem has mature, well-supported solutions for all four problems. The main risk areas are (1) rlm_python threading behavior interacting with SQLAlchemy's connection pool, (2) ensuring the vlan_state table is in a separate database while using the same MySQL user, and (3) getting dual-output logging (stdout + rotating file) configured correctly without duplicating log lines.

The recommended stack is SQLAlchemy 2.0 (with PyMySQL driver) for connection pooling, `tomllib` (stdlib) + `pydantic` for config loading and validation, and `structlog` with stdlib logging for dual-output JSON logging. This stack is stable, widely used in production, and has no compatibility concerns with Python 3.11+.

**Primary recommendation:** Use SQLAlchemy 2.0 + PyMySQL for pooling (not mysql-connector-python's built-in pool); use pydantic BaseModel + tomllib for config validation with hard sys.exit(1) on missing required fields; use structlog with ProcessorFormatter for dual JSON output (stdout handler + RotatingFileHandler).

---

## Standard Stack

### Core

| Library | Version | Purpose | Why Standard |
|---------|---------|---------|--------------|
| SQLAlchemy | 2.0.x | Connection pooling, query execution | Thread-safe QueuePool, pool_pre_ping for MySQL stale connection recovery, pool_timeout for graceful exhaustion, widely used in production |
| PyMySQL | 1.1.x | MySQL DBAPI driver (pure Python) | No C extension required (simplifies deployment); works as SQLAlchemy dialect `mysql+pymysql`; recommended over mysql-connector-python which has known issues in SQLAlchemy CI |
| tomllib | stdlib (Python 3.11+) | TOML file parsing | No installation needed; standard library since 3.11; TOML 1.0 compliant |
| pydantic | 2.x | Config schema definition and validation | Type-annotated fields, `ValidationError` with field-level error messages, integrates with pydantic-settings for TOML loading |
| pydantic-settings | 2.x | Multi-file TOML config loading | `TomlConfigSettingsSource` with list of files; later files override earlier; `deep_merge=True` for nested merging |
| structlog | 25.x | Structured JSON logging | `ProcessorFormatter` works with stdlib logging handlers; supports dual output (stdout + file) with different renderers per handler; active maintenance (25.5.0 released 2025) |

### Supporting

| Library | Version | Purpose | When to Use |
|---------|---------|---------|-------------|
| tomli | 1.2.x | TOML parsing backport | Only if Python < 3.11 is required; otherwise use stdlib tomllib |
| python-json-logger | 2.x | Alternative JSON formatter | If structlog is overkill; simpler but less flexible than structlog's processor chain |

### Alternatives Considered

| Instead of | Could Use | Tradeoff |
|------------|-----------|----------|
| SQLAlchemy + PyMySQL | mysql-connector-python built-in pool | mysql-connector-python's PoolError has no timeout option; SQLAlchemy's QueuePool has pool_timeout (default 30s), max_overflow, pool_pre_ping — more complete for production |
| SQLAlchemy + PyMySQL | mysqlclient (C extension) | mysqlclient is faster but requires C build tools (libmysqlclient-dev); pure-Python PyMySQL simpler to deploy; at 10K sessions the bottleneck is not the driver overhead |
| pydantic-settings | plain tomllib + dataclasses | pydantic gives typed ValidationError with field names; dataclasses require manual validation code; pydantic worth the dependency |
| structlog | stdlib logging only | structlog ProcessorFormatter enables per-handler renderers (JSON to file, human-readable to stdout) cleanly; stdlib alone requires more boilerplate to achieve the same |
| plain SQL DDL script | Alembic migrations | Alembic is appropriate if schema will evolve across versions; for Phase 1 the schema is simple (one table) and static; plain SQL is easier to verify with SHOW CREATE TABLE |

**Installation:**
```bash
pip install sqlalchemy pymysql pydantic pydantic-settings structlog
```

---

## Architecture Patterns

### Recommended Project Structure

```
src/
├── config/          # Config loading: load_config(), TOML validation models
├── db/              # DB layer: engine creation, pool, vlan_state DDL
├── logging_setup/   # structlog configuration (called at startup before any logging)
└── models/          # Pydantic models for VLAN config, database config
```

### Pattern 1: SQLAlchemy Connection Pool with Graceful Exhaustion

**What:** Create a single SQLAlchemy engine with QueuePool. Catch `sqlalchemy.exc.TimeoutError` when pool is exhausted — log and return error, never crash.

**When to use:** All MySQL access goes through this pool. The pool is module-level (created once at import/startup), shared across all requests.

**Critical note about cross-database queries:** Since vlan_state lives in a separate database from `radius`, use fully-qualified table names in SQL (`rebalancer.vlan_state`) rather than trying to manage two separate engines. MySQL supports cross-database queries with one connection when the user has privileges on both databases.

**Example:**
```python
# Source: https://docs.sqlalchemy.org/en/20/core/pooling.html
from sqlalchemy import create_engine, text
from sqlalchemy.exc import TimeoutError as SATimeoutError
import structlog

log = structlog.get_logger()

engine = create_engine(
    "mysql+pymysql://radius:password@localhost/radius",
    pool_size=10,          # persistent connections; size for auth load
    max_overflow=5,        # temporary burst capacity beyond pool_size
    pool_timeout=5.0,      # seconds to wait before raising TimeoutError (NOT 30s default — auth must be fast)
    pool_recycle=3600,     # recycle connections older than 1h (MySQL drops idle after 8h)
    pool_pre_ping=True,    # verify connection alive before use (recovers from MySQL restarts)
)

def get_connection():
    """Acquire a connection; return None on pool exhaustion (never crash)."""
    try:
        return engine.connect()
    except SATimeoutError:
        log.error("db.pool_exhausted", pool_size=engine.pool.size(), overflow=engine.pool.overflow())
        return None
```

**Pool sizing for event load:** At 10K concurrent sessions with ~30s monitoring intervals, the pool is not hammered by auth bursts (rlm_python serializes via GIL — see Pitfalls). A pool_size of 10 with max_overflow of 5 is conservative and correct.

### Pattern 2: TOML Config Loading with Startup Validation

**What:** Load split TOML files using pydantic-settings `TomlConfigSettingsSource`. Required fields are enforced by pydantic field definitions (no `Optional`, no default). `ValidationError` is caught at startup and causes `sys.exit(1)` with clear error messages.

**When to use:** Called once at application startup before any other initialization.

**TOML file structure for VLANs (vlans.toml):**
```toml
[[vlans]]
vlan_id = 10
name = "VLAN-A"
max_sessions = 2500
max_bandwidth_mbps = 1000.0
warning_threshold_pct = 80
priority = 1

[[vlans]]
vlan_id = 20
name = "VLAN-B"
max_sessions = 2500
max_bandwidth_mbps = 1000.0
warning_threshold_pct = 80
priority = 1
```

**Example:**
```python
# Source: https://docs.pydantic.dev/latest/concepts/pydantic_settings/
import sys
import tomllib
from pydantic import BaseModel, ValidationError

class VLANConfig(BaseModel):
    vlan_id: int          # required — no default
    name: str             # required
    max_sessions: int     # required
    max_bandwidth_mbps: float  # required
    warning_threshold_pct: int  # required (0-100)
    priority: int = 1     # optional, defaults to 1

class VLANsConfig(BaseModel):
    vlans: list[VLANConfig]

def load_vlan_config(path: str) -> VLANsConfig:
    try:
        with open(path, "rb") as f:  # tomllib requires binary mode
            raw = tomllib.load(f)
        config = VLANsConfig(**raw)
        if not config.vlans:
            print("ERROR: vlans.toml has no [[vlans]] entries", file=sys.stderr)
            sys.exit(1)
        return config
    except FileNotFoundError:
        print(f"ERROR: Config file not found: {path}", file=sys.stderr)
        sys.exit(1)
    except ValidationError as e:
        print(f"ERROR: Config validation failed:\n{e}", file=sys.stderr)
        sys.exit(1)
```

**With pydantic-settings for multiple files:**
```python
from pydantic_settings import BaseSettings, SettingsConfigDict, TomlConfigSettingsSource, PydanticBaseSettingsSource

class AppSettings(BaseSettings):
    vlans: list[VLANConfig]
    model_config = SettingsConfigDict(toml_file=["database.toml", "vlans.toml", "logging.toml"])

    @classmethod
    def settings_customise_sources(cls, settings_cls, init_settings, env_settings, dotenv_settings, file_secret_settings):
        return (TomlConfigSettingsSource(settings_cls, deep_merge=True),)
```

### Pattern 3: Structlog Dual-Output JSON Logging

**What:** Configure structlog to write JSON to a rotating file and human-readable output to stdout, using stdlib logging handlers with `ProcessorFormatter`.

**When to use:** Called once at startup, before any `structlog.get_logger()` calls.

**Example:**
```python
# Source: https://www.structlog.org/en/stable/standard-library.html
import logging
import logging.handlers
import sys
import structlog

def configure_logging(log_file: str, log_level: str = "INFO", dev_mode: bool = False):
    """Configure dual-output logging: JSON to file, readable to stdout."""

    shared_processors = [
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
    ]

    # File handler: JSON, with rotation
    file_handler = logging.handlers.RotatingFileHandler(
        log_file,
        maxBytes=50 * 1024 * 1024,   # 50 MB per file
        backupCount=5,
    )
    file_handler.setFormatter(
        structlog.stdlib.ProcessorFormatter(
            processors=shared_processors + [structlog.processors.JSONRenderer()],
        )
    )

    # Stdout handler: human-readable in dev, JSON in prod
    stdout_handler = logging.StreamHandler(sys.stdout)
    if dev_mode:
        stdout_handler.setFormatter(
            structlog.stdlib.ProcessorFormatter(
                processors=shared_processors + [structlog.dev.ConsoleRenderer()],
            )
        )
    else:
        stdout_handler.setFormatter(
            structlog.stdlib.ProcessorFormatter(
                processors=shared_processors + [structlog.processors.JSONRenderer()],
            )
        )

    root_logger = logging.getLogger()
    root_logger.addHandler(file_handler)
    root_logger.addHandler(stdout_handler)
    root_logger.setLevel(getattr(logging, log_level.upper(), logging.INFO))

    structlog.configure(
        processors=[
            structlog.stdlib.filter_by_level,
            structlog.stdlib.PositionalArgumentsFormatter(),
            structlog.processors.UnicodeDecoder(),
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )

# Decision log usage: every VLAN assignment writes structured context
log = structlog.get_logger()
log.info(
    "vlan.assigned",
    timestamp="2026-02-24T10:00:00Z",
    username="user@example.com",
    vlan_id=10,
    session_count=1234,
    bandwidth_pct=45.2,
    reason="lowest_load",
    candidates=[
        {"vlan_id": 10, "sessions": 1234, "bw_pct": 45.2},
        {"vlan_id": 20, "sessions": 1800, "bw_pct": 68.1},
    ]
)
```

### Pattern 4: vlan_state Table DDL (InnoDB)

**What:** Plain SQL DDL script for the vlan_state table. InnoDB required for row-level locking (used in Phase 3 atomic updates). Primary key on vlan_id (integer, small table — no need for surrogate key).

**When to use:** Run once during deployment. Re-runnable with `CREATE TABLE IF NOT EXISTS`. Verified with `SHOW CREATE TABLE rebalancer.vlan_state`.

**Example:**
```sql
-- Source: MySQL 8.0 Reference Manual, InnoDB best practices
-- Run in the rebalancer database (separate from FreeRADIUS 'radius' database)
CREATE DATABASE IF NOT EXISTS rebalancer CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;

USE rebalancer;

CREATE TABLE IF NOT EXISTS vlan_state (
    vlan_id         SMALLINT UNSIGNED NOT NULL,   -- matches 802.1Q range (1-4094)
    vlan_name       VARCHAR(64)       NOT NULL,
    current_users   INT UNSIGNED      NOT NULL DEFAULT 0,
    max_users       INT UNSIGNED      NOT NULL,
    bandwidth_in_mbps  DECIMAL(10,2)  NOT NULL DEFAULT 0.00,
    bandwidth_out_mbps DECIMAL(10,2)  NOT NULL DEFAULT 0.00,
    bandwidth_pct   DECIMAL(5,2)      NOT NULL DEFAULT 0.00,  -- 0.00-100.00
    max_bandwidth_mbps DECIMAL(10,2)  NOT NULL,
    warning_threshold_pct TINYINT UNSIGNED NOT NULL DEFAULT 80,
    priority        TINYINT UNSIGNED  NOT NULL DEFAULT 1,
    is_active       TINYINT(1)        NOT NULL DEFAULT 1,      -- 0 = out of rotation
    last_updated    DATETIME          NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (vlan_id),
    INDEX idx_active_load (is_active, bandwidth_pct, current_users)  -- supports VLAN selection queries
) ENGINE=InnoDB
  ROW_FORMAT=DYNAMIC
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;
```

**Verification:**
```sql
SHOW CREATE TABLE rebalancer.vlan_state\G
-- Confirms: ENGINE=InnoDB, indexes present, ROW_FORMAT
```

### Anti-Patterns to Avoid

- **MyISAM for vlan_state:** MyISAM uses table-level locking; Phase 3 needs row-level locking for atomic `UPDATE WHERE current_users < max_users`. InnoDB is mandatory.
- **mysql-connector-python built-in pool for production:** Its `PoolError` has no timeout option — you get an immediate exception with no retry window. SQLAlchemy's pool_timeout gives auth a brief window to succeed.
- **Single pool per database:** Using two separate pools (one for `radius`, one for `rebalancer`) doubles overhead. Use one pool; access both databases with qualified names (`radius.radacct`, `rebalancer.vlan_state`).
- **Calling structlog.get_logger() before configure():** Returns unconfigured logger; first call sets up the chain. Always call configure_logging() at the top of the main entry point before importing any module that calls get_logger().
- **Sharing engine across forked processes:** SQLAlchemy explicitly warns that pooled connections must not be shared to forked child processes. If Phase 2's daemon forks, recreate the engine after fork.

---

## Don't Hand-Roll

| Problem | Don't Build | Use Instead | Why |
|---------|-------------|-------------|-----|
| Connection pool with timeout | Custom threading.Lock + deque | SQLAlchemy QueuePool | Thread-safe, handles overflow, recycle, pre-ping, and timeout in one tested package |
| TOML required-field validation | Manual key-checking loops | pydantic BaseModel | Pydantic gives field-level error messages, type coercion, and nested model validation automatically |
| JSON log line formatting | `json.dumps({"ts": ..., "level": ...})` in every log call | structlog JSONRenderer | Processor chain adds timestamp, level, exc_info, logger name automatically; avoids format inconsistency |
| Log file rotation | Cron + logrotate | RotatingFileHandler | Built-in, no system dependency, works with structlog ProcessorFormatter |
| TOML parser | Custom parser / configparser | tomllib (stdlib) | TOML 1.0 compliant, no installation, handles arrays of tables (`[[vlans]]`) correctly |

**Key insight:** The foundation layer is exactly where hand-rolled solutions cause technical debt. The three dependencies (SQLAlchemy, pydantic, structlog) are all stable, 10+ year projects with zero-breaking-change policies within major versions.

---

## Common Pitfalls

### Pitfall 1: rlm_python Serializes Python via GIL

**What goes wrong:** FreeRADIUS runs Python auth callbacks from multiple worker threads, but the Python GIL prevents true parallelism. Testing in 2015 (confirmed for v3.x) showed requests processed sequentially at ~275 req/s without I/O, much lower with MySQL calls.

**Why it happens:** rlm_python acquires Python's GIL for each auth callback. This is not a bug — it is CPython's threading model.

**How to avoid:** Size the MySQL pool conservatively (not speculatively large). Since auth callbacks are serialized through Python, pool contention is lower than it would be in a truly concurrent system. pool_size=10 is generous; pool_timeout=5.0 seconds prevents indefinite blocking.

**Warning signs:** If auth latency spikes and pool exhaustion errors appear, the bottleneck is likely MySQL query time (not pool size). Add query indexes first.

**Confidence:** MEDIUM — rlm_python threading behavior was documented in 2015; v3.x behavior may differ slightly from v4.x. Marked in Open Questions.

### Pitfall 2: MySQL Drops Idle Connections (8-Hour Default)

**What goes wrong:** MySQL's `wait_timeout` defaults to 28800 seconds (8 hours). Idle pooled connections are silently closed server-side. The next use raises an OperationalError ("MySQL server has gone away").

**Why it happens:** MySQL drops connections it considers abandoned. The Python side doesn't know until it tries to use the connection.

**How to avoid:** Set `pool_pre_ping=True` on the engine. This issues `SELECT 1` before returning a connection from the pool and recycles it if stale. Also set `pool_recycle=3600` to proactively recycle connections older than 1 hour.

**Warning signs:** `OperationalError: (2006, "MySQL server has gone away")` errors appearing after periods of low activity (overnight, weekends).

### Pitfall 3: Log Line Duplication with Structlog + Stdlib

**What goes wrong:** structlog and stdlib logging both emit the same message, resulting in duplicate log lines.

**Why it happens:** Configuring both `structlog.configure()` processors with a renderer AND a stdlib root logger handler without `ProcessorFormatter` causes structlog to render and emit, then stdlib logging emits again.

**How to avoid:** Use `structlog.stdlib.ProcessorFormatter.wrap_for_formatter` as the terminal processor in structlog's chain. This defers rendering to the stdlib handler's formatter. Never add a rendering processor (JSONRenderer, ConsoleRenderer) directly in structlog's configure() call when using ProcessorFormatter.

**Warning signs:** Each log event appears twice in the output file.

### Pitfall 4: vlan_state in Wrong Database

**What goes wrong:** Creating vlan_state in the `radius` FreeRADIUS database instead of a separate database. Future schema conflicts, accidental drops by daloRADIUS, permission entanglement.

**Why it happens:** It's simpler to `USE radius` and create the table there. The FreeRADIUS user already has access.

**How to avoid:** Explicitly `CREATE DATABASE IF NOT EXISTS rebalancer` and use fully-qualified names everywhere (`rebalancer.vlan_state`). Grant the `radius` user privileges on the rebalancer database explicitly.

**Warning signs:** `SHOW TABLES IN radius` shows vlan_state alongside radacct, radcheck, etc.

### Pitfall 5: Missing `rb` Mode for tomllib

**What goes wrong:** `open(path, "r")` raises `TypeError: a bytes-like object is required, not 'str'` when passed to `tomllib.load()`.

**Why it happens:** tomllib requires binary mode to enforce UTF-8 decoding with universal newlines disabled (TOML spec requirement).

**How to avoid:** Always use `open(path, "rb")` with tomllib. This is a stdlib requirement, not optional.

**Warning signs:** `TypeError` on the `tomllib.load(f)` call.

---

## Code Examples

Verified patterns from official sources:

### Engine Creation with Pool Settings (SQLAlchemy 2.0)
```python
# Source: https://docs.sqlalchemy.org/en/20/core/pooling.html
from sqlalchemy import create_engine

engine = create_engine(
    "mysql+pymysql://radius:secret@localhost/radius",
    pool_size=10,
    max_overflow=5,
    pool_timeout=5.0,     # short timeout — auth must not hang
    pool_recycle=3600,    # recycle before MySQL's 8h timeout
    pool_pre_ping=True,   # test connection before use
)
```

### Pool Exhaustion Handling
```python
# Source: https://docs.sqlalchemy.org/en/20/errors.html
from sqlalchemy.exc import TimeoutError as SATimeoutError

def query_vlan_state(vlan_id: int) -> dict | None:
    try:
        with engine.connect() as conn:
            result = conn.execute(
                text("SELECT * FROM rebalancer.vlan_state WHERE vlan_id = :vid"),
                {"vid": vlan_id}
            )
            row = result.mappings().first()
            return dict(row) if row else None
    except SATimeoutError:
        log.error("db.pool_exhausted", vlan_id=vlan_id)
        return None  # caller handles gracefully; never raises
```

### TOML Array of Tables (VLANs)
```toml
# vlans.toml — TOML array of tables uses [[double brackets]]
[[vlans]]
vlan_id = 10
name = "VLAN-Events-A"
max_sessions = 2500
max_bandwidth_mbps = 1000.0
warning_threshold_pct = 80
priority = 1

[[vlans]]
vlan_id = 20
name = "VLAN-Events-B"
max_sessions = 2500
max_bandwidth_mbps = 1000.0
warning_threshold_pct = 80
priority = 1
```

```python
# Source: https://docs.python.org/3/library/tomllib.html
import tomllib

with open("vlans.toml", "rb") as f:   # MUST be "rb"
    data = tomllib.load(f)
# data["vlans"] is a list of dicts
```

### Structured Decision Log Line
```python
# FOUN-03: every assignment decision logs full context
log.info(
    "vlan.assigned",
    timestamp="2026-02-24T12:00:00.000Z",
    username="user@example.com",
    vlan_id=10,
    session_count=1234,
    bandwidth_pct=45.2,
    reason="lowest_combined_load",
    candidates=[
        {"vlan_id": 10, "sessions": 1234, "bw_pct": 45.2, "priority": 1},
        {"vlan_id": 20, "sessions": 1800, "bw_pct": 68.1, "priority": 1},
    ],
)
# Produces JSON: {"event": "vlan.assigned", "timestamp": "...", "username": "...", "vlan_id": 10, ...}
```

### DDL Verification
```sql
-- After running DDL script, verify:
SHOW CREATE TABLE rebalancer.vlan_state\G
-- Expected: ENGINE=InnoDB, PRIMARY KEY on vlan_id, INDEX idx_active_load

-- Verify cross-database access with radius user:
SELECT COUNT(*) FROM radius.radacct LIMIT 1;
SELECT COUNT(*) FROM rebalancer.vlan_state LIMIT 1;
```

### Grant Cross-Database Privileges
```sql
-- Run as MySQL root/admin
GRANT ALL PRIVILEGES ON rebalancer.* TO 'radius'@'localhost';
FLUSH PRIVILEGES;
```

---

## State of the Art

| Old Approach | Current Approach | When Changed | Impact |
|--------------|------------------|--------------|--------|
| configparser / INI files | TOML + pydantic-settings | Python 3.11 (2022) | Type validation, nested structures, arrays of tables |
| mysql-connector-python pooling | SQLAlchemy QueuePool + PyMySQL | SQLAlchemy 2.0 (2023) | pool_timeout, pool_pre_ping, unified engine API |
| Manual JSON formatting in logs | structlog ProcessorFormatter | structlog 21.x+ | Per-handler renderers, processor chains, context binding |
| MyISAM default MySQL | InnoDB default (MySQL 5.7+) | MySQL 5.7 (2015) | Row-level locking now default; explicit ENGINE=InnoDB still required for clarity |

**Deprecated/outdated:**
- **toml (PyPI package):** Superseded by stdlib `tomllib` (Python 3.11+). The `toml` package is unmaintained. Use `tomllib` directly.
- **MySQLdb / mysqlclient raw pools:** DBUtils/PooledDB works but adds a dependency; SQLAlchemy 2.0 covers the same ground with better documentation and ORM compatibility.
- **Alembic for single-table, single-version schemas:** Alembic is correct for evolving schemas; for Phase 1's one-table DDL, plain SQL with `IF NOT EXISTS` is correct and easier to verify.

---

## Open Questions

1. **rlm_python threading behavior in FreeRADIUS 3.x vs 4.x**
   - What we know: In FreeRADIUS 3.x, rlm_python serializes Python execution via GIL — confirmed by community testing (2015). The SQLAlchemy engine/pool is thread-safe but individual connections are not shared between threads.
   - What's unclear: FreeRADIUS 4.x is in alpha as of 2025. The rlm_python module was rewritten for 4.x with a different threading model. The target server's FreeRADIUS version is not yet confirmed (noted as a pre-Phase 3 blocker in STATE.md).
   - Recommendation: Design the pool assuming GIL serialization (conservative pool_size=10 is sufficient). If Phase 3 reveals 4.x threading, pool sizing may need adjustment — but the Phase 1 pool setup code is unchanged either way.

2. **Single vs. two connection pools for cross-database access**
   - What we know: MySQL allows cross-database queries from one connection if the user has privileges on both databases. SQLAlchemy can use fully-qualified table names (`rebalancer.vlan_state`, `radius.radacct`).
   - What's unclear: Whether the FreeRADIUS `radius` MySQL user already has cross-database privileges on a rebalancer database that doesn't yet exist.
   - Recommendation: Use one engine (connected to `radius` database as default). Grant the `radius` user privileges on the new `rebalancer` database explicitly during setup. Use fully-qualified names in all SQL. This avoids managing two pools.

3. **Config file path — /etc or relative**
   - What we know: systemd services typically read config from `/etc/`. The project runs as a daemon in Phase 4.
   - What's unclear: Whether Phase 1 tests run with an absolute path or a relative one during development.
   - Recommendation: Default to `/etc/radius-rebalancer/` for production config path; accept a `--config-dir` CLI argument for override during development. This is a Claude's Discretion item.

---

## Sources

### Primary (HIGH confidence)
- [SQLAlchemy 2.0 Connection Pooling](https://docs.sqlalchemy.org/en/20/core/pooling.html) — pool_size, max_overflow, pool_timeout, pool_pre_ping, pool_recycle, TimeoutError behavior
- [MySQL Connector/Python Connection Pooling (official)](https://dev.mysql.com/doc/connector-python/en/connector-python-connection-pooling.html) — PoolError on exhaustion, no timeout option (confirms SQLAlchemy is better choice)
- [Python tomllib docs (3.11+)](https://docs.python.org/3/library/tomllib.html) — binary mode requirement, TOML 1.0 compliance
- [pydantic-settings Settings Management](https://docs.pydantic.dev/latest/concepts/pydantic_settings/) — TomlConfigSettingsSource, multiple files, deep_merge, ValidationError on missing required fields
- [structlog Standard Library Logging](https://www.structlog.org/en/stable/standard-library.html) — ProcessorFormatter, wrap_for_formatter, dual handler setup
- [MySQL 8.0 InnoDB AUTO_INCREMENT Handling](https://dev.mysql.com/doc/refman/8.0/en/innodb-auto-increment-handling.html) — PRIMARY KEY requirements, InnoDB defaults
- [MySQL 8.0 Locking Reads](https://dev.mysql.com/doc/refman/8.0/en/innodb-locking-reads.html) — SELECT FOR UPDATE, row-level locking (for Phase 3 context)

### Secondary (MEDIUM confidence)
- [PingCAP: Comparing Python MySQL Libraries 2024](https://www.pingcap.com/article/comparing-python-libraries-mysql-integration-2024/) — PyMySQL vs mysql-connector-python vs SQLAlchemy comparison; recommends SQLAlchemy for complex use cases
- [structlog dual handler config gist](https://gist.github.com/fabianbuechler/ba7851c8f5f1502624ca6300677e142b) — working example of RotatingFileHandler + stdout with different renderers
- [David Caron: SQLAlchemy multiple threads and processes](https://davidcaron.dev/sqlalchemy-multiple-threads-and-processes/) — thread safety of QueuePool vs individual Connection objects
- [FreeRADIUS rlm_python threading mailing list (2015)](https://lists.freeradius.org/pipermail/freeradius-users/2015-March/076392.html) — GIL serialization observed; 275 req/s pure Python, lower with I/O

### Tertiary (LOW confidence)
- Various web search results on structlog ProcessorFormatter patterns — cross-verified with official structlog docs
- FreeRADIUS 4.x rlm_python threading model — not verified; only training-data knowledge; flagged as open question

---

## Metadata

**Confidence breakdown:**
- Standard stack: HIGH — SQLAlchemy 2.0, tomllib, pydantic-settings, structlog all verified against official docs and recent releases
- Architecture: HIGH — patterns derived directly from official documentation examples
- Pitfalls: MEDIUM — rlm_python threading pitfall is MEDIUM (2015 data); MySQL idle connection drop and log duplication are HIGH (verified from official sources)
- vlan_state schema: HIGH — InnoDB DDL patterns well-established; schema fields derived from locked decisions in CONTEXT.md

**Research date:** 2026-02-24
**Valid until:** 2026-03-24 (30 days; stable ecosystem)
