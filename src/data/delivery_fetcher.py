"""Delivery percentage fetching from NSE."""

import logging
from typing import Optional

import requests

logger = logging.getLogger(__name__)


class DeliveryFetcher:
    """Fetch delivery percentage data from NSE."""

    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.0",
                "Accept": "application/json, text/plain, */*",
                "Accept-Language": "en-US,en;q=0.9",
            }
        )

    def _strip_suffix(self, symbol: str) -> str:
        """Remove .NS or .BO suffix."""
        return symbol.replace(".NS", "").replace(".BO", "")

    def get_delivery_percent(self, symbol: str) -> Optional[float]:
        """Get delivery percentage for a symbol."""
        clean_symbol = self._strip_suffix(symbol)

        # Try nsemine first
        result = self._fetch_via_nsemine(clean_symbol)
        if result is not None:
            return result

        # Fallback to NSE API
        return self._fetch_via_nse_api(clean_symbol)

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
            url = f"https://www.nseindia.com/api/quote-equity?symbol={symbol}&section=trade_info"
            response = self.session.get(url, timeout=10)
            response.raise_for_status()
            data = response.json()

            if "deliveryToTradedQuantity" in data:
                return float(data["deliveryToTradedQuantity"])

            # Alternative field name
            if "delivery" in data:
                return float(data["delivery"])

        except Exception as e:
            logger.debug(f"NSE API fetch failed for {symbol}: {e}")

        return None