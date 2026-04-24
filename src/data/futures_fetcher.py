"""Futures premium fetcher — NSE front-month FUTSTK vs spot price."""

import logging
import time
from typing import Optional

import requests

import config

logger = logging.getLogger(__name__)

_CACHE_TTL = 300  # 5 minutes


class FuturesFetcher:
    """Fetch front-month futures price from NSE and compute premium vs spot.

    Only meaningful during market hours — returns None outside 9:15–15:30 IST.
    Caches per-symbol for 5 minutes to avoid hammering NSE during bulk scans.
    """

    def __init__(self):
        self._cache: dict = {}  # symbol → (timestamp, premium_pct)
        self._session: Optional[requests.Session] = None

    def _get_session(self) -> requests.Session:
        if self._session is None:
            self._session = requests.Session()
            self._session.headers.update({
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                "Accept": "application/json, text/plain, */*",
                "Accept-Language": "en-US,en;q=0.9",
                "Referer": "https://www.nseindia.com",
            })
            try:
                self._session.get("https://www.nseindia.com", timeout=10)
            except Exception:
                pass  # best-effort cookie prime
        return self._session

    def get_futures_premium(self, symbol: str) -> Optional[float]:
        """Return front-month futures premium over spot (%).

        Positive = futures above spot (bullish expectation).
        Negative = futures below spot (contango/discount).
        None = market closed, not an F&O stock, or fetch failed.
        """
        from src.market.market_hours import is_market_open_simple
        if not is_market_open_simple():
            return None

        clean = symbol.replace(".NS", "").replace(".BO", "").upper()

        # Cache hit
        cached = self._cache.get(clean)
        if cached is not None:
            ts, premium = cached
            if time.time() - ts < _CACHE_TTL:
                return premium

        premium = self._fetch_premium(clean)
        self._cache[clean] = (time.time(), premium)
        return premium

    def _fetch_premium(self, symbol: str) -> Optional[float]:
        try:
            session = self._get_session()
            url = f"https://www.nseindia.com/api/quote-derivative?symbol={symbol}"
            resp = session.get(url, timeout=10)

            if resp.status_code != 200:
                return None

            data = resp.json()

            spot = data.get("underlyingValue")
            if not spot or spot == "-":
                return None
            spot = float(spot)
            if spot <= 0:
                return None

            # Find front-month Stock Futures contract (first entry by expiry)
            stocks = data.get("stocks", [])
            futures_entries = [
                s for s in stocks
                if s.get("metadata", {}).get("instrumentType") == "Stock Futures"
            ]
            if not futures_entries:
                return None

            # Front month = earliest expiry (first in list, NSE sorts ascending)
            front = futures_entries[0]
            futures_price = front.get("metadata", {}).get("lastPrice")
            if futures_price is None:
                return None
            futures_price = float(futures_price)
            if futures_price <= 0:
                return None

            premium_pct = round((futures_price - spot) / spot * 100, 3)
            logger.debug(f"Futures premium {symbol}: spot={spot:.2f} fut={futures_price:.2f} premium={premium_pct:+.3f}%")
            return premium_pct

        except Exception as e:
            logger.debug(f"futures_premium fetch failed {symbol}: {e}")
            return None
