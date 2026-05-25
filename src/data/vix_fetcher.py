"""India VIX fetcher from NSE allIndices API."""

import logging
import time
from typing import Optional

import requests

logger = logging.getLogger(__name__)

_VIX_CACHE_TTL = 60 * 60  # 1 hour — VIX is a daily index, refreshes once per day
_vix_cache: tuple[Optional[float], float] = (None, 0.0)  # (value, fetched_at)

_NSE_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.nseindia.com/",
}
_NSE_TIMEOUT = 5


def get_india_vix() -> Optional[float]:
    """Fetch current India VIX from NSE allIndices API.

    Returns last traded VIX value, or None if fetch fails.
    Cached for 1 hour — VIX is a daily index value.
    Fails open: caller should proceed without gate if None returned.
    """
    global _vix_cache
    value, fetched_at = _vix_cache
    if value is not None and (time.time() - fetched_at) < _VIX_CACHE_TTL:
        return value

    try:
        session = requests.Session()
        session.headers.update(_NSE_HEADERS)
        session.get("https://www.nseindia.com", timeout=_NSE_TIMEOUT)
        r = session.get("https://www.nseindia.com/api/allIndices", timeout=_NSE_TIMEOUT)
        r.raise_for_status()
        for item in r.json().get("data", []):
            if item.get("indexSymbol") == "INDIA VIX":
                vix = float(item["last"])
                _vix_cache = (vix, time.time())
                logger.debug(f"India VIX fetched from NSE: {vix}")
                return vix
        logger.warning("India VIX not found in NSE allIndices response")
    except Exception as e:
        logger.warning(f"India VIX fetch failed (fail-open): {e}")

    return None
