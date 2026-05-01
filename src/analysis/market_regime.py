"""Market regime detection using Nifty 50 index data."""

import time
from typing import Optional
import yfinance as yf
import pandas as pd

from src.core.indicators import calculate_ema, calculate_adx
import config


class RegimeDetector:
    """Detects current market regime (bull/sideways/bear) using Nifty 50."""
    
    # In-memory cache
    _cache: Optional[dict] = None
    _cache_time: float = 0
    
    def get_regime(self) -> dict:
        """Get current market regime with caching.
        
        Returns:
            dict with regime, nifty_price, ema_50, ema_200, adx,
            confidence_adjustment, and message.
        """
        # Check cache
        cache_seconds = config.REGIME_CACHE_MINUTES * 60
        if (RegimeDetector._cache is not None and 
                time.time() - RegimeDetector._cache_time < cache_seconds):
            return RegimeDetector._cache
        
        # Fetch and compute
        result = self._detect()
        
        # Cache the result
        RegimeDetector._cache = result
        RegimeDetector._cache_time = time.time()
        
        return result
    
    def _detect(self) -> dict:
        """Fetch Nifty 50 data and classify regime."""
        try:
            ticker = yf.Ticker("^NSEI")
            df = ticker.history(period="1y", interval="1d")

            if df.empty or len(df) < 200:
                return self._unknown_regime()

            # Calculate indicators
            ema_50 = calculate_ema(df['Close'], 50)
            ema_200 = calculate_ema(df['Close'], 200)
            adx_series = calculate_adx(df, period=14)

            current_price = float(df['Close'].dropna().iloc[-1])
            try:
                live = ticker.fast_info.last_price
                if live and live > 0:
                    current_price = float(live)
            except Exception:
                pass
            ema_50_val = float(ema_50.iloc[-1])
            ema_200_val = float(ema_200.iloc[-1])
            adx_val = float(adx_series.iloc[-1])

            # Classify regime
            if current_price > ema_50_val and current_price > ema_200_val and adx_val > 25:
                regime = "bull"
                adjustment = 0
                message = f"Strong uptrend — Nifty above EMA 50 & 200, ADX {adx_val:.1f} confirms trend strength"
            elif current_price < ema_50_val and current_price < ema_200_val and adx_val > 25:
                regime = "bear"
                adjustment = config.REGIME_BEAR_ADJUSTMENT
                message = f"Confirmed downtrend — Nifty below EMA 50 & 200, ADX {adx_val:.1f} confirms trend. Threshold raised by +{adjustment}"
            else:
                regime = "sideways"
                adjustment = config.REGIME_SIDEWAYS_ADJUSTMENT
                if adx_val > 25:
                    message = f"Transitional market — mixed EMA signals (price between EMA 50 & 200), ADX {adx_val:.1f}. Threshold raised by +{adjustment}"
                else:
                    message = f"Range-bound market — weak trend (ADX {adx_val:.1f}). Threshold raised by +{adjustment}"

            # PCR filter — daily cached, adjusts threshold ±5pts
            from src.market.pcr import fetch_pcr, pcr_threshold_adjustment, pcr_label
            pcr = fetch_pcr()
            pcr_adj = pcr_threshold_adjustment(pcr)
            adjustment += pcr_adj

            return {
                "regime": regime,
                "nifty_price": round(current_price, 2),
                "ema_50": round(ema_50_val, 2),
                "ema_200": round(ema_200_val, 2),
                "adx": round(adx_val, 1),
                "confidence_adjustment": adjustment,
                "pcr": pcr,
                "pcr_adjustment": pcr_adj,
                "pcr_label": pcr_label(pcr),
                "message": message,
                "nifty_history": df[["Close"]].tail(15).tz_localize(None) if df.index.tz is not None else df[["Close"]].tail(15),
            }

        except Exception:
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
        }