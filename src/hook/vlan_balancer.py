"""FreeRADIUS rlm_python VLAN balancer hook module.

This module is loaded by FreeRADIUS 3.x via rlm_python and called on every
successful authentication. It assigns users to the least-loaded VLAN based
on a composite score of session utilization and bandwidth utilization,
backed by an in-memory cache of the pre-computed vlan_state snapshot written
by the Phase 2 monitoring daemon.

FreeRADIUS 3.x API (NOT 4.x):
  - Module: import radiusd  (not 'freeradius')
  - p: tuple of (attr_name, attr_value) pairs
  - Return: (status_code, reply_tuple, config_tuple)

Critical design constraints (see research notes and STATE.md decisions):
  - NEVER use authorize section — only post_auth (avoids slot increment on failed auth)
  - NEVER reject authentication — return RLM_MODULE_OK even when no VLAN available
  - NEVER query radacct live in the hook — read the pre-computed vlan_state snapshot
  - NEVER call load_config() on every auth — loaded once in instantiate()
  - The atomic UPDATE is the correctness mechanism; cache only picks which to TRY first

Usage (FreeRADIUS mods-available/python-rebalancer):
    python python-rebalancer {
        module = vlan_balancer
        python_path = /opt/radius-rebalancer
        func_instantiate = instantiate
        func_post_auth   = post_auth
        func_detach      = detach
    }
"""

from __future__ import annotations

import hashlib
import threading
import time

import structlog

# ---------------------------------------------------------------------------
# radiusd import — stub when running outside FreeRADIUS (tests, import checks)
# ---------------------------------------------------------------------------
try:
    import radiusd  # type: ignore[import-not-found]  # provided by FreeRADIUS at runtime
except ImportError:
    # When imported outside FreeRADIUS (e.g., during testing or CI), provide
    # stub constants so the module is importable and testable without a running
    # FreeRADIUS process. This does NOT affect production behaviour.

    class _RadiousdStub:  # noqa: N801
        RLM_MODULE_OK = 0
        RLM_MODULE_UPDATED = 2
        RLM_MODULE_NOOP = 7
        L_INFO = 1
        L_WARN = 2
        L_ERR = 3

        @staticmethod
        def log(level: int, msg: str) -> None:  # noqa: ARG004
            pass

    radiusd = _RadiousdStub()  # type: ignore[assignment]

    # Re-export constants at module level for convenience in tests
    RLM_MODULE_OK = radiusd.RLM_MODULE_OK
    RLM_MODULE_UPDATED = radiusd.RLM_MODULE_UPDATED
    RLM_MODULE_NOOP = radiusd.RLM_MODULE_NOOP

from src.config.loader import load_config
from src.db.engine import create_db_engine, get_connection
from src.db.queries import CLAIM_VLAN_SLOT, SELECT_VLAN_STATE_ALL
from src.logging_setup.setup import configure_logging

# ---------------------------------------------------------------------------
# Module-level state — shared across all auth calls in the FreeRADIUS process.
# Initialized once in instantiate(); never modified in post_auth hot path
# (except _vlan_cache, which is swapped atomically under _cache_lock).
# ---------------------------------------------------------------------------

_engine = None  # SQLAlchemy Engine; created in instantiate()
_config_vlans: list = []  # VLANConfig list from load_config() — for hash fallback (HOOK-05)
_vlan_cache: dict = {}  # {vlan_id: row_dict} refreshed from rebalancer.vlan_state
_cache_refreshed_at: float = 0.0  # time.monotonic() timestamp of last successful cache refresh
_cache_lock = threading.Lock()  # protects _vlan_cache swap during refresh

# Tuning constants (all configurable without changing logic — tweak in one place)
CACHE_TTL_SECONDS: int = 5  # re-read DB if cache older than this; 5s matches monitoring daemon cycle
W_SESSION: float = 0.5  # weight for session utilization in composite score
W_BANDWIDTH: float = 0.5  # weight for bandwidth utilization in composite score
CAPACITY_THRESHOLD: float = 0.95  # reject VLANs at >= 95% utilization during selection
MAX_CLAIM_RETRIES: int = 3  # maximum atomic-claim retry attempts before hash fallback

log = structlog.get_logger(__name__)

# ---------------------------------------------------------------------------
# Public rlm_python interface — called by FreeRADIUS
# ---------------------------------------------------------------------------


