"""Market breadth — % of Nifty 50 stocks above their 20-day SMA.

ONE rule for live (MarketBreadth) and sim (PaperTrader._precompute_breadth) — P1-5:
  - names = current Nifty 50 from IndexFetcher (live NSE → 7d cache → stale cache → fallback list)
  - breadth_series / breadth_pct compute the same number from a closes frame
  - live drops today's forming bar (finished bar only, same rule as P0-5)
"""

import logging
from datetime import datetime, timedelta
from typing import List, Optional

import pandas as pd
import yfinance as yf

logger = logging.getLogger(__name__)

# Thresholds
BREADTH_WEAK_THRESHOLD      = 40.0   # < 40% above SMA20 → weak breadth
BREADTH_VERY_WEAK_THRESHOLD = 25.0   # < 25% above SMA20 → very weak
BREADTH_PENALTY_WEAK        = 5      # confidence deduction
BREADTH_PENALTY_VERY_WEAK   = 10     # confidence deduction
CACHE_MINUTES               = 60
_SMA = 20


def nifty50_symbols() -> List[str]:
    """Current Nifty 50 names (".NS"), via IndexFetcher's live-first fallback chain."""
    from src.data.index_fetcher import IndexFetcher
    return list(IndexFetcher().get_index_symbols("nifty50"))


def breadth_series(closes: pd.DataFrame) -> pd.Series:
    """% of symbols with close > own SMA20, per date. closes: index=dates, columns=symbols.

    Each symbol uses its own valid bars (NaNs dropped); a symbol counts on a date only
    when it has a close and a full 20-bar SMA there.
    """
    above, valid = {}, {}
    for col in closes.columns:
        s = closes[col].dropna()
        if len(s) < _SMA:
            continue
        sma = s.rolling(_SMA).mean()
        ok = sma.notna()
        above[col] = (s > sma) & ok
        valid[col] = ok
    if not valid:
        return pd.Series(dtype=float)
    # float counts: bool+NaN frames are object dtype → int/0 raised ZeroDivisionError
    a = pd.DataFrame(above).astype(float).fillna(0.0).sum(axis=1)
    v = pd.DataFrame(valid).astype(float).fillna(0.0).sum(axis=1)
    v = v[v > 0]
    out = a.loc[v.index] / v * 100
    return out.round(1)


def breadth_pct(closes: pd.DataFrame) -> Optional[float]:
    """Breadth on the last date of `closes` (None if not computable)."""
    s = breadth_series(closes)
    return float(s.iloc[-1]) if len(s) else None


def breadth_penalty(pct: Optional[float]) -> tuple[int, Optional[str]]:
    """(confidence_penalty, reason) for a breadth %. Shared by live + sim."""
    if pct is None:
        return 0, None
    if pct < BREADTH_VERY_WEAK_THRESHOLD:
        return BREADTH_PENALTY_VERY_WEAK, f"Very weak breadth: only {pct:.0f}% of Nifty50 above SMA20 — broad distribution"
    if pct < BREADTH_WEAK_THRESHOLD:
        return BREADTH_PENALTY_WEAK, f"Weak breadth: {pct:.0f}% of Nifty50 above SMA20 — selective participation"
    return 0, None


def _finished(closes: pd.DataFrame) -> pd.DataFrame:
    """Drop today's still-forming bar during market hours (P0-5 rule)."""
    from src.core.screener import _has_forming_bar
    return closes.iloc[:-1] if len(closes) > 1 and _has_forming_bar(closes) else closes


class MarketBreadth:
    """Live breadth, cached CACHE_MINUTES. Used by BTSTScreener for a blanket confidence
    penalty during broad distribution — catches weakness the Nifty-level regime misses
    when a few large-caps prop up the index."""

    def __init__(self):
        self._cached_pct: Optional[float] = None
        self._cached_at: Optional[datetime] = None

    def get_breadth_pct(self) -> Optional[float]:
        if self._is_cache_valid():
            return self._cached_pct
        pct = self._calculate_breadth()
        self._cached_pct = pct
        self._cached_at = datetime.now()
        return pct

    def get_penalty(self) -> tuple[int, Optional[str]]:
        """(confidence_penalty, reasoning_text); (0, None) if unavailable or healthy."""
        return breadth_penalty(self.get_breadth_pct())

    def _is_cache_valid(self) -> bool:
        if self._cached_at is None:
            return False
        return datetime.now() - self._cached_at < timedelta(minutes=CACHE_MINUTES)

    def _calculate_breadth(self) -> Optional[float]:
        try:
            df = yf.download(
                nifty50_symbols(), period="3mo", interval="1d",
                auto_adjust=True, actions=False, progress=False,
            )
            if df.empty:
                return None
            from src.data.stock_fetcher import blank_fake_bars
            df = blank_fake_bars(df.swaplevel(axis=1) if isinstance(df.columns, pd.MultiIndex)
                                 and "Close" in df.columns.get_level_values(0) else df)  # P4-4d
            if isinstance(df.columns, pd.MultiIndex):
                df = df.swaplevel(axis=1)
            closes = df["Close"] if isinstance(df.columns, pd.MultiIndex) else df[["Close"]]
            pct = breadth_pct(_finished(closes))
            logger.debug(f"Market breadth: {pct}% above SMA20")
            return pct
        except Exception as e:
            logger.warning(f"Market breadth calculation failed: {e}")
            return None
