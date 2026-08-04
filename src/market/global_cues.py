"""Global market cues — pre-market context for BTST/overnight risk decisions.

Fetches US markets, Asia, crude oil, and USD/INR via yfinance.
Daily disk cache — fetched once, free on subsequent calls.

Sentiment → allocation multiplier:
  bullish  (0-1 red signals) → 1.0×
  mixed    (2 red signals)   → 0.8×
  bearish  (3+ red signals)  → 0.5×
"""

import logging
from dataclasses import dataclass, field
from datetime import date
from typing import Optional

logger = logging.getLogger(__name__)

_CACHE_KEY = "global_cues"
_CACHE_TTL = 86400  # 1 day

_TICKERS = {
    "sp500":    "^GSPC",
    "nasdaq":   "^IXIC",
    "dow":      "^DJI",
    "nikkei":   "^N225",
    "hangseng": "^HSI",
    "crude":    "CL=F",
    "usdinr":   "USDINR=X",
}


@dataclass
class GlobalCues:
    sp500_change: Optional[float] = None
    nasdaq_change: Optional[float] = None
    dow_change: Optional[float] = None
    nikkei_change: Optional[float] = None
    hangseng_change: Optional[float] = None
    crude_change: Optional[float] = None
    usdinr: Optional[float] = None
    as_of: str = ""

    @property
    def sentiment(self) -> str:
        red = self._red_count()
        if red >= 3:
            return "bearish"
        if red == 2:
            return "mixed"
        return "bullish"

    @property
    def allocation_multiplier(self) -> float:
        return {"bullish": 1.0, "mixed": 0.8, "bearish": 0.5}[self.sentiment]

    @property
    def crude_elevated(self) -> bool:
        return self.crude_change is not None and self.crude_change >= 2.0

    @property
    def tech_selloff(self) -> bool:
        return self.nasdaq_change is not None and self.nasdaq_change <= -1.0

    @property
    def gap_down_risk(self) -> bool:
        """True if US markets suggest gap-down opening for Nifty."""
        sp_neg = self.sp500_change is not None and self.sp500_change <= -0.5
        dow_neg = self.dow_change is not None and self.dow_change <= -0.5
        return sp_neg or dow_neg

    def _red_count(self) -> int:
        count = 0
        for val in [self.sp500_change, self.nasdaq_change, self.dow_change]:
            if val is not None and val <= -0.5:
                count += 1
        return count


def fetch_global_cues() -> GlobalCues:
    """Return today's GlobalCues. Reads daily cache; fetches once if stale."""
    cached = _load_cache()
    if cached is not None:
        return cached

    cues = _fetch_live()
    # Only cache a full success — a partial fetch failure (one flaky ticker among
    # seven) would otherwise lock that field at None for the rest of the day.
    # Mirrors delivery_fetcher's short-TTL-on-failure pattern.
    if all(v is not None for v in (
        cues.sp500_change, cues.nasdaq_change, cues.dow_change, cues.nikkei_change,
        cues.hangseng_change, cues.crude_change, cues.usdinr,
    )):
        _save_cache(cues)
    return cues


# ── fetch ──────────────────────────────────────────────────────────────────────

def _fetch_live() -> GlobalCues:
    import yfinance as yf

    results = {}
    for key, ticker in _TICKERS.items():
        try:
            hist = yf.Ticker(ticker).history(period="2d")
            closes = hist["Close"].dropna()
            if len(closes) >= 2:
                prev = float(closes.iloc[-2])
                last = float(closes.iloc[-1])
                if key == "usdinr":
                    results[key] = round(last, 2)
                else:
                    results[key] = round((last - prev) / prev * 100, 2)
            elif len(closes) == 1:
                if key == "usdinr":
                    results[key] = round(float(closes.iloc[-1]), 2)
                else:
                    results[key] = None
        except Exception as e:
            logger.debug("Global cues fetch failed for %s: %s", ticker, e)
            results[key] = None

    return GlobalCues(
        sp500_change=results.get("sp500"),
        nasdaq_change=results.get("nasdaq"),
        dow_change=results.get("dow"),
        nikkei_change=results.get("nikkei"),
        hangseng_change=results.get("hangseng"),
        crude_change=results.get("crude"),
        usdinr=results.get("usdinr"),
        as_of=date.today().isoformat(),
    )


# ── cache ──────────────────────────────────────────────────────────────────────

def _load_cache() -> Optional[GlobalCues]:
    from src.storage.cache_store import cache_store
    data = cache_store.get(_CACHE_KEY, _CACHE_TTL)
    if data is None or data.get("date") != date.today().isoformat():
        return None
    return GlobalCues(
        sp500_change=data.get("sp500_change"),
        nasdaq_change=data.get("nasdaq_change"),
        dow_change=data.get("dow_change"),
        nikkei_change=data.get("nikkei_change"),
        hangseng_change=data.get("hangseng_change"),
        crude_change=data.get("crude_change"),
        usdinr=data.get("usdinr"),
        as_of=data["date"],
    )


def _save_cache(cues: GlobalCues) -> None:
    from src.storage.cache_store import cache_store
    cache_store.set(_CACHE_KEY, {
        "date": cues.as_of,
        "sp500_change": cues.sp500_change,
        "nasdaq_change": cues.nasdaq_change,
        "dow_change": cues.dow_change,
        "nikkei_change": cues.nikkei_change,
        "hangseng_change": cues.hangseng_change,
        "crude_change": cues.crude_change,
        "usdinr": cues.usdinr,
    })
