"""Market breadth calculation — % of Nifty 50 stocks above SMA20."""

import logging
from datetime import datetime, timedelta
from typing import Optional

import pandas as pd
import yfinance as yf

logger = logging.getLogger(__name__)

# Thresholds
BREADTH_WEAK_THRESHOLD      = 40.0   # < 40% above SMA20 → weak breadth
BREADTH_VERY_WEAK_THRESHOLD = 25.0   # < 25% above SMA20 → very weak
BREADTH_PENALTY_WEAK        = 5      # confidence deduction
BREADTH_PENALTY_VERY_WEAK   = 10     # confidence deduction
CACHE_MINUTES               = 60


class MarketBreadth:
    """Calculates and caches % of Nifty 50 stocks above their 20-day SMA.

    Fetched once per hour using yfinance batch download (single network call).
    Used by BTSTScreener to apply a blanket confidence penalty during broad
    distribution phases — catches weakness that the regime detector (Nifty index
    level) might miss when a few large-caps prop up the index.
    """

    def __init__(self):
        self._cached_pct: Optional[float] = None
        self._cached_at: Optional[datetime] = None
        self._nifty50_symbols = [
            "ADANIENT", "ADANIPORTS", "APOLLOHOSP", "ASIANPAINT", "AXISBANK",
            "BAJAJ-AUTO", "BAJAJFINSV", "BAJFINANCE", "BHARTIARTL", "BPCL",
            "BRITANNIA", "CIPLA", "COALINDIA", "DIVISLAB", "DRREDDY",
            "EICHERMOT", "GRASIM", "HCLTECH", "HDFCBANK", "HDFCLIFE",
            "HEROMOTOCO", "HINDALCO", "HINDUNILVR", "ICICIBANK", "INDUSINDBK",
            "INFY", "ITC", "JSWSTEEL", "KOTAKBANK", "LT",
            "M&M", "MARUTI", "NESTLEIND", "NTPC", "ONGC",
            "POWERGRID", "RELIANCE", "SBILIFE", "SBIN", "SHRIRAMFIN",
            "SUNPHARMA", "TATACONSUM", "TATAMOTORS", "TATASTEEL", "TCS",
            "TECHM", "TITAN", "TRENT", "ULTRACEMCO", "WIPRO",
        ]

    def get_breadth_pct(self) -> Optional[float]:
        """Return % of Nifty 50 stocks currently above their 20-day SMA.

        Returns None if data fetch fails. Result is cached for CACHE_MINUTES.
        """
        if self._is_cache_valid():
            return self._cached_pct

        pct = self._calculate_breadth()
        self._cached_pct = pct
        self._cached_at = datetime.now()
        return pct

    def get_penalty(self) -> tuple[int, Optional[str]]:
        """Return (confidence_penalty, reasoning_text) based on current breadth.

        Returns (0, None) if breadth data is unavailable or breadth is healthy.
        """
        pct = self.get_breadth_pct()
        if pct is None:
            return 0, None

        if pct < BREADTH_VERY_WEAK_THRESHOLD:
            return (
                BREADTH_PENALTY_VERY_WEAK,
                f"Very weak breadth: only {pct:.0f}% of Nifty50 above SMA20 — broad distribution"
            )
        elif pct < BREADTH_WEAK_THRESHOLD:
            return (
                BREADTH_PENALTY_WEAK,
                f"Weak breadth: {pct:.0f}% of Nifty50 above SMA20 — selective participation"
            )
        return 0, None

    def _is_cache_valid(self) -> bool:
        if self._cached_at is None:
            return False
        return datetime.now() - self._cached_at < timedelta(minutes=CACHE_MINUTES)

    def _calculate_breadth(self) -> Optional[float]:
        """Fetch 25 days of close prices for all Nifty 50 stocks and count
        how many are currently trading above their 20-day SMA."""
        try:
            symbols_ns = [f"{s}.NS" for s in self._nifty50_symbols]
            df = yf.download(
                symbols_ns,
                period="2mo",
                interval="1d",
                auto_adjust=True,
                actions=False,
                progress=False,
            )

            if df.empty:
                return None

            # Extract Close prices — multi-ticker download returns MultiIndex columns
            if isinstance(df.columns, pd.MultiIndex):
                closes = df["Close"]
            else:
                closes = df[["Close"]]

            if closes.empty or len(closes) < 21:
                return None

            above_sma = 0
            total = 0
            for col in closes.columns:
                series = closes[col].dropna()
                if len(series) < 21:
                    continue
                sma20 = series.rolling(20).mean().iloc[-1]
                current = series.iloc[-1]
                if pd.isna(sma20) or pd.isna(current):
                    continue
                total += 1
                if current > sma20:
                    above_sma += 1

            if total == 0:
                return None

            pct = (above_sma / total) * 100
            logger.debug(f"Market breadth: {above_sma}/{total} ({pct:.1f}%) above SMA20")
            return round(pct, 1)

        except Exception as e:
            logger.warning(f"Market breadth calculation failed: {e}")
            return None
