"""Gift Nifty / Nifty futures gap signal — pre-market context for BTST.

Uses front-month Nifty futures (NSE) vs previous Nifty spot close to compute
expected gap at open. Gift Nifty (NSE IFSC) not directly accessible; Nifty
futures are the closest available proxy during market hours.

Cache TTL: 15 minutes (intraday signal, changes during pre-market).
"""

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

logger = logging.getLogger(__name__)

_CACHE_KEY = "gift_nifty"
_CACHE_TTL = 900  # 15 minutes


@dataclass
class GiftNiftyData:
    futures_price: Optional[float]      # front-month Nifty futures last price
    nifty_prev_close: Optional[float]   # previous Nifty spot close
    gap_pct: Optional[float]            # (futures - prev_close) / prev_close * 100
    contract: str = ""                  # e.g. "NIFTY 28-Apr-2026"
    as_of: str = ""

    @property
    def gap_direction(self) -> str:
        if self.gap_pct is None:
            return "unknown"
        if self.gap_pct >= 0.2:
            return "gap-up"
        if self.gap_pct <= -0.2:
            return "gap-down"
        return "flat"

    @property
    def verdict(self) -> str:
        if self.gap_pct is None:
            return "UNKNOWN"
        if self.gap_pct >= 0.3:
            return "FAVORABLE"
        if self.gap_pct <= -0.5:
            return "CAUTION"
        return "NEUTRAL"


def fetch_gift_nifty() -> GiftNiftyData:
    """Return GiftNiftyData. Uses 15-min cache; fetches live if stale."""
    cached = _load_cache()
    if cached is not None:
        return cached

    data = _fetch_live()
    _save_cache(data)
    return data


def _fetch_live() -> GiftNiftyData:
    import tempfile
    # Attempt 1: NSE library. _req is the only available interface for live Nifty futures —
    # the library has no public method for derivatives live data.
    try:
        from nse import NSE
        n = NSE(tempfile.gettempdir())

        fut_resp = n._req("https://www.nseindia.com/api/liveEquity-derivatives?index=nse50_fut")
        fut_data = fut_resp.json() if hasattr(fut_resp, "json") else fut_resp
        futures_list = fut_data.get("data", [])

        futures_price = None
        contract = ""
        if futures_list:
            front = futures_list[0]  # nearest expiry first
            futures_price = front.get("lastPrice")
            contract = front.get("contract", "")

        nifty_prev_close = _get_nifty_prev_close(n)

        gap_pct = None
        if futures_price and nifty_prev_close:
            gap_pct = round((futures_price - nifty_prev_close) / nifty_prev_close * 100, 2)

        return GiftNiftyData(
            futures_price=futures_price,
            nifty_prev_close=nifty_prev_close,
            gap_pct=gap_pct,
            contract=contract,
            as_of=datetime.now().isoformat(timespec="minutes"),
        )
    except Exception as e:
        logger.debug("Gift Nifty NSE fetch failed: %s — trying yfinance fallback", e)

    # Attempt 2: yfinance ^NSEI spot day-change as proxy (no futures data available)
    return _fetch_yfinance_fallback()


def _fetch_yfinance_fallback() -> GiftNiftyData:
    """Estimate gap from Nifty spot day change via yfinance. Less precise than futures price."""
    try:
        import yfinance as yf
        ticker = yf.Ticker("^NSEI")
        hist = ticker.history(period="2d")
        closes = hist["Close"].dropna()
        if len(closes) >= 2:
            prev_close = round(float(closes.iloc[-2]), 2)
            live = ticker.fast_info.last_price
            last = round(float(live if live and live > 0 else closes.iloc[-1]), 2)
            gap_pct = round((last - prev_close) / prev_close * 100, 2)
            return GiftNiftyData(
                futures_price=last,
                nifty_prev_close=prev_close,
                gap_pct=gap_pct,
                contract="NIFTY (spot proxy)",
                as_of=datetime.now().isoformat(timespec="minutes"),
            )
    except Exception as e:
        logger.debug("Gift Nifty yfinance fallback failed: %s", e)
    return GiftNiftyData(futures_price=None, nifty_prev_close=None, gap_pct=None)


def _get_nifty_prev_close(n) -> Optional[float]:
    try:
        indices = n.listIndices()
        for item in indices.get("data", []):
            if isinstance(item, dict) and item.get("indexSymbol") == "NIFTY 50":
                return item.get("previousClose")
    except Exception:
        pass
    return None


def _load_cache() -> Optional[GiftNiftyData]:
    from src.storage.cache_store import cache_store
    data = cache_store.get(_CACHE_KEY, _CACHE_TTL)
    if data is None:
        return None
    return GiftNiftyData(
        futures_price=data.get("futures_price"),
        nifty_prev_close=data.get("nifty_prev_close"),
        gap_pct=data.get("gap_pct"),
        contract=data.get("contract", ""),
        as_of=data.get("as_of", ""),
    )


def _save_cache(data: GiftNiftyData) -> None:
    from src.storage.cache_store import cache_store
    cache_store.set(_CACHE_KEY, {
        "futures_price": data.futures_price,
        "nifty_prev_close": data.nifty_prev_close,
        "gap_pct": data.gap_pct,
        "contract": data.contract,
        "as_of": data.as_of,
    })
