"""Unit tests for src/core/scoring.py"""

import pytest
import pandas as pd
import numpy as np
from unittest.mock import MagicMock
from datetime import datetime, date

from src.core.scoring import (
    holding_tier,
    calculate_period_rsi,
    calculate_volume_spike_score,
    calculate_volume_accumulation_score,
    calculate_delivery_score,
    calculate_momentum_score,
    calculate_technical_score,
    detect_candlestick_pattern,
    calculate_pattern_score,
)
import config


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def make_df(closes, opens=None, highs=None, lows=None, volumes=None):
    """Build a minimal OHLCV DataFrame for testing."""
    n = len(closes)
    opens   = opens   or [c * 0.99 for c in closes]
    highs   = highs   or [c * 1.01 for c in closes]
    lows    = lows    or [c * 0.99 for c in closes]
    volumes = volumes or [1_000_000] * n
    idx = pd.date_range("2024-01-01", periods=n, freq="D")
    return pd.DataFrame({"Open": opens, "High": highs, "Low": lows,
                         "Close": closes, "Volume": volumes}, index=idx)


def make_stock(change_pct=1.5, price=100.0, day_high=102.0, day_low=98.0,
               volume_spike=1.5, market_cap=3_000_000_000_000):
    s = MagicMock()
    s.change_percent = change_pct
    s.current_price  = price
    s.day_high       = day_high
    s.day_low        = day_low
    s.volume_spike   = volume_spike
    s.market_cap     = market_cap
    s.symbol         = "TEST.NS"
    return s


def make_indicators(overrides=None):
    """Return a minimal indicators Series."""
    base = {
        "Close": 100.0, "RSI": 50.0,
        "MACD": 1.0, "MACD_Signal": 0.5,
        "BB_Upper": 110.0, "BB_Middle": 100.0, "BB_Lower": 90.0,
        "SMA_20": 98.0, "SMA_50": 95.0, "EMA_20": 99.0,
        "ADX": 30.0, "Volume_Spike": 1.5, "Momentum": 3.0,
    }
    if overrides:
        base.update(overrides)
    return pd.Series(base)


# ---------------------------------------------------------------------------
# holding_tier
# ---------------------------------------------------------------------------

class TestHoldingTier:
    def test_btst(self):       assert holding_tier(1)  == "short"
    def test_short_upper(self): assert holding_tier(5)  == "short"
    def test_medium_lower(self): assert holding_tier(6)  == "medium"
    def test_medium_upper(self): assert holding_tier(15) == "medium"
    def test_long(self):        assert holding_tier(16) == "long"
    def test_long_max(self):    assert holding_tier(30) == "long"


# ---------------------------------------------------------------------------
# calculate_period_rsi
# ---------------------------------------------------------------------------

class TestCalculatePeriodRSI:
    def test_range(self):
        closes = pd.Series([100 + i for i in range(30)])
        rsi = calculate_period_rsi(closes, 14)
        assert 0 <= rsi <= 100

    def test_pure_uptrend_near_100(self):
        closes = pd.Series([float(i) for i in range(1, 31)])
        rsi = calculate_period_rsi(closes, 14)
        assert rsi > 90

    def test_pure_downtrend_near_0(self):
        closes = pd.Series([float(100 - i) for i in range(30)])
        rsi = calculate_period_rsi(closes, 14)
        assert rsi < 10

    def test_flat_series_is_nan_safe(self):
        closes = pd.Series([100.0] * 30)
        # flat = avg_loss = 0, RSI should be 100 or NaN-handled
        rsi = calculate_period_rsi(closes, 14)
        assert rsi >= 0


# ---------------------------------------------------------------------------
# calculate_volume_spike_score
# ---------------------------------------------------------------------------

class TestVolumeSpikScore:
    def test_no_spike(self):
        stock = make_stock(volume_spike=0.8)
        ind   = make_indicators({"Volume_Spike": 0.8})
        assert calculate_volume_spike_score(stock, ind) == 0

    def test_mild_spike(self):
        ind = make_indicators({"Volume_Spike": 1.2})
        assert calculate_volume_spike_score(make_stock(), ind) > 0

    def test_strong_spike_max_pts(self):
        ind = make_indicators({"Volume_Spike": 3.5})
        assert calculate_volume_spike_score(make_stock(), ind) == config.VOLUME_WEIGHT // 2

    def test_nan_falls_back_to_stock(self):
        stock = make_stock(volume_spike=3.5)
        ind   = make_indicators({"Volume_Spike": float("nan")})
        assert calculate_volume_spike_score(stock, ind) == config.VOLUME_WEIGHT // 2

    def test_none_falls_back_to_stock(self):
        stock = make_stock(volume_spike=3.5)
        ind   = pd.Series({"Close": 100.0, "Volume_Spike": None})
        assert calculate_volume_spike_score(stock, ind) == config.VOLUME_WEIGHT // 2