def instantiate(p) -> int:  # noqa: ANN001
    """Called once at FreeRADIUS startup to initialize the module.

    Loads configuration, creates the database engine, pre-warms the VLAN
    cache so the first auth request does not trigger a cold DB read.
    Returns -1 on any exception so FreeRADIUS refuses to start the module
    (fail fast rather than silently misconfiguring).

    Args:
        p: FreeRADIUS parameter tuple (unused in instantiate).

    Returns:
        RLM_MODULE_OK (0) on success, -1 on failure.
    """
    global _engine, _config_vlans

    try:
        config = load_config()
        configure_logging(config.logging)
        _config_vlans = config.vlans
        _engine = create_db_engine(config.database)
        _refresh_cache()

        log.info(
            "hook.instantiated",
            vlan_count=len(_config_vlans),
            cache_entries=len(_vlan_cache),
        )
        radiusd.log(
            radiusd.L_INFO,
            f"vlan_balancer: initialized — {len(_config_vlans)} VLANs configured",
        )
        return radiusd.RLM_MODULE_OK

    except Exception as exc:  # noqa: BLE001
        radiusd.log(radiusd.L_ERR, f"vlan_balancer: instantiate failed: {exc}")
        return -1  # causes FreeRADIUS to refuse to start with this module


def post_auth(p) -> object:  # noqa: ANN001
    """Called by FreeRADIUS on every successful authentication.

    Extracts User-Name from the request tuple, selects the least-loaded VLAN
    with an atomic slot claim, and returns Tunnel attributes + Mikrotik-Rate-Limit
    in the reply tuple.

    IMPORTANT: Never returns RLM_MODULE_REJECT — authentication is NEVER blocked
    even if VLAN assignment fails (HOOK-05 requirement).

    Args:
        p: FreeRADIUS request tuple: ((attr_name, attr_value), ...)

    Returns:
        (RLM_MODULE_UPDATED, reply_tuple, ()) on successful assignment, or
        RLM_MODULE_OK (plain integer) if no VLAN could be assigned.
    """
    # Guard: if _engine is None, instantiate() was never called or failed.
    # Fall back to hash-based assignment using config VLANs — no DB access.
    attrs = dict(p) if p else {}
    username: str = attrs.get("User-Name", "unknown")

    if _engine is None:
        log.warning("hook.engine_not_initialized", username=username)
        fallback = _hash_fallback(username)
        if fallback is None:
            return radiusd.RLM_MODULE_OK
        return _build_reply(username, fallback)

    vlan = _select_vlan_with_claim(username)
    if vlan is None:
        log.warning("hook.no_vlan_available", username=username)
        return radiusd.RLM_MODULE_OK  # never reject auth

    return _build_reply(username, vlan)


def detach(p) -> int:  # noqa: ANN001
    """Called by FreeRADIUS on server shutdown to clean up resources.

    Disposes the SQLAlchemy connection pool. No-op if engine was never
    created (e.g., instantiate() returned -1).

    Args:
        p: FreeRADIUS parameter tuple (unused in detach).

    Returns:
        RLM_MODULE_OK (0) always.
    """
    global _engine

    if _engine is not None:
        _engine.dispose()
        log.info("hook.detached")
    return radiusd.RLM_MODULE_OK


# ---------------------------------------------------------------------------
# Internal helpers — cache management
# ---------------------------------------------------------------------------


def _refresh_cache() -> None:
    """Force-refresh the vlan_state cache from the database.

    Executes SELECT_VLAN_STATE_ALL and replaces _vlan_cache atomically
    under _cache_lock. If the DB connection is unavailable (pool exhausted
    or _engine is None), the existing cache is left unchanged — stale data
    is preferable to no data.
    """
    global _cache_refreshed_at

    if _engine is None:
        return

    conn = get_connection(_engine)
    if conn is None:
        log.warning("hook.cache_refresh_skipped", reason="pool_exhausted")
        return

    try:
        with conn:
            result = conn.execute(SELECT_VLAN_STATE_ALL)
            rows = result.mappings().all()

        new_cache: dict = {row["vlan_id"]: dict(row) for row in rows}

        with _cache_lock:
            _vlan_cache.clear()
            _vlan_cache.update(new_cache)
            _cache_refreshed_at = time.monotonic()

        log.debug("hook.cache_refreshed", entry_count=len(new_cache))

    except Exception as exc:  # noqa: BLE001
        log.error("hook.cache_refresh_error", error=str(exc))


