"""Sector strength filter — checks if a stock's NSE sector index is trending up."""

import logging
from datetime import datetime, timedelta
from typing import Optional

import pandas as pd
import yfinance as yf

logger = logging.getLogger(__name__)

CACHE_MINUTES = 60

# Maps yfinance `sector` field → NSE sector index ticker
SECTOR_INDEX_MAP = {
    "Financial Services":       "^NSEBANK",
    "Banking":                  "^NSEBANK",
    "Information Technology":   "^CNXIT",
    "Technology":               "^CNXIT",
    "Healthcare":               "^CNXPHARMA",
    "Pharmaceuticals":          "^CNXPHARMA",
    "Automobile":               "^CNXAUTO",
    "Consumer Cyclical":        "^CNXAUTO",
    "Consumer Defensive":       "^CNXFMCG",
    "Consumer Staples":         "^CNXFMCG",
    "Basic Materials":          "^CNXMETAL",
    "Metals & Mining":          "^CNXMETAL",
    "Energy":                   "^CNXENERGY",
    "Utilities":                "^CNXENERGY",
    "Real Estate":              "^CNXREALTY",
    "Communication Services":   "^CNXMEDIA",
    "Industrials":              "^CNXINFRA",
}

# Penalty / bonus values
PENALTY_WEAK_SECTOR    = 5    # sector below SMA20
BONUS_STRONG_SECTOR    = 3    # sector > SMA20 and > SMA50


class SectorStrength:
    """Fetches and caches NSE sector index data to assess sector trend.

    For each unique sector index, fetches 3 months of daily closes once per hour.
    Determines trend as: strong (above SMA20 & SMA50), neutral (above SMA20 only),
    or weak (below SMA20).
    """

    def __init__(self):
        # cache: {ticker: (datetime, trend_str)}
        self._cache: dict[str, tuple[datetime, str]] = {}

    def get_adjustment(self, sector: Optional[str]) -> tuple[int, Optional[str]]:
        """Return (confidence_adjustment, reasoning) for a given yfinance sector string.

        Positive value = bonus, negative = penalty.
        Returns (0, None) if sector unknown or data unavailable.
        """
        if not sector:
            return 0, None

        ticker = SECTOR_INDEX_MAP.get(sector)
        if not ticker:
            return 0, None

        trend = self._get_trend(ticker)
        if trend is None:
            return 0, None

        sector_short = ticker.replace("^", "").replace("CNX", "Nifty ").replace("NSE", "Nifty ")

        if trend == "weak":
            return -PENALTY_WEAK_SECTOR, f"Weak sector ({sector_short} below SMA20)"
        elif trend == "strong":
            return BONUS_STRONG_SECTOR, f"Strong sector ({sector_short} above SMA20 & SMA50)"
        return 0, None

    def _get_trend(self, ticker: str) -> Optional[str]:
        """Return 'strong', 'neutral', or 'weak'. None if data unavailable."""
        if ticker in self._cache:
            cached_at, trend = self._cache[ticker]
            if datetime.now() - cached_at < timedelta(minutes=CACHE_MINUTES):
                return trend

        trend = self._calculate_trend(ticker)
        if trend is not None:
            self._cache[ticker] = (datetime.now(), trend)
        return trend

    def _calculate_trend(self, ticker: str) -> Optional[str]:
        try:
            df = yf.Ticker(ticker).history(period="3mo", interval="1d", auto_adjust=True, actions=False)
            if df is None or len(df) < 21:
                return None

            close = df["Close"].dropna()
            if len(close) < 21:
                return None

            current = float(close.iloc[-1])
            sma20   = float(close.rolling(20).mean().iloc[-1])

            if pd.isna(sma20):
                return None

            if current < sma20:
                return "weak"

            # Check SMA50 for strong confirmation
            if len(close) >= 51:
                sma50 = float(close.rolling(50).mean().iloc[-1])
                if not pd.isna(sma50) and current > sma50:
                    return "strong"

            return "neutral"

        except Exception as e:
            logger.debug(f"Sector trend fetch failed for {ticker}: {e}")
            return None
