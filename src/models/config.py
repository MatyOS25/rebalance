"""Pydantic models for all configuration sections.

These models define the schema for the TOML configuration files and provide
validation at startup. Missing required fields cause ValidationError, which
the config loader translates into sys.exit(1) with a clear error message.
"""

from pydantic import BaseModel, field_validator


class VLANConfig(BaseModel):
    """Configuration for a single VLAN entry.

    All fields except priority and active are required. The config loader will
    reject startup if any required field is missing from vlans.toml.
    """

    vlan_id: int
    name: str
    max_sessions: int
    max_bandwidth_mbps: float
    warning_threshold_pct: int
    priority: int = 1  # optional, default 1 — used for tiebreaking in VLAN selection
    active: bool = True  # optional, default True — set to false to exclude VLAN from assignment
    rate_limit_down_kbps: int = 0  # 0 = no rate limit; Mikrotik-Rate-Limit download (RATE-02)
    rate_limit_up_kbps: int = 0  # 0 = no rate limit; Mikrotik-Rate-Limit upload (RATE-02)

    @field_validator("warning_threshold_pct")
    @classmethod
    def validate_threshold(cls, v: int) -> int:
        if not (0 <= v <= 100):
            raise ValueError(
                f"warning_threshold_pct must be between 0 and 100, got {v}"
            )
        return v


class MonitoringConfig(BaseModel):
    """Configuration for the monitoring daemon polling behavior.

    Controls how frequently radacct is polled and when sessions are considered
    stale. Stale sessions (no AcctUpdateTime beyond the threshold) are excluded
    from VLAN load counts to prevent ghost sessions from skewing the data.
    """

    poll_interval_seconds: int = 30  # MON-01 default: poll every 30 seconds
    stale_session_threshold_seconds: int = 300  # MON-03 default: 5 minutes
    metrics_port: int = 9101  # Prometheus scrape endpoint port (default 9101 to avoid node_exporter conflict)


class DatabaseConfig(BaseModel):
    """Connection settings for the MySQL database.

    The radius user accesses both the FreeRADIUS 'radius' database (radacct reads)
    and the 'rebalancer' database (vlan_state writes) using cross-database queries
    with fully-qualified table names (e.g. rebalancer.vlan_state).
    """

    host: str = "localhost"
    port: int = 3306
    user: str  # required — no default
    password: str  # required — no default
    radius_db: str = "radius"  # FreeRADIUS database name
    rebalancer_db: str = "rebalancer"  # separate database per design decision
    pool_size: int = 10
    max_overflow: int = 5
    pool_timeout: float = 5.0  # short — auth must be fast; not the 30s SQLAlchemy default
    pool_recycle: int = 3600  # recycle connections before MySQL's 8h idle timeout


class LoggingConfig(BaseModel):
    """Logging configuration for dual-output structured logging.

    When dev_mode=True: console renderer (human-readable) on stdout.
    When dev_mode=False: JSON renderer on both stdout and the log file.
    """

    level: str = "INFO"
    log_file: str = "/var/log/radius-rebalancer/rebalancer.log"
    max_bytes: int = 52428800  # 50 MB per rotation — per user decision
    backup_count: int = 5
    dev_mode: bool = False  # True = console renderer on stdout; False = JSON everywhere

    @field_validator("level")
    @classmethod
    def validate_level(cls, v: str) -> str:
        valid_levels = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
        upper = v.upper()
        if upper not in valid_levels:
            raise ValueError(
                f"log level must be one of {sorted(valid_levels)}, got '{v}'"
            )
        return upper


class AppConfig(BaseModel):
    """Root configuration model that composes all config sections.

    Populated by loading TOML files:
      - database.toml    -> database section
      - vlans.toml       -> vlans array
      - logging.toml     -> logging section
      - monitoring.toml  -> monitoring section (optional — defaults apply if absent)
    """

    database: DatabaseConfig
    vlans: list[VLANConfig]
    logging: LoggingConfig
    monitoring: MonitoringConfig = MonitoringConfig()  # optional — default applies if monitoring.toml absent

    @field_validator("vlans")
    @classmethod
    def validate_vlans_nonempty(cls, v: list[VLANConfig]) -> list[VLANConfig]:
        if not v:
            raise ValueError(
                "vlans list must not be empty — at least one [[vlans]] entry is required"
            )
        return v
