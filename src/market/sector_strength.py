
"""Sector strength filter — checks if a stock's NSE sector index is trending up."""

import logging
import time
from datetime import date, datetime, timedelta
from typing import Optional

import pandas as pd
import yfinance as yf

logger = logging.getLogger(__name__)

CACHE_MINUTES = 30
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

    def _load_disk_cache(self, ticker: str) -> Optional[str]:
        from src.storage.cache_store import cache_store
        data = cache_store.get(f"sector:{ticker}", _DISK_CACHE_TTL)
        return data.get("trend") if data else None

    def _save_disk_cache(self, ticker: str, trend: str) -> None:
        from src.storage.cache_store import cache_store
        cache_store.set(f"sector:{ticker}", {"trend": trend})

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


# ── Sector Rotation ────────────────────────────────────────────────────────────

_SECTOR_LABELS: dict[str, str] = {
    "^NSEBANK":    "Financial Services",
    "^CNXIT":      "Technology",
    "^CNXPHARMA":  "Healthcare",
    "^CNXAUTO":    "Automobiles",
    "^CNXFMCG":    "Consumer Defensive",
    "^CNXMETAL":   "Metals & Mining",
    "^CNXENERGY":  "Energy",
    "^CNXREALTY":  "Real Estate",
    "^CNXMEDIA":   "Media",
    "^CNXINFRA":   "Industrials",
}

_ROTATION_CACHE_KEY = "sector_rotation"
_ROTATION_CACHE_TTL = 86400  # 1 day


def fetch_sector_rotation() -> list[dict]:
    """Return sector rotation data. Daily cache — fetches fresh once per day."""
    cached = _load_rotation_cache()
    if cached is not None:
        return cached
    data = _compute_sector_rotation()
    _save_rotation_cache(data)
    return data


def _compute_sector_rotation() -> list[dict]:
    nifty_week = _week_pct("^NSEI")
    ss = SectorStrength()
    results = []
    for ticker, label in _SECTOR_LABELS.items():
        try:
            w = _week_pct(ticker)
            m = _month_pct(ticker)
            trend = ss._get_trend(ticker) or "unknown"
            vs_nifty = round(w - nifty_week, 2) if w is not None and nifty_week is not None else None
            results.append({
                "label": label,
                "ticker": ticker,
                "week_pct": w,
                "month_pct": m,
                "vs_nifty_1w": vs_nifty,
                "trend": trend,
            })
        except Exception as e:
            logger.debug("Sector rotation fetch failed for %s: %s", ticker, e)

    _TREND_ORDER = {"strong": 0, "neutral": 1, "weak": 2, "unknown": 3}
    results.sort(key=lambda x: (_TREND_ORDER.get(x["trend"], 3), -(x["week_pct"] or 0)))
    return results


def _week_pct(ticker: str) -> Optional[float]:
    try:
        df = yf.Ticker(ticker).history(period="10d", interval="1d", auto_adjust=True, actions=False)
        close = df["Close"].dropna()
        if len(close) < 6:
            return None
        return round((float(close.iloc[-1]) - float(close.iloc[-6])) / float(close.iloc[-6]) * 100, 2)
    except Exception:
        return None


def _month_pct(ticker: str) -> Optional[float]:
    try:
        df = yf.Ticker(ticker).history(period="1mo", interval="1d", auto_adjust=True, actions=False)
        close = df["Close"].dropna()
        if len(close) < 2:
            return None
        return round((float(close.iloc[-1]) - float(close.iloc[0])) / float(close.iloc[0]) * 100, 2)
    except Exception:
        return None


def _load_rotation_cache() -> Optional[list[dict]]:
    from src.storage.cache_store import cache_store
    data = cache_store.get(_ROTATION_CACHE_KEY, _ROTATION_CACHE_TTL)
    if data is None or data.get("date") != date.today().isoformat():
        return None
    return data.get("sectors")


def _save_rotation_cache(sectors: list[dict]) -> None:
    from src.storage.cache_store import cache_store
    cache_store.set(_ROTATION_CACHE_KEY, {"date": date.today().isoformat(), "sectors": sectors})
