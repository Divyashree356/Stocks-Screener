"""Sector strength filter — checks if a stock's NSE sector index is trending up."""

import json
import logging
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

import pandas as pd
import yfinance as yf

logger = logging.getLogger(__name__)

CACHE_MINUTES = 30
_DISK_CACHE_DIR = Path("data/cache")
_DISK_CACHE_TTL = 30 * 60  # 30 minutes in seconds

# Maps yfinance `sector` field → NSE sector index ticker
# Used as fallback when industry-level mapping is not found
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

# Maps yfinance `industry` field → NSE sector index ticker
# None = no matching NSE index, fall back to Nifty 50
# Takes priority over SECTOR_INDEX_MAP when present
INDUSTRY_INDEX_MAP = {
    # Financials
    "Banks - Regional":                     "^NSEBANK",
    "Banks - Diversified":                  "^NSEBANK",
    "Insurance - Life":                     "^NSEBANK",
    "Insurance - Diversified":              "^NSEBANK",
    # IT
    "Information Technology Services":      "^CNXIT",
    "Software - Application":               "^CNXIT",
    "Software - Infrastructure":            "^CNXIT",
    # Pharma
    "Drug Manufacturers - General":         "^CNXPHARMA",
    "Pharmaceutical Retailers":             "^CNXPHARMA",
    "Biotechnology":                        "^CNXPHARMA",
    # Auto
    "Auto Manufacturers":                   "^CNXAUTO",
    "Auto Parts":                           "^CNXAUTO",
    "Recreational Vehicles":                "^CNXAUTO",
    # FMCG / Consumer
    "Household & Personal Products":        "^CNXFMCG",
    "Packaged Foods":                       "^CNXFMCG",
    "Beverages - Non-Alcoholic":            "^CNXFMCG",
    "Tobacco":                              "^CNXFMCG",
    "Discount Stores":                      "^CNXFMCG",
    # Metals
    "Steel":                                "^CNXMETAL",
    "Aluminum":                             "^CNXMETAL",
    "Copper":                               "^CNXMETAL",
    "Other Industrial Metals & Mining":     "^CNXMETAL",
    # Energy
    "Oil & Gas Refining & Marketing":       "^CNXENERGY",
    "Oil & Gas Integrated":                 "^CNXENERGY",
    "Oil & Gas E&P":                        "^CNXENERGY",
    # Realty
    "Real Estate - Diversified":            "^CNXREALTY",
    "Real Estate - Development":            "^CNXREALTY",
    # Media
    "Entertainment":                        "^CNXMEDIA",
    "Broadcasting":                         "^CNXMEDIA",
    # Infra
    "Engineering & Construction":           "^CNXINFRA",
    "Infrastructure Operations":            "^CNXINFRA",
    # No matching NSE index — fall back to Nifty 50
    "Specialty Chemicals":                  None,
    "Internet Retail":                      None,
    "Airlines":                             None,
    "Telecom Services":                     None,
    "Conglomerates":                        None,
    "Rental & Leasing Services":            None,
    "Staffing & Employment Services":       None,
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

    def get_adjustment(self, sector: Optional[str], industry: Optional[str] = None) -> tuple[int, Optional[str]]:
        """Return (confidence_adjustment, reasoning) for a given yfinance sector/industry string.

        Positive value = bonus, negative = penalty.
        Returns (0, None) if sector unknown or data unavailable.
        Industry takes priority over sector when present.
        """
        # Industry-level lookup first (more specific); None = no NSE index → no adjustment
        if industry and industry in INDUSTRY_INDEX_MAP:
            ticker = INDUSTRY_INDEX_MAP[industry]
        elif sector:
            ticker = SECTOR_INDEX_MAP.get(sector)
        else:
            return 0, None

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

    def _disk_cache_path(self, ticker: str) -> Path:
        safe = ticker.replace("^", "").replace("/", "_")
        return _DISK_CACHE_DIR / f"sector_{safe}.json"

    def _load_disk_cache(self, ticker: str) -> Optional[str]:
        try:
            path = self._disk_cache_path(ticker)
            if not path.exists():
                return None
            data = json.loads(path.read_text())
            if time.time() - data.get("_ts", 0) > _DISK_CACHE_TTL:
                return None
            return data.get("trend")
        except Exception:
            return None

    def _save_disk_cache(self, ticker: str, trend: str) -> None:
        try:
            _DISK_CACHE_DIR.mkdir(parents=True, exist_ok=True)
            self._disk_cache_path(ticker).write_text(
                json.dumps({"_ts": time.time(), "trend": trend})
            )
        except Exception:
            pass

    def _get_trend(self, ticker: str) -> Optional[str]:
        """Return 'strong', 'neutral', or 'weak'. None if data unavailable."""
        # In-memory cache (same process)
        if ticker in self._cache:
            cached_at, trend = self._cache[ticker]
            if datetime.now() - cached_at < timedelta(minutes=CACHE_MINUTES):
                return trend

        # Disk cache (survives across processes)
        trend = self._load_disk_cache(ticker)
        if trend is not None:
            self._cache[ticker] = (datetime.now(), trend)
            return trend

        trend = self._calculate_trend(ticker)
        if trend is not None:
            self._cache[ticker] = (datetime.now(), trend)
            self._save_disk_cache(ticker, trend)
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
