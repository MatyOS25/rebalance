"""Schema management: DDL execution and VLAN config synchronisation.

Two entry points:
  - ensure_schema(): reads sql/001_create_schema.sql and executes it against
    the connected database. Re-runnable due to IF NOT EXISTS guards in the DDL.
  - sync_vlans_from_config(): UPSERT all VLANs from the TOML config into
    rebalancer.vlan_state so the table always reflects the current config on
    startup. Runtime fields (current_users, bandwidth_pct, etc.) are preserved
    on UPDATE so live counters are not reset on each restart.
"""

from __future__ import annotations

import os
from pathlib import Path

import structlog
from sqlalchemy import Engine, text

from src.db.queries import UPSERT_VLAN_STATE
from src.models.config import VLANConfig

logger = structlog.get_logger(__name__)

# Resolve the DDL path relative to the project root (two levels up from this file).
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
_DDL_PATH = _PROJECT_ROOT / "sql" / "001_create_schema.sql"


def ensure_schema(engine: Engine) -> None:
    """Execute the DDL script to create the rebalancer database and vlan_state table.

    The script is idempotent: each statement uses IF NOT EXISTS, so it is safe
    to call on every application startup. Statements are split on ';' and
    executed individually using the SQLAlchemy 2.0 connection context manager.

    Args:
        engine: An Engine created by create_db_engine().

    Raises:
        FileNotFoundError: If sql/001_create_schema.sql cannot be found.
        sqlalchemy.exc.SQLAlchemyError: If any DDL statement fails.
    """
    ddl_path = str(_DDL_PATH)
    if not os.path.isfile(ddl_path):
        raise FileNotFoundError(
            f"DDL file not found: {ddl_path}. "
            "Ensure sql/001_create_schema.sql exists in the project root."
        )

    with open(ddl_path, "r", encoding="utf-8") as fh:
        raw_sql = fh.read()

    # Strip SQL comments before splitting so stray semicolons inside comments
    # do not produce empty statements.
    statements = [
        stmt.strip()
        for stmt in raw_sql.split(";")
        if stmt.strip() and not stmt.strip().startswith("--")
    ]

    logger.info("db.schema.ensure_start", ddl_path=ddl_path, statement_count=len(statements))

    with engine.connect() as conn:
        for stmt in statements:
            conn.execute(text(stmt))
        conn.commit()

    logger.info("db.schema.ensure_complete", ddl_path=ddl_path)


def sync_vlans_from_config(engine: Engine, vlans: list[VLANConfig]) -> None:
    """UPSERT all VLANs from the TOML config into rebalancer.vlan_state.

    Called once at startup after ensure_schema(). Each VLAN in the TOML config
    is inserted if it does not already exist, or updated with the latest static
    config values (name, max_users, max_bandwidth_mbps, threshold, priority) if
    it does. Runtime counters (current_users, bandwidth_pct, last_updated) are
    intentionally NOT overwritten on UPDATE so live state persists across
    application restarts.

    Args:
        engine: An Engine created by create_db_engine().
        vlans:  List of VLANConfig instances from AppConfig.vlans.
    """
    logger.info("db.schema.sync_vlans_start", vlan_count=len(vlans))

    with engine.connect() as conn:
        for vlan in vlans:
            conn.execute(
                UPSERT_VLAN_STATE,
                {
                    "vlan_id": vlan.vlan_id,
                    "vlan_name": vlan.name,
                    "max_users": vlan.max_sessions,
                    "max_bandwidth_mbps": vlan.max_bandwidth_mbps,
                    "warning_threshold_pct": vlan.warning_threshold_pct,
                    "priority": vlan.priority,
                },
            )
        conn.commit()

    logger.info(
        "db.schema.sync_vlans_complete",
        vlan_count=len(vlans),
        vlan_ids=[v.vlan_id for v in vlans],
    )
