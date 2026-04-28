"""Nifty Put-Call Ratio fetcher — cached daily.

PCR (OI-based) interpretation for Indian markets:
  PCR > 1.2  → heavy put buying = hedging demand = market expecting support → favorable for longs (-5 threshold)
  PCR < 0.8  → heavy call buying = market overbought, less downside protection → cautious (+5 threshold)
  0.8–1.2    → neutral, no adjustment

Fetches from NSE option chain (nse library). Daily cache in btst.db.
"""

import logging
from datetime import date
from typing import Optional

logger = logging.getLogger(__name__)

_CACHE_KEY = "pcr"
_CACHE_TTL = 86400  # 1 day


def fetch_pcr() -> Optional[float]:
    """Return Nifty OI-based PCR. Uses daily cache — fetches from NSE only once per day.

    Returns:
        PCR float (e.g. 1.07) or None if unavailable.
    """
    # Check cache
    cached = _load_cache()
    if cached is not None:
        return cached

    # Fetch live
    pcr = _fetch_live()
    if pcr is not None:
        _save_cache(pcr)
    return pcr


def pcr_threshold_adjustment(pcr: Optional[float]) -> int:
    """Return confidence threshold adjustment based on PCR.

    Args:
        pcr: OI-based PCR value, or None if unavailable.

    Returns:
        int: +5 (cautious), -5 (favorable), or 0 (neutral/unavailable).
    """
    if pcr is None:
        return 0
    if pcr > 1.2:
        return -5   # heavy hedging = market support for longs
    if pcr < 0.8:
        return +5   # low hedging = overbought, be cautious
    return 0


def pcr_label(pcr: Optional[float]) -> str:
    """Human-readable PCR interpretation."""
    if pcr is None:
        return "unavailable"
    if pcr > 1.2:
        return f"{pcr:.2f} (favorable — heavy hedging)"
    if pcr < 0.8:
        return f"{pcr:.2f} (cautious — market overbought)"
    return f"{pcr:.2f} (neutral)"


# ── cache helpers ─────────────────────────────────────────────────────────────

def _load_cache() -> Optional[float]:
    from src.storage.cache_store import cache_store
    data = cache_store.get(_CACHE_KEY, _CACHE_TTL)
    if data is None or data.get("date") != date.today().isoformat():
        return None
    return float(data["pcr"])


def _save_cache(pcr: float) -> None:
    from src.storage.cache_store import cache_store
    cache_store.set(_CACHE_KEY, {"date": date.today().isoformat(), "pcr": pcr})


def _fetch_live() -> Optional[float]:
    try:
        from nse import NSE
        import tempfile
        n = NSE(tempfile.gettempdir())
        data = n.optionChain("nifty")
        ce_oi = data["filtered"]["CE"]["totOI"]
        pe_oi = data["filtered"]["PE"]["totOI"]
        if ce_oi and ce_oi > 0:
            return round(pe_oi / ce_oi, 2)
    except Exception as e:
        logger.debug("NSE PCR fetch failed: %s", e)
    return None
