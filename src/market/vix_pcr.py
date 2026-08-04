"""Market context: India VIX + PCR — daily cached signals for BTST/Swing risk assessment.

VIX regimes:
  < 15   → low      — calm, full position size
  15–22  → moderate — normal, proceed with caution
  22–25  → elevated — reduce size 50%
  > 25   → high     — skip overnight (warning only, no hard block)

PCR sentiment:
  > 1.2  → favorable  — heavy hedging = market supported
  0.7–1.2 → neutral
  < 0.7  → cautious   — market overbought, less downside protection
"""

import logging
from dataclasses import dataclass
from datetime import date
from typing import Optional

import yfinance as yf

logger = logging.getLogger(__name__)

_CACHE_KEY = "market_context"
_CACHE_TTL = 86400  # 1 day


@dataclass
class MarketContext:
    vix: Optional[float]
    pcr: Optional[float]
    as_of: str  # ISO date string

    @property
    def vix_regime(self) -> str:
        if self.vix is None:
            return "unknown"
        if self.vix < 15:
            return "low"
        if self.vix < 22:
            return "moderate"
        if self.vix < 25:
            return "elevated"
        return "high"

    @property
    def vix_size_multiplier(self) -> float:
        """1.0 = normal sizing, 0.5 = half size when VIX elevated/high."""
        if self.vix is None:
            return 1.0
        return 0.5 if self.vix >= 22 else 1.0

    @property
    def pcr_sentiment(self) -> str:
        if self.pcr is None:
            return "unknown"
        if self.pcr > 1.2:
            return "favorable"
        if self.pcr < 0.7:
            return "cautious"
        return "neutral"

    @property
    def overnight_risk(self) -> str:
        if self.vix is None:
            return "UNKNOWN"
        if self.vix >= 25:
            return "HIGH"
        if self.vix >= 22:
            return "MODERATE"
        return "LOW"


def fetch_market_context() -> MarketContext:
    """Return today's MarketContext. Reads from daily disk cache; fetches once if stale."""
    cached = _load_cache()
    if cached is not None:
        return cached

    vix = _fetch_vix()
    pcr = _fetch_pcr()

    ctx = MarketContext(vix=vix, pcr=pcr, as_of=date.today().isoformat())
    # Only cache a full success — a partial/total fetch failure (network blip,
    # rate limit) would otherwise lock the failed field at None for the rest of
    # the day. Mirrors delivery_fetcher's short-TTL-on-failure pattern.
    if vix is not None and pcr is not None:
        _save_cache(ctx)
    return ctx


# ── fetch helpers ─────────────────────────────────────────────────────────────

def _fetch_vix() -> Optional[float]:
    try:
        ticker = yf.Ticker("^INDIAVIX")
        hist = ticker.history(period="2d")
        closes = hist["Close"].dropna()
        if not closes.empty:
            return round(float(closes.iloc[-1]), 2)
    except Exception as e:
        logger.debug("VIX fetch failed: %s", e)
    return None


def _fetch_pcr() -> Optional[float]:
    try:
        from src.market.pcr import fetch_pcr
        return fetch_pcr()
    except Exception as e:
        logger.debug("PCR fetch failed: %s", e)
    return None


# ── cache helpers ─────────────────────────────────────────────────────────────

def _load_cache() -> Optional[MarketContext]:
    from src.storage.cache_store import cache_store
    data = cache_store.get(_CACHE_KEY, _CACHE_TTL)
    if data is None or data.get("date") != date.today().isoformat():
        return None
    return MarketContext(vix=data.get("vix"), pcr=data.get("pcr"), as_of=data["date"])


def _save_cache(ctx: MarketContext) -> None:
    from src.storage.cache_store import cache_store
    cache_store.set(_CACHE_KEY, {"date": ctx.as_of, "vix": ctx.vix, "pcr": ctx.pcr})
