"""Market regime detection using Nifty 50 index data."""

import time
from typing import Optional
import yfinance as yf
import pandas as pd

from src.core.indicators import calculate_ema, calculate_adx
import config

_DISK_CACHE_TTL = 5 * 60  # 5 minutes — cross-process consistency
_DISK_STALE_TTL = 7 * 24 * 60 * 60  # 7 days — emergency fallback when ^NSEI fetch fails
_DISK_CACHE_KEY = "regime:nifty"


_DISK_STRIP_KEYS = {"is_stale", "stale_seconds", "_fetched_at"}


def _regime_to_disk(result: dict) -> dict:
    """Serialize regime result for JSON storage (converts DataFrame → lists)."""
    hist = result.get("nifty_history")
    if hist is not None and not hist.empty:
        nifty_hist_data = {
            "dates": [str(d.date()) for d in hist.index],
            "closes": [float(c) for c in hist["Close"]],
        }
    else:
        nifty_hist_data = None
    return {
        k: v for k, v in {**result, "nifty_history": nifty_hist_data}.items()
        if k not in _DISK_STRIP_KEYS
    }


def _regime_from_disk(data: dict) -> dict:
    """Deserialize regime result from JSON storage (converts lists → DataFrame)."""
    hist_data = data.get("nifty_history")
    if hist_data and hist_data.get("dates"):
        nifty_history = pd.DataFrame(
            {"Close": hist_data["closes"]},
            index=pd.to_datetime(hist_data["dates"]),
        )
    else:
        nifty_history = pd.DataFrame()
    return {**data, "nifty_history": nifty_history}