# ---------------------------------------------------------------------------
# calculate_volume_accumulation_score
# ---------------------------------------------------------------------------

class TestVolumeAccumulationScore:
    def _df_with_pattern(self, up_vol, down_vol, n=6):
        closes = [101, 99, 101, 99, 101, 99][:n]
        opens  = [100] * n
        vols   = [up_vol if closes[i] >= opens[i] else down_vol for i in range(n)]
        return make_df(closes, opens=opens, volumes=vols)

    def test_heavy_accumulation(self):
        df = self._df_with_pattern(up_vol=2_000_000, down_vol=500_000)
        assert calculate_volume_accumulation_score(df, "short") == 10

    def test_moderate_accumulation(self):
        df = self._df_with_pattern(up_vol=1_300_000, down_vol=1_000_000)
        assert calculate_volume_accumulation_score(df, "short") == 6

    def test_distribution(self):
        df = self._df_with_pattern(up_vol=500_000, down_vol=2_000_000)
        assert calculate_volume_accumulation_score(df, "short") == 0

    def test_no_down_days(self):
        df = make_df([101, 102, 103, 104, 105, 106],
                     opens=[100, 101, 102, 103, 104, 105])
        score = calculate_volume_accumulation_score(df, "short")
        assert score >= 0

    def test_too_short_returns_zero(self):
        df = make_df([100, 101, 102])
        assert calculate_volume_accumulation_score(df, "short") == 0


# ---------------------------------------------------------------------------
# calculate_delivery_score
# ---------------------------------------------------------------------------

class TestDeliveryScore:
    def test_none_returns_zero_unavailable(self):
        score, available = calculate_delivery_score(None, "TEST.NS")
        assert score == 0
        assert available is False

    def test_high_delivery(self):
        score, available = calculate_delivery_score(config.DELIVERY_HIGH_THRESHOLD, "TEST.NS")
        assert score == config.VOLUME_WEIGHT // 2
        assert available is True

    def test_mid_delivery(self):
        score, available = calculate_delivery_score(config.DELIVERY_MID_THRESHOLD, "TEST.NS")
        assert score == 10
        assert available is True

    def test_low_delivery(self):
        score, available = calculate_delivery_score(config.DELIVERY_LOW_THRESHOLD, "TEST.NS")
        assert score == 5
        assert available is True

    def test_below_low_threshold(self):
        score, available = calculate_delivery_score(5.0, "TEST.NS")
        assert score == 0
        assert available is True


# ---------------------------------------------------------------------------
# calculate_technical_score — ADX branches
# ---------------------------------------------------------------------------

class TestTechnicalScoreADX:
    def test_choppy_halves_score(self):
        ind_strong = make_indicators({"ADX": 30.0})
        ind_choppy = make_indicators({"ADX": 15.0})
        s_strong = calculate_technical_score(ind_strong, 95.0, 110.0, "short")
        s_choppy = calculate_technical_score(ind_choppy, 95.0, 110.0, "short")
        assert s_choppy < s_strong

    def test_very_strong_trend_bonus(self):
        ind_strong = make_indicators({"ADX": 50.0})
        ind_normal = make_indicators({"ADX": 30.0})
        s_strong = calculate_technical_score(ind_strong, 95.0, 110.0, "short")
        s_normal = calculate_technical_score(ind_normal, 95.0, 110.0, "short")
        assert s_strong >= s_normal

    def test_score_capped_at_technical_weight(self):
        ind = make_indicators({"ADX": 50.0, "RSI": 50.0})
        score = calculate_technical_score(ind, 99.0, 110.0, "short")
        assert score <= config.TECHNICAL_WEIGHT

    def test_score_non_negative(self):
        ind = make_indicators({"ADX": 5.0, "RSI": 80.0, "MACD": -5.0, "MACD_Signal": 0.0})
        score = calculate_technical_score(ind, 50.0, 101.0, "short")
        assert score >= 0

    def test_nan_adx_no_crash(self):
        ind = make_indicators({"ADX": float("nan")})
        score = calculate_technical_score(ind, 95.0, 110.0, "short")
        assert 0 <= score <= config.TECHNICAL_WEIGHT


# ---------------------------------------------------------------------------
# detect_candlestick_pattern
# ---------------------------------------------------------------------------

