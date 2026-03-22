"""Delivery percentage fetcher for NSE stocks."""

import logging
import requests
from typing import Optional

logger = logging.getLogger(__name__)


class DeliveryFetcher:
    """Fetch delivery percentage data from NSE sources."""

    def __init__(self):
        self._session: Optional[requests.Session] = None

    def _strip_suffix(self, symbol: str) -> str:
        """Strip .NS or .BO suffix from symbol."""
        for suffix in (".NS", ".BO", ".ns", ".bo"):
            if symbol.endswith(suffix):
                return symbol[: -len(suffix)]
        return symbol

    def get_delivery_percent(self, symbol: str) -> Optional[float]:
        """Get delivery percentage for a symbol.

        Tries nsemine first, then falls back to direct NSE API.
        Returns None if both fail.

        Args:
            symbol: Stock symbol (with or without .NS/.BO suffix)

        Returns:
            Delivery percentage as float (e.g. 45.2 means 45.2%), or None
        """
        clean_symbol = self._strip_suffix(symbol)

        # Primary: nsemine library
        result = self._fetch_via_nsemine(clean_symbol)
        if result is not None:
            return result

        # Fallback: direct NSE API
        result = self._fetch_via_nse_api(clean_symbol)
        if result is not None:
            return result

        logger.warning(
            "Delivery %% unavailable for %s — nsemine failed, NSE API failed",
            clean_symbol,
        )
        return None

    def _fetch_via_nsemine(self, symbol: str) -> Optional[float]:
        """Fetch delivery % using nsemine library."""
        try:
            from nsemine import NSEMine

            nse = NSEMine()
            data = nse.get_quote(symbol)

            if data and isinstance(data, dict):
                delivery_pct = data.get("deliveryToTradedQuantity")
                if delivery_pct is not None:
                    return float(delivery_pct)

            return None
        except Exception as e:
            logger.debug("nsemine failed for %s: %s", symbol, e)
            return None

    def _fetch_via_nse_api(self, symbol: str) -> Optional[float]:
        """Fetch delivery % via direct NSE API with session cookies."""
        try:
            if self._session is None:
                self._session = requests.Session()
                self._session.headers.update(
                    {
                        "User-Agent": (
                            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                            "AppleWebKit/537.36 (KHTML, like Gecko) "
                            "Chrome/120.0.0.0 Safari/537.36"
                        ),
                        "Accept": "application/json, text/plain, */*",
                        "Accept-Language": "en-US,en;q=0.9",
                        "Referer": "https://www.nseindia.com/",
                    }
                )
                # Step 1: Hit main page to get cookies
                self._session.get("https://www.nseindia.com", timeout=10)

            # Step 2: Fetch trade info
            url = (
                f"https://www.nseindia.com/api/quote-equity"
                f"?symbol={symbol}&section=trade_info"
            )
            resp = self._session.get(url, timeout=10)
            resp.raise_for_status()
            data = resp.json()

            delivery_pct = data.get("deliveryToTradedQuantity")
            if delivery_pct is not None:
                return float(delivery_pct)

            # Try nested structure
            market_data = data.get("marketDeptOrderBook", {})
            trade_info = market_data.get("tradeInfo", {})
            delivery_pct = trade_info.get("deliveryToTradedQuantity")
            if delivery_pct is not None:
                return float(delivery_pct)

            # Try securityWiseDP
            sec_dp = data.get("securityWiseDP", {})
            delivery_pct = sec_dp.get("deliveryToTradedQuantity")
            if delivery_pct is not None:
                return float(delivery_pct)

            return None
        except Exception as e:
            logger.debug("NSE API failed for %s: %s", symbol, e)
            # Reset session on failure so next call retries cookies
            self._session = None
            return None