def _refresh_cache_if_needed() -> None:
    """Refresh the cache only if the TTL has expired.

    The common case (cache fresh) returns immediately without acquiring any
    lock, making this a sub-microsecond operation on the hot auth path.
    """
    if time.monotonic() - _cache_refreshed_at < CACHE_TTL_SECONDS:
        return  # cache fresh — no DB query needed
    _refresh_cache()


# ---------------------------------------------------------------------------
# Internal helpers — VLAN selection
# ---------------------------------------------------------------------------


def _pick_best_vlan(excluded: set) -> dict | None:
    """Select the lowest-score active VLAN not in the excluded set.

    Filters candidates by:
      - is_active == 1
      - vlan_id not in excluded (previously failed claim attempts)
      - session utilization < CAPACITY_THRESHOLD

    Scores each candidate:
      score = W_SESSION * (current_users / max_users)
             + W_BANDWIDTH * (bandwidth_pct / 100.0)

    Tiebreak: lower priority value is preferred (priority=1 beats priority=2).

    Args:
        excluded: Set of vlan_id integers to skip (failed claims this call).

    Returns:
        The best-scoring VLAN row dict, or None if no candidates pass.
    """
    with _cache_lock:
        candidates = list(_vlan_cache.values())

    eligible = []
    for vlan in candidates:
        if vlan.get("is_active") != 1:
            continue
        if vlan["vlan_id"] in excluded:
            continue
        max_users = vlan.get("max_users", 1) or 1  # guard against zero
        session_pct = vlan["current_users"] / max_users
        if session_pct >= CAPACITY_THRESHOLD:
            continue
        eligible.append(vlan)

    if not eligible:
        return None

    def score(v: dict) -> tuple:
        max_u = v.get("max_users", 1) or 1
        session_pct = v["current_users"] / max_u
        bw_pct = (v.get("bandwidth_pct") or 0.0) / 100.0
        composite = W_SESSION * session_pct + W_BANDWIDTH * bw_pct
        return composite, v.get("priority", 1)

    return min(eligible, key=score)


def _select_vlan_with_claim(username: str) -> dict | None:
    """Select the best VLAN and atomically claim a user slot.

    Refreshes the cache if needed, then loops up to MAX_CLAIM_RETRIES times:
      1. Pick the best VLAN (excluding previously failed ones)
      2. Attempt atomic claim via CLAIM_VLAN_SLOT UPDATE
      3. If claim succeeds, return the vlan dict (source="cache")
      4. If claim fails (0 rowcount), add to excluded set and retry

    Falls back to _hash_fallback() after all retries are exhausted or if
    the DB is unavailable. Hash fallback never increments current_users —
    the monitoring daemon's counter refresh (every 30s) is the only
    authoritative counter correction mechanism.

    Args:
        username: The authenticated User-Name string.

    Returns:
        Vlan dict with at minimum: vlan_id, source, rate_limit. None only if
        both cache-based selection AND hash fallback find no active VLANs.
    """
    _refresh_cache_if_needed()

    excluded: set = set()
    for attempt in range(MAX_CLAIM_RETRIES):
        vlan = _pick_best_vlan(excluded)
        if vlan is None:
            break  # no candidates left in cache — try hash fallback

        vlan_id = vlan["vlan_id"]
        if _claim_slot(vlan_id):
            result = dict(vlan)
            result["source"] = "cache"
            result["rate_limit"] = _rate_limit_for_vlan(vlan_id)
            log.debug(
                "hook.vlan_claim_succeeded",
                username=username,
                vlan_id=vlan_id,
                attempt=attempt + 1,
            )
            return result

        log.debug(
            "hook.vlan_claim_failed",
            username=username,
            vlan_id=vlan_id,
            attempt=attempt + 1,
        )
        excluded.add(vlan_id)

    # All retries exhausted or cache empty — deterministic hash fallback
    log.info(
        "hook.using_hash_fallback",
        username=username,
        reason="claim_retries_exhausted" if excluded else "cache_empty",
    )
    return _hash_fallback(username)


def _claim_slot(vlan_id: int) -> bool:
    """Atomically increment current_users on a VLAN if it has capacity.

    Executes the CLAIM_VLAN_SLOT conditional UPDATE. InnoDB row-level locking
    ensures this is safe under concurrent FreeRADIUS auth threads.

    Args:
        vlan_id: The VLAN ID to claim a slot on.

    Returns:
        True if the slot was claimed (rowcount == 1), False otherwise.
        Returns False on DB unavailability or any exception — caller retries.
    """
    conn = get_connection(_engine)
    if conn is None:
        log.warning("hook.claim_skipped", vlan_id=vlan_id, reason="pool_exhausted")
        return False

    try:
        with conn:
            result = conn.execute(CLAIM_VLAN_SLOT, {"vlan_id": vlan_id})
            conn.commit()
            claimed = result.rowcount == 1
            return claimed
    except Exception as exc:  # noqa: BLE001
        log.error("hook.claim_error", vlan_id=vlan_id, error=str(exc))
        radiusd.log(radiusd.L_ERR, f"vlan_balancer: claim_slot error on vlan {vlan_id}: {exc}")
        return False


