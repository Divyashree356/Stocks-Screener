"""Delivery percentage fetching from NSE."""

import logging
import threading
import time
from typing import Optional

import requests

logger = logging.getLogger(__name__)

_DELIVERY_CACHE_TTL = 5 * 60  # 5 minutes — matches OHLCV cache, ensures same data on consecutive scans
_DELIVERY_NONE_TTL = 60        # 60 seconds — retry sooner after transient NSE outage
_delivery_cache: dict[str, tuple[Optional[float], float]] = {}  # symbol → (value, fetched_at)

_NSE_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.nseindia.com/",
}
_NSE_COOKIE_TIMEOUT = 10  # homepage can be slow; generous timeout for cookie init
_NSE_TIMEOUT = 3          # API calls: fast-fail — NSE rejects quickly when unavailable

# Thread-local sessions: each thread gets its own Session + cookie state,
# eliminating connection-pool contention under parallel scan.
_thread_local = threading.local()


def _get_thread_session() -> tuple[requests.Session, bool]:
    """Return (session, cookies_initialized) for the current thread."""
    if not hasattr(_thread_local, "session"):
        s = requests.Session()
        s.headers.update(_NSE_HEADERS)
        _thread_local.session = s
        _thread_local.cookies_initialized = False
    return _thread_local.session, _thread_local.cookies_initialized


def _mark_cookies_initialized() -> None:
    _thread_local.cookies_initialized = True


class DeliveryFetcher:
    """Fetch delivery percentage data from NSE."""

    def __init__(self):
        pass  # sessions are thread-local; no shared state needed

    def _init_cookies(self) -> bool:
        """Hit NSE homepage to get session cookies for current thread."""
        session, initialized = _get_thread_session()
        if initialized:
            return True
        try:
            session.get("https://www.nseindia.com", timeout=_NSE_COOKIE_TIMEOUT)
            _mark_cookies_initialized()
            return True
        except Exception as e:
            logger.debug(f"NSE cookie init failed: {e}")
            return False

    def _strip_suffix(self, symbol: str) -> str:
        """Remove .NS or .BO suffix."""
        return symbol.replace(".NS", "").replace(".BO", "")

    def get_delivery_percent(self, symbol: str) -> Optional[float]:
        """Get delivery percentage for a symbol."""
        clean_symbol = self._strip_suffix(symbol)

        # 1. In-memory cache (same process, no disk I/O)
        cached = _delivery_cache.get(clean_symbol)
        if cached is not None:
            value, fetched_at = cached
            ttl = _DELIVERY_NONE_TTL if value is None else _DELIVERY_CACHE_TTL
            if time.time() - fetched_at < ttl:
                return value

        # 2. Disk cache (cross-process, survives restart)
        try:
            from src.storage.cache_store import cache_store
            disk = cache_store.get(f"delivery:{clean_symbol}", _DELIVERY_CACHE_TTL)
            if disk is not None:
                result = disk.get("value")  # may be None (cached miss)
                _delivery_cache[clean_symbol] = (result, time.time())
                return result
        except Exception:
            pass

        # 3. Live fetch from NSE
        result = self._fetch_via_nsemine(clean_symbol)
        if result is None:
            result = self._fetch_via_nse_api(clean_symbol)

        # Cache in memory always; skip disk when None so next process retries immediately
        _delivery_cache[clean_symbol] = (result, time.time())
        if result is not None:
            try:
                from src.storage.cache_store import cache_store
                cache_store.set(f"delivery:{clean_symbol}", {"value": result})
            except Exception:
                pass

        return result

    def _fetch_via_nsemine(self, symbol: str) -> Optional[float]:
        """Try fetching via nsemine library."""
        try:
            from nsemine import NSEMine

            nse_mine = NSEMine()
            quote = nse_mine.get_quote(symbol)
            if quote and "deliveryPercent" in quote:
                return float(quote["deliveryPercent"])
        except Exception as e:
            logger.debug(f"nsemine fetch failed for {symbol}: {e}")

        return None

    def _fetch_via_nse_api(self, symbol: str) -> Optional[float]:
        """Fetch directly from NSE API."""
        try:
            if not self._init_cookies():
                return None
            session, _ = _get_thread_session()
            url = f"https://www.nseindia.com/api/quote-equity?symbol={symbol}&section=trade_info"
            response = session.get(url, timeout=_NSE_TIMEOUT)
            response.raise_for_status()
            data = response.json()

            # Primary path: securityWiseDP.deliveryToTradedQuantity
            sdp = data.get("securityWiseDP", {})
            if sdp and "deliveryToTradedQuantity" in sdp:
                return float(sdp["deliveryToTradedQuantity"])

            # Fallback: top-level (older NSE API format)
            if "deliveryToTradedQuantity" in data:
                return float(data["deliveryToTradedQuantity"])

        except Exception as e:
            logger.debug(f"NSE API fetch failed for {symbol}: {e}")

        return None