class RegimeDetector:
    """Detects current market regime (bull/sideways/bear) using Nifty 50."""

    # In-memory cache
    _cache: Optional[dict] = None
    _cache_time: float = 0
    # Last successful regime — returned as fallback when fresh fetch fails
    _last_known: Optional[dict] = None

    def get_regime(self, force_fresh: bool = False) -> dict:
        """Get current market regime with caching.

        Args:
            force_fresh: skip both in-memory and disk caches, force a live
                ^NSEI fetch. Used by `scan --fresh` so the Nifty header number
                is the latest available bar, not a ≤5min disk-cached value.

        Returns:
            dict with regime, nifty_price, ema_50, ema_200, adx,
            confidence_adjustment, and message.
        """
        # force_fresh bypasses both cache layers — go straight to _detect()
        if force_fresh:
            result = self._detect()
            RegimeDetector._cache = result
            RegimeDetector._cache_time = time.time()
            return result

        # 1. In-memory cache (same process, fast)
        cache_seconds = config.REGIME_CACHE_MINUTES * 60
        if (RegimeDetector._cache is not None and
                time.time() - RegimeDetector._cache_time < cache_seconds):
            return RegimeDetector._cache

        # 2. Disk cache (cross-process, 5-min TTL)
        try:
            from src.storage.cache_store import cache_store
            disk_data = cache_store.get(_DISK_CACHE_KEY, _DISK_CACHE_TTL)
            if (disk_data is not None
                    and disk_data.get("nifty_price", 0) > 1000
                    and disk_data.get("regime") in ("bull", "sideways", "bear")):
                result = {**_regime_from_disk(disk_data), "is_stale": False, "stale_seconds": 0}
                RegimeDetector._cache = result
                RegimeDetector._cache_time = time.time()
                RegimeDetector._last_known = {**result, "_fetched_at": time.time()}
                return result
        except Exception:
            pass

        # 3. Fresh fetch
        result = self._detect()

        RegimeDetector._cache = result
        RegimeDetector._cache_time = time.time()

        return result

    def _detect(self) -> dict:
        """Fetch Nifty 50 data and classify regime."""
        try:
            ticker = yf.Ticker("^NSEI")

            # ^NSEI intermittently returns an empty frame (transient yfinance/rate-limit
            # hiccup). Retry with backoff before giving up — one flaky call must not nuke
            # the whole scan to UNKNOWN (which forces RS=None → pullback guard rejects all
            # → every stock HOLD).
            df = None
            for _attempt in range(3):
                try:
                    df = ticker.history(period="1y", interval="1d")
                except Exception:
                    df = None
                if df is not None and not df.empty and len(df) >= 50:
                    break
                time.sleep(0.5 * (_attempt + 1))

            # Need at least EMA50 worth of candles; EMA200 is best-effort
            if df is None or df.empty or len(df) < 50:
                # Nifty unavailable after retries — reuse last good regime instead of
                # degrading to UNKNOWN. Regime moves slowly; day-old nifty_history is
                # fine for RS. Only UNKNOWN on true cold start (nothing cached anywhere).
                return self._fallback_regime()

            # Calculate indicators — EMA200 needs 200 candles; fall back to EMA50-only when short history
            ema_50 = calculate_ema(df['Close'], 50)
            ema_200 = calculate_ema(df['Close'], 200) if len(df) >= 200 else None
            adx_series = calculate_adx(df, period=14)

            current_price = float(df['Close'].dropna().iloc[-1])
            try:
                live = ticker.fast_info.last_price
                # Sanity check: reject live price if >50% off OHLCV close (yfinance returns garbage for ^NSEI)
                if live and live > 0 and abs(live - current_price) / current_price < 0.5:
                    current_price = float(live)
            except Exception:
                pass
            ema_50_val = float(ema_50.iloc[-1])
            ema_200_val = float(ema_200.iloc[-1]) if ema_200 is not None else None
            adx_val = float(adx_series.iloc[-1])

            # Classify regime
            if ema_200_val is not None:
                above_200 = current_price > ema_200_val
                below_200 = current_price < ema_200_val
            else:
                above_200 = below_200 = None  # unknown — use EMA50 only

            above_50 = current_price > ema_50_val

            if above_50 and (above_200 is None or above_200) and adx_val > 25:
                regime = "bull"
                adjustment = 0
                ema_note = "EMA 50 & 200" if ema_200_val else "EMA 50"
                message = f"Strong uptrend — Nifty above {ema_note}, ADX {adx_val:.1f} confirms trend strength"
            elif not above_50 and (below_200 is None or below_200) and adx_val > 25:
                regime = "bear"
                adjustment = config.REGIME_BEAR_ADJUSTMENT
                ema_note = "EMA 50 & 200" if ema_200_val else "EMA 50"
                message = f"Confirmed downtrend — Nifty below {ema_note}, ADX {adx_val:.1f}. Threshold raised by +{adjustment}"
            else:
                regime = "sideways"
                adjustment = config.REGIME_SIDEWAYS_ADJUSTMENT
                if adx_val > 25:
                    message = f"Transitional market — mixed EMA signals, ADX {adx_val:.1f}. Threshold raised by +{adjustment}"
                else:
                    message = f"Range-bound market — weak trend (ADX {adx_val:.1f}). Threshold raised by +{adjustment}"

            # PCR filter — daily cached, adjusts threshold ±5pts
            from src.market.pcr import fetch_pcr, pcr_threshold_adjustment, pcr_label
            pcr = fetch_pcr()
            pcr_adj = pcr_threshold_adjustment(pcr)
            adjustment += pcr_adj

            # 35 rows covers RS_LOOKBACK_LONG=25 (+1 for return calc + buffer)
            nifty_hist = df[["Close"]].tail(35)
            if nifty_hist.index.tz is not None:
                nifty_hist.index = nifty_hist.index.tz_convert("UTC").tz_localize(None)
            nifty_hist.index = nifty_hist.index.normalize()

            result = {
                "regime": regime,
                "nifty_price": round(current_price, 2),
                "ema_50": round(ema_50_val, 2),
                "ema_200": round(ema_200_val, 2) if ema_200_val is not None else None,
                "adx": round(adx_val, 1),
                "confidence_adjustment": adjustment,
                "pcr": pcr,
                "pcr_adjustment": pcr_adj,
                "pcr_label": pcr_label(pcr),
                "message": message,
                "nifty_history": nifty_hist,
                "is_stale": False,
                "stale_seconds": 0,
            }
            RegimeDetector._last_known = {**result, "_fetched_at": time.time()}

            # Save to disk for cross-process consistency
            try:
                from src.storage.cache_store import cache_store
                cache_store.set(_DISK_CACHE_KEY, _regime_to_disk(result))
            except Exception:
                pass

            return result

        except Exception:
            # Fresh fetch/classify failed — reuse last good regime (preserves nifty_history for RS gate)
            return self._fallback_regime()

    def _fallback_regime(self) -> dict:
        """Reuse the last good regime when a fresh Nifty fetch fails.

        Without this, one flaky ^NSEI call returns UNKNOWN → rs_value=None for every
        stock → pullback guard rejects all → entire scan shows HOLD. Fallback chain:
        in-memory last_known → stale disk cache (ignores 5-min TTL) → UNKNOWN (true cold start).
        Day-old regime + nifty_history is acceptable: regime shifts slowly and RS only
        needs a recent benchmark return.
        """
        # 1. In-memory last known (same process)
        if RegimeDetector._last_known is not None:
            stale_seconds = int(time.time() - RegimeDetector._last_known.get("_fetched_at", time.time()))
            return {**RegimeDetector._last_known, "is_stale": True, "stale_seconds": stale_seconds}

        # 2. Stale disk cache (cross-process) — ignore the 5-min TTL on purpose
        try:
            from src.storage.cache_store import cache_store
            disk_data = cache_store.get(_DISK_CACHE_KEY, _DISK_STALE_TTL)
            if (disk_data is not None
                    and disk_data.get("nifty_price", 0) > 1000
                    and disk_data.get("regime") in ("bull", "sideways", "bear")):
                result = {**_regime_from_disk(disk_data), "is_stale": True, "stale_seconds": -1}
                RegimeDetector._last_known = {**result, "_fetched_at": time.time()}
                return result
        except Exception:
            pass

        # 3. True cold start — nothing cached anywhere
        return self._unknown_regime()

    @staticmethod
    def _unknown_regime() -> dict:
        """Return fallback when regime detection fails."""
        return {
            "regime": "unknown",
            "nifty_price": 0.0,
            "ema_50": 0.0,
            "ema_200": 0.0,
            "adx": 0.0,
            "confidence_adjustment": 0,
            "pcr": None,
            "pcr_adjustment": 0,
            "pcr_label": "unavailable",
            "message": "Market regime unavailable — using default thresholds",
            "nifty_history": pd.DataFrame(),
            "is_stale": False,
            "stale_seconds": 0,
        }