# ---------------------------------------------------------------------------
# Internal helpers — hash-based fallback and rate limit formatting
# ---------------------------------------------------------------------------


def _hash_fallback(username: str) -> dict | None:
    """Select a VLAN deterministically from username hash, without any DB access.

    Uses the static _config_vlans list loaded at instantiate() time —
    no DB dependency, so this always works even when MySQL is down.
    The hash is stable: the same username always maps to the same VLAN
    as long as the active VLAN list does not change.

    NOTE: This path does NOT increment current_users in the DB. The monitoring
    daemon's 30-second counter refresh is the authoritative correction mechanism.

    Args:
        username: The authenticated User-Name string.

    Returns:
        Dict with vlan_id, source="hash_fallback", rate_limit. None only if
        no active VLANs exist in the static config (extreme edge case).
    """
    active = [v for v in _config_vlans if v.active]
    if not active:
        log.error("hook.hash_fallback_no_vlans", username=username)
        return None

    h = int(hashlib.md5(username.encode("utf-8")).hexdigest(), 16)
    vlan_config = active[h % len(active)]

    return {
        "vlan_id": vlan_config.vlan_id,
        "source": "hash_fallback",
        "rate_limit": _rate_limit_for_vlan(vlan_config.vlan_id),
    }


def _rate_limit_for_vlan(vlan_id: int) -> str:
    """Format the Mikrotik-Rate-Limit string for a given VLAN ID.

    Looks up the VLAN in _config_vlans (not the cache — config is authoritative
    for rate limits). Returns the "Xk/Yk" format string expected by FreeRADIUS
    when forwarding to Mikrotik APs, or an empty string if no rate limit is set.

    Mikrotik-Rate-Limit format: "download_kbps/upload_kbps" with 'k' suffix.
    Example: "20480k/10240k" means 20 Mbps down, 10 Mbps up.

    Args:
        vlan_id: The VLAN ID to look up.

    Returns:
        Rate limit string e.g. "20480k/10240k", or "" if both values are 0.
    """
    for vlan_config in _config_vlans:
        if vlan_config.vlan_id == vlan_id:
            down = vlan_config.rate_limit_down_kbps
            up = vlan_config.rate_limit_up_kbps
            if down == 0 and up == 0:
                return ""
            return f"{down}k/{up}k"
    return ""


# ---------------------------------------------------------------------------
# Internal helpers — reply construction
# ---------------------------------------------------------------------------


def _build_reply(username: str, vlan: dict) -> tuple:
    """Build the FreeRADIUS 3-tuple reply for a VLAN assignment.

    Constructs the RADIUS reply attributes tuple with:
      - Tunnel-Type = 13 (VLAN)
      - Tunnel-Medium-Type = 6 (IEEE-802)
      - Tunnel-Private-Group-Id = str(vlan_id)
      - Mikrotik-Rate-Limit = "Xk/Yk" (only if configured)

    Args:
        username: Authenticated username (for logging).
        vlan: Dict with at minimum vlan_id, source, rate_limit.

    Returns:
        (RLM_MODULE_UPDATED, reply_tuple, ()) — FreeRADIUS 3.x return format.
    """
    vlan_id = vlan["vlan_id"]
    rate_limit = vlan.get("rate_limit", "")
    source = vlan.get("source", "cache")

    reply = [
        ("Tunnel-Type", "13"),              # VLAN (HOOK-02)
        ("Tunnel-Medium-Type", "6"),         # IEEE-802 (HOOK-02)
        ("Tunnel-Private-Group-Id", str(vlan_id)),  # (HOOK-02)
    ]
    if rate_limit:
        reply.append(("Mikrotik-Rate-Limit", rate_limit))  # (RATE-01)

    log.info(
        "hook.vlan_assigned",
        username=username,
        vlan_id=vlan_id,
        source=source,
        rate_limit=rate_limit or "none",
    )

    return (radiusd.RLM_MODULE_UPDATED, tuple(reply), ())
