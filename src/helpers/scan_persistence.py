"""Scan result persistence — tracks BUY signals across runs for signal confirmation."""

import json
import logging
from datetime import datetime, timedelta
from pathlib import Path

logger = logging.getLogger(__name__)

_CACHE_FILE = Path("data/cache/scan_persistence.json")
_STALE_HOURS = 24


def _load_cache() -> dict:
    if not _CACHE_FILE.exists():
        return {}
    try:
        return json.loads(_CACHE_FILE.read_text())
    except Exception:
        return {}


def _save_cache(data: dict):
    _CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
    _CACHE_FILE.write_text(json.dumps(data, indent=2))


def _source_key(source_label: str) -> str:
    return source_label.lower().replace(" ", "_").replace("|", "_").replace(":", "_")


def load_last_scan(source_label: str) -> tuple[set, datetime | None]:
    """Return (symbols_set, timestamp) from the prior scan, or (empty set, None) if stale/missing."""
    key = _source_key(source_label)
    entry = _load_cache().get(key)
    if not entry:
        return set(), None
    try:
        ts = datetime.fromisoformat(entry["timestamp"])
        if datetime.now() - ts > timedelta(hours=_STALE_HOURS):
            return set(), None
        return set(entry["symbols"]), ts
    except Exception:
        return set(), None


def save_scan_results(source_label: str, symbols: list[str]):
    """Persist current scan's BUY symbols as the new baseline for this source."""
    key = _source_key(source_label)
    cache = _load_cache()
    cache[key] = {
        "symbols": symbols,
        "timestamp": datetime.now().isoformat(),
    }
    _save_cache(cache)
