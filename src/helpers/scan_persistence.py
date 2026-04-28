"""Scan result persistence — tracks BUY signals across runs for signal confirmation.

Global symbol registry: a symbol is "confirmed" if it appeared as BUY in a prior
scan with the same mode within TTL_HOURS. Source label (index set) is ignored so
switching --indices doesn't invalidate confirmation.
"""

import logging
import time

logger = logging.getLogger(__name__)

_CACHE_KEY = "scan_persistence"
TTL_HOURS = 2  # symbol stays confirmed for 2 hours after last seen


def _load() -> dict:
    from src.storage.cache_store import cache_store
    data = cache_store.get(_CACHE_KEY, 86400) or {}  # blob TTL 24h; per-symbol eviction below
    cutoff = time.time() - TTL_HOURS * 3600
    return {k: v for k, v in data.items() if v.get("ts", 0) > cutoff}


def _save(data: dict) -> None:
    from src.storage.cache_store import cache_store
    cache_store.set(_CACHE_KEY, data)


def is_confirmed(symbol: str, mode: str) -> bool:
    """True if symbol was seen as BUY in a prior scan with same mode within TTL."""
    data = _load()
    entry = data.get(symbol)
    if not entry:
        return False
    if entry.get("mode") != mode:
        return False
    return time.time() - entry.get("ts", 0) <= TTL_HOURS * 3600


def mark_seen(symbols: list[str], mode: str) -> None:
    """Record symbols as BUY for this mode at current timestamp."""
    data = _load()
    now = time.time()
    for sym in symbols:
        data[sym] = {"ts": now, "mode": mode}
    # Evict entries older than TTL to keep file small
    cutoff = now - TTL_HOURS * 3600
    data = {k: v for k, v in data.items() if v.get("ts", 0) > cutoff}
    _save(data)