class TestDetectCandlestickPattern:
    def _candle(self, open_, high, low, close):
        return {"Open": open_, "High": high, "Low": low, "Close": close}

    def _df_from_candles(self, candles):
        idx = pd.date_range("2024-01-01", periods=len(candles), freq="D")
        return pd.DataFrame(candles, index=idx)

    def test_bullish_engulfing(self):
        candles = [
            self._candle(102, 103, 99, 100),   # c2 — bearish prev prev
            self._candle(101, 102, 98,  99),   # c1 — bearish
            self._candle( 98, 104, 97, 103),   # c0 — bullish, engulfs c1
        ]
        pts, name = detect_candlestick_pattern(self._df_from_candles(candles), "short")
        assert name == "Bullish engulfing"
        assert pts == 4

    def test_hammer(self):
        # Long lower wick, small body, bullish close
        candles = [
            self._candle(100, 101, 99, 100),
            self._candle(100, 101, 99, 100),
            self._candle(100, 101, 90, 100),  # long lower wick (10pt range, 1pt body)
        ]
        pts, name = detect_candlestick_pattern(self._df_from_candles(candles), "short")
        assert name == "Hammer"
        assert pts == 3

    def test_morning_star_medium_tier(self):
        candles = [
            self._candle(105, 106, 104, 100),  # c2 bearish
            self._candle(100, 101,  99, 100),  # c1 small body (doji-like)
            self._candle(100, 106, 100, 105),  # c0 bullish, closes above midpoint of c2
        ]
        pts, name = detect_candlestick_pattern(self._df_from_candles(candles), "medium")
        assert name == "Morning star"
        assert pts == 3

    def test_morning_star_not_for_short_tier(self):
        candles = [
            self._candle(105, 106, 104, 100),
            self._candle(100, 101,  99, 100),
            self._candle(100, 106, 100, 105),
        ]
        pts, name = detect_candlestick_pattern(self._df_from_candles(candles), "short")
        # Morning star shouldn't fire for short tier
        assert name != "Morning star"

    def test_doji_at_support(self):
        candles = [
            self._candle(100, 101, 99, 100),
            self._candle(100, 101, 99, 100),
            # body=0, range=11, lower_wick=5 → lower_wick/range=0.45 (>0.4 doji, <0.6 not hammer)
            self._candle(100, 106, 95, 100),
        ]
        pts, name = detect_candlestick_pattern(self._df_from_candles(candles), "short")
        assert name == "Doji at support"

    def test_no_pattern(self):
        candles = [
            self._candle(100, 102, 98, 101),
            self._candle(100, 102, 98, 101),
            self._candle(100, 102, 98, 101),
        ]
        pts, name = detect_candlestick_pattern(self._df_from_candles(candles), "short")
        assert pts == 0
        assert name is None

    def test_too_short_df(self):
        df = make_df([100, 101])
        pts, name = detect_candlestick_pattern(df, "short")
        assert pts == 0
        assert name is None

    def test_highest_pattern_wins(self):
        # Engulfing (4pts) should beat doji (2pts) if both fire
        candles = [
            self._candle(100, 101, 99, 100),
            self._candle(101, 102, 98,  99),  # bearish
            self._candle( 98, 104, 97, 103),  # engulfs + could be doji-like
        ]
        pts, name = detect_candlestick_pattern(self._df_from_candles(candles), "short")
        assert pts == 4
        assert name == "Bullish engulfing"


# ---------------------------------------------------------------------------
# R:R regression — BTST SL should vary by stock, not be uniform
# ---------------------------------------------------------------------------

class TestRRVariance:
    """Ensure the day's-low SL anchor produces different R:R values per stock."""

    def test_btst_rr_not_uniform(self):
        from src.core.indicators.signals import get_dynamic_target

        # Stock A: closes near high of day (small gap from low)
        df_a = make_df(
            closes=[100.0] * 19 + [102.0],
            lows=  [98.0]  * 19 + [100.5],  # day low close to current → narrow SL
        )
        # Stock B: closes after a big intraday drop (large gap from low)
        df_b = make_df(
            closes=[100.0] * 19 + [102.0],
            lows=  [98.0]  * 19 + [96.0],   # day low far from current → wide SL
        )

        result_a = get_dynamic_target(df_a, holding_days=1)
        result_b = get_dynamic_target(df_b, holding_days=1)

        rr_a = result_a["risk_reward"]
        rr_b = result_b["risk_reward"]

        # They must differ — no uniform 1:1.6 collapse
        assert abs(rr_a - rr_b) > 0.1, f"R:R too similar: {rr_a:.2f} vs {rr_b:.2f}"
