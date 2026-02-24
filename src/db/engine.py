"""SQLAlchemy engine creation with connection pooling.

A single engine (and pool) is created at startup and reused for the entire
process lifetime. The radius database is used as the default connection
database; cross-database queries use fully-qualified names (rebalancer.vlan_state).

FOUN-01 requirement: pool exhaustion must NEVER crash the application.
get_connection() catches TimeoutError and returns None so the hook can
fall back gracefully to a safe default VLAN.
"""

from __future__ import annotations

import structlog
from sqlalchemy import Engine, create_engine
from sqlalchemy.exc import TimeoutError as SQLATimeoutError

from src.models.config import DatabaseConfig

logger = structlog.get_logger(__name__)


def create_db_engine(config: DatabaseConfig) -> Engine:
    """Create a SQLAlchemy engine connected to the radius database.

    The radius database is used as the connection target so FreeRADIUS-native
    queries (radacct reads) work without qualification. The rebalancer database
    is accessed via fully-qualified table names (rebalancer.vlan_state).

    Pool settings come from DatabaseConfig so they can be tuned in database.toml
    without touching code.

    Args:
        config: Validated DatabaseConfig loaded from database.toml.

    Returns:
        A configured SQLAlchemy Engine with an active connection pool.
    """
    connection_url = (
        f"mysql+pymysql://{config.user}:{config.password}"
        f"@{config.host}:{config.port}/{config.radius_db}"
    )

    engine = create_engine(
        connection_url,
        pool_size=config.pool_size,
        max_overflow=config.max_overflow,
        pool_timeout=config.pool_timeout,
        pool_recycle=config.pool_recycle,
        # Recover from MySQL restarts / idle connection drops automatically.
        # Pitfall 2 from research: without this, stale connections cause errors
        # that surface as auth failures in FreeRADIUS under low-traffic periods.
        pool_pre_ping=True,
    )

    logger.info(
        "db.engine.created",
        host=config.host,
        port=config.port,
        database=config.radius_db,
        pool_size=config.pool_size,
        max_overflow=config.max_overflow,
    )

    return engine


def get_connection(engine: Engine):
    """Acquire a connection from the pool, returning None on exhaustion.

    FOUN-01 requirement: the FreeRADIUS hook process must not crash if the
    pool is exhausted. Returning None allows the caller to use a fallback VLAN
    instead of raising an unhandled exception inside the rlm_python module.

    Args:
        engine: An Engine created by create_db_engine().

    Returns:
        An open SQLAlchemy Connection, or None if the pool is exhausted.
    """
    try:
        return engine.connect()
    except SQLATimeoutError:
        logger.error(
            "db.pool.exhausted",
            pool_size=engine.pool.size(),
            checked_out=engine.pool.checkedout(),
        )
        return None
