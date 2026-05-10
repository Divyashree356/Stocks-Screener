"""Delivery percentage fetching from NSE."""

import logging
import time
from typing import Optional

import requests

logger = logging.getLogger(__name__)

_DELIVERY_CACHE_TTL = 5 * 60  # 5 minutes — matches OHLCV cache, ensures same data on consecutive scans
_DELIVERY_NONE_TTL = 60        # 60 seconds — retry sooner after transient NSE outage
_delivery_cache: dict[str, tuple[Optional[float], float]] = {}  # symbol → (value, fetched_at)


class DeliveryFetcher:
    """Fetch delivery percentage data from NSE."""

    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                "Accept": "application/json, text/plain, */*",
                "Accept-Language": "en-US,en;q=0.9",
                "Referer": "https://www.nseindia.com/",
            }
        )
        self._cookies_initialized = False

    def _init_cookies(self) -> bool:
        """Hit NSE homepage to get session cookies. Required before API calls."""
        if self._cookies_initialized:
            return True
        try:
            self.session.get("https://www.nseindia.com", timeout=10)
            self._cookies_initialized = True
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
            url = f"https://www.nseindia.com/api/quote-equity?symbol={symbol}&section=trade_info"
            response = self.session.get(url, timeout=10)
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