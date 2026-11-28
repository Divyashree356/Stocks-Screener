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
    s.sector         = None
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
        # close at 101.5 with range 98-102 → close_pos=0.875 ≥ 0.75 → full score
        stock = make_stock(volume_spike=3.5, price=101.5, day_high=102.0, day_low=98.0)
        ind   = make_indicators({"Volume_Spike": 3.5})
        assert calculate_volume_spike_score(stock, ind) == config.VOLUME_WEIGHT // 2

    def test_nan_falls_back_to_stock(self):
        stock = make_stock(volume_spike=3.5, price=101.5, day_high=102.0, day_low=98.0)
        ind   = make_indicators({"Volume_Spike": float("nan")})
        assert calculate_volume_spike_score(stock, ind) == config.VOLUME_WEIGHT // 2

    def test_none_falls_back_to_stock(self):
        stock = make_stock(volume_spike=3.5, price=101.5, day_high=102.0, day_low=98.0)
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
        # ratio=1.3 → continuous formula gives 5 (was 6 with old buckets)
        df = self._df_with_pattern(up_vol=1_300_000, down_vol=1_000_000)
        assert calculate_volume_accumulation_score(df, "short") == 5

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
        assert score == int(config.VOLUME_WEIGHT // 2 * 0.67)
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
        score = calculate_technical_score(ind, 99.0, 110.0, "short").total
        assert score <= config.TECHNICAL_WEIGHT

    def test_score_non_negative(self):
        ind = make_indicators({"ADX": 5.0, "RSI": 80.0, "MACD": -5.0, "MACD_Signal": 0.0})
        score = calculate_technical_score(ind, 50.0, 101.0, "short").total
        assert score >= 0

    def test_nan_adx_no_crash(self):
        ind = make_indicators({"ADX": float("nan")})
        score = calculate_technical_score(ind, 95.0, 110.0, "short").total
        assert 0 <= score <= config.TECHNICAL_WEIGHT

    def _make_adx_df(self, peak_adx: float, current_adx: float, n: int = 20) -> pd.DataFrame:
        """Build df where ADX peaks at peak_adx then falls to current_adx."""
        adx_vals = [25.0] * (n - 2) + [peak_adx, current_adx]
        return pd.DataFrame({"ADX": adx_vals})

    def test_adx_exhaustion_swing_fires(self):
        # ADX peaked at 38, now 26 → drop=12 > 10, peak >= 35 → penalty
        df = self._make_adx_df(peak_adx=38.0, current_adx=26.0)
        ind = make_indicators({"ADX": 26.0})
        base = calculate_technical_score(ind, 95.0, 110.0, "medium").total
        # Without df: no penalty
        base_no_df = calculate_technical_score(ind, 95.0, 110.0, "medium", df=None).total
        assert base <= base_no_df  # penalty reduces score
        score_with_df = calculate_technical_score(ind, 95.0, 110.0, "medium", df=df).total
        assert score_with_df <= base_no_df - 3

    def test_adx_exhaustion_long_fires(self):
        # ADX peaked at 42, now 30 → drop=12 > 10, peak >= 40 → penalty
        df = self._make_adx_df(peak_adx=42.0, current_adx=30.0, n=20)
        ind = make_indicators({"ADX": 30.0})
        base_no_df = calculate_technical_score(ind, 95.0, 110.0, "long", df=None).total
        score_with_df = calculate_technical_score(ind, 95.0, 110.0, "long", df=df).total
        assert score_with_df <= base_no_df - 3

    def test_adx_exhaustion_swing_peak_too_low(self):
        # ADX peaked at 33 (below 35 threshold for swing) → no penalty
        df = self._make_adx_df(peak_adx=33.0, current_adx=21.0)
        ind = make_indicators({"ADX": 21.0})
        base_no_df = calculate_technical_score(ind, 95.0, 110.0, "medium", df=None).total
        score_with_df = calculate_technical_score(ind, 95.0, 110.0, "medium", df=df).total
        assert score_with_df == base_no_df

    def test_adx_exhaustion_long_peak_too_low(self):
        # ADX peaked at 37 (below 40 threshold for long) → no penalty
        df = self._make_adx_df(peak_adx=37.0, current_adx=25.0, n=20)
        ind = make_indicators({"ADX": 25.0})
        base_no_df = calculate_technical_score(ind, 95.0, 110.0, "long", df=None).total
        score_with_df = calculate_technical_score(ind, 95.0, 110.0, "long", df=df).total
        assert score_with_df == base_no_df

    def test_adx_exhaustion_drop_too_small(self):
        # ADX peaked at 38, now 30 → drop=8 < 10 → no penalty
        df = self._make_adx_df(peak_adx=38.0, current_adx=30.0)
        ind = make_indicators({"ADX": 30.0})
        base_no_df = calculate_technical_score(ind, 95.0, 110.0, "medium", df=None).total
        score_with_df = calculate_technical_score(ind, 95.0, 110.0, "medium", df=df).total
        assert score_with_df == base_no_df

    def test_adx_exhaustion_no_penalty_short_tier(self):
        # Short tier never gets exhaustion penalty
        df = self._make_adx_df(peak_adx=45.0, current_adx=28.0)
        ind = make_indicators({"ADX": 28.0})
        base_no_df = calculate_technical_score(ind, 95.0, 110.0, "short", df=None).total
        score_with_df = calculate_technical_score(ind, 95.0, 110.0, "short", df=df).total
        assert score_with_df == base_no_df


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
        assert pts == 8

    def test_hammer(self):
        # Long lower wick, small body, bullish close
        candles = [
            self._candle(100, 101, 99, 100),
            self._candle(100, 101, 99, 100),
            self._candle(100, 101, 90, 100),  # long lower wick (10pt range, 1pt body)
        ]
        pts, name = detect_candlestick_pattern(self._df_from_candles(candles), "short")
        assert name == "Hammer"
        assert pts == 6

    def test_morning_star_medium_tier(self):
        candles = [
            self._candle(105, 106, 104, 100),  # c2 bearish
            self._candle(100, 101,  99, 100),  # c1 small body (doji-like)
            self._candle(100, 106, 100, 105),  # c0 bullish, closes above midpoint of c2
        ]
        pts, name = detect_candlestick_pattern(self._df_from_candles(candles), "medium")
        assert name == "Morning star"
        assert pts == 6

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
        # Last candle breaks outside prev range (no inside bar) + no engulfing/hammer/doji
        candles = [
            self._candle(100, 103, 97, 101),
            self._candle(100, 103, 97, 101),
            self._candle(100, 105, 95, 101),  # wider range than prev — not inside bar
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
        # Engulfing (8pts) should beat doji (4pts) if both fire
        candles = [
            self._candle(100, 101, 99, 100),
            self._candle(101, 102, 98,  99),  # bearish
            self._candle( 98, 104, 97, 103),  # engulfs + could be doji-like
        ]
        pts, name = detect_candlestick_pattern(self._df_from_candles(candles), "short")
        assert pts == 8
        assert name == "Bullish engulfing"


# ---------------------------------------------------------------------------
# _detect_bearish_pattern
# ---------------------------------------------------------------------------

class TestDetectBearishPattern:
    from src.core.scoring import _detect_bearish_pattern

    def _make_df(self, candles):
        """candles: list of (open, high, low, close) tuples, oldest first."""
        idx = pd.date_range("2024-01-01", periods=len(candles), freq="D")
        return pd.DataFrame(
            [{"Open": o, "High": h, "Low": l, "Close": c} for o, h, l, c in candles],
            index=idx,
        )

    def _uptrend_prefix(self):
        """3 rising closes before the signal candle."""
        return [(98, 99, 97, 98.5), (98.5, 100, 98, 99.5), (99.5, 101, 99, 100.5)]

    def test_shooting_star_fires_near_resistance(self):
        from src.core.scoring import _detect_bearish_pattern
        # Small body near low, large upper wick, near resistance
        candles = self._uptrend_prefix() + [(100, 106, 100, 100.5)]
        df = self._make_df(candles)
        pts, name = _detect_bearish_pattern(df, current_price=100.5, resistance=103.0)
        assert pts == -3
        assert name == "Shooting star"

    def test_shooting_star_no_fire_away_from_resistance(self):
        from src.core.scoring import _detect_bearish_pattern
        candles = self._uptrend_prefix() + [(100, 106, 100, 100.5)]
        df = self._make_df(candles)
        # resistance far away (>3%)
        pts, name = _detect_bearish_pattern(df, current_price=100.5, resistance=120.0)
        assert pts == 0
        assert name is None

    def test_shooting_star_no_fire_without_uptrend(self):
        from src.core.scoring import _detect_bearish_pattern
        # Downtrend before signal
        candles = [(103, 104, 102, 102), (102, 103, 101, 101), (101, 102, 100, 100),
                   (100, 106, 100, 100.5)]
        df = self._make_df(candles)
        pts, _ = _detect_bearish_pattern(df, current_price=100.5, resistance=103.0)
        assert pts == 0

    def test_bearish_engulfing_fires(self):
        from src.core.scoring import _detect_bearish_pattern
        # prev bullish, curr bearish and engulfs prev body
        candles = self._uptrend_prefix() + [(100, 102, 97, 97.5)]
        # prev (c1) = (99.5, 101, 99, 100.5) — bullish; curr opens at 100 (>= cl1=100.5? no)
        # build explicit engulfing
        candles = [
            (96, 97, 95, 96.5),   # c3
            (96.5, 98, 96, 97.5), # c2
            (97.5, 99, 97, 98.5), # c1 — bullish: open=97.5, close=98.5
            (99, 101, 96, 96.5),  # c0 — bearish: open=99>=cl1=98.5, close=96.5<=o1=97.5
        ]
        df = self._make_df(candles)
        pts, name = _detect_bearish_pattern(df, current_price=96.5, resistance=105.0)
        assert pts == -4
        assert name == "Bearish engulfing"

    def test_bearish_engulfing_no_fire_without_uptrend(self):
        from src.core.scoring import _detect_bearish_pattern
        candles = [
            (100, 101, 98, 98.5), # c3 falling
            (99, 100, 97, 97.5),  # c2 falling
            (97.5, 99, 97, 98.5), # c1 bullish
            (99, 101, 96, 96.5),  # c0 bearish engulfing
        ]
        df = self._make_df(candles)
        pts, _ = _detect_bearish_pattern(df, current_price=96.5, resistance=105.0)
        assert pts == 0

    def test_returns_zero_on_short_df(self):
        from src.core.scoring import _detect_bearish_pattern
        df = self._make_df([(100, 106, 100, 100.5)])
        pts, name = _detect_bearish_pattern(df, current_price=100.5, resistance=103.0)
        assert pts == 0
        assert name is None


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


# ---------------------------------------------------------------------------
# ATR NaN guard — get_dynamic_target + calculate_trailing_stop
# ---------------------------------------------------------------------------

class TestATRNaNGuard:
    from src.core.indicators.signals import get_dynamic_target, calculate_trailing_stop

    def test_nan_close_row_dropped_uses_previous(self):
        from src.core.indicators.signals import get_dynamic_target
        import numpy as np
        # Last row NaN (weekend/holiday from yfinance) — should be dropped,
        # previous valid row should be used instead of returning entry=0
        df = make_df([100.0] * 20)
        df.loc[df.index[-1], "Close"] = np.nan
        df.loc[df.index[-1], "Low"] = np.nan
        df.loc[df.index[-1], "High"] = np.nan
        result = get_dynamic_target(df, holding_days=1)
        assert result["entry"] == pytest.approx(100.0)  # used row -2, not fallback 0
        assert result["risk_reward"] >= 1.5  # short-tier target = SL × 1.5

    def test_zero_close_returns_fallback(self):
        from src.core.indicators.signals import get_dynamic_target
        df = make_df([100.0] * 20)
        df.loc[df.index[-1], "Close"] = 0.0
        result = get_dynamic_target(df, holding_days=1)
        assert result["entry"] == 0

    def test_too_short_df_returns_fallback(self):
        from src.core.indicators.signals import get_dynamic_target
        df = make_df([100.0] * 5)
        result = get_dynamic_target(df, holding_days=1)
        assert result["entry"] == 0
        assert result["risk_reward"] == 1.33

    def test_normal_df_no_nan_in_output(self):
        from src.core.indicators.signals import get_dynamic_target
        import math
        df = make_df([100.0 + i * 0.5 for i in range(30)])
        result = get_dynamic_target(df, holding_days=1)
        for key in ("entry", "target_price", "stop_loss_price", "atr"):
            assert not math.isnan(result[key]), f"{key} is NaN"

    def test_trailing_stop_nan_atr_returns_zero_dict(self):
        from src.core.indicators.signals import calculate_trailing_stop
        df = make_df([100.0] * 5)  # too short for ATR
        result = calculate_trailing_stop(df)
        assert result["trailing_stop_price"] == 0
        assert result["atr"] == 0

    def test_trailing_stop_normal_df_no_nan(self):
        from src.core.indicators.signals import calculate_trailing_stop
        import math
        df = make_df([100.0 + i for i in range(30)])
        result = calculate_trailing_stop(df)
        for key in ("trailing_stop_price", "atr", "distance_pct"):
            assert not math.isnan(result[key]), f"{key} is NaN"


# ---------------------------------------------------------------------------
# Breakeven stop — no auto-close, action=EXIT on stop hit
# ---------------------------------------------------------------------------

class TestBreakevenStopNoAutoClose:
    def _make_position(self, entry=100.0, hard_stop=100.0, sl_at_breakeven=True):
        from src.core.models.positions import Position
        return Position(
            id="test-id",
            symbol="TEST.NS",
            entry_price=entry,
            entry_date=date.today(),
            shares=10,
            position_value=entry * 10,
            hard_stop_price=hard_stop,
            first_target_price=entry * 1.04,
            second_target_price=entry * 1.08,
            confidence_score=75,
            market_cap_category="large_cap",
            sl_at_breakeven=sl_at_breakeven,
        )

    def _make_ohlcv_df(self, price: float, n: int = 30):
        closes = [price] * n
        return make_df(closes)

    def test_stop_hit_sets_exit_action_not_closed(self):
        from src.trading.position_tracker import PositionTracker
        from unittest.mock import patch, MagicMock

        tracker = PositionTracker.__new__(PositionTracker)
        tracker.positions = []

        pos = self._make_position(entry=100.0, hard_stop=100.0, sl_at_breakeven=True)
        df = self._make_ohlcv_df(price=97.0, n=30)  # below hard stop

        mock_fetcher = MagicMock()
        mock_fetcher.fetch_ohlcv.return_value = df

        tracker._refresh_single(pos, mock_fetcher)

        assert pos.status == "open", "Position must not be auto-closed"
        assert pos.action == "EXIT"
        assert "breakeven" in pos.action_reason.lower()

    def test_hard_stop_hit_exits_beyond_grace_period(self):
        from src.trading.position_tracker import PositionTracker
        from unittest.mock import MagicMock
        from datetime import timedelta

        tracker = PositionTracker.__new__(PositionTracker)
        tracker.positions = []

        pos = self._make_position(entry=100.0, hard_stop=95.0, sl_at_breakeven=False)
        # _refresh_single recomputes days_held from entry_date — must set entry_date, not days_held
        pos.entry_date = date.today() - timedelta(days=config.SL_GRACE_DAYS)
        df = self._make_ohlcv_df(price=93.0, n=30)  # 2.1% breach

        mock_fetcher = MagicMock()
        mock_fetcher.fetch_ohlcv.return_value = df

        tracker._refresh_single(pos, mock_fetcher)

        assert pos.status == "open"
        assert pos.action == "EXIT"
        assert "hard sl" in pos.action_reason.lower() or "hard stop" in pos.action_reason.lower()

    def test_hard_stop_deep_breach_exits_within_grace(self):
        from src.trading.position_tracker import PositionTracker
        from unittest.mock import MagicMock

        tracker = PositionTracker.__new__(PositionTracker)
        tracker.positions = []

        pos = self._make_position(entry=100.0, hard_stop=95.0, sl_at_breakeven=False)
        # days_held=0 (default) — within grace, but breach > 8% → EXIT immediately
        df = self._make_ohlcv_df(price=85.0, n=30)  # (95-85)/95 = 10.5% breach

        mock_fetcher = MagicMock()
        mock_fetcher.fetch_ohlcv.return_value = df

        tracker._refresh_single(pos, mock_fetcher)

        assert pos.status == "open"
        assert pos.action == "EXIT"

    def test_price_above_stop_stays_hold(self):
        from src.trading.position_tracker import PositionTracker
        from unittest.mock import MagicMock

        tracker = PositionTracker.__new__(PositionTracker)
        tracker.positions = []

        pos = self._make_position(entry=100.0, hard_stop=95.0, sl_at_breakeven=False)
        df = self._make_ohlcv_df(price=102.0, n=30)

        mock_fetcher = MagicMock()
        mock_fetcher.fetch_ohlcv.return_value = df

        tracker._refresh_single(pos, mock_fetcher)

        assert pos.status == "open"
        assert pos.action != "EXIT"


# ---------------------------------------------------------------------------
# Regime ADX threshold — bull and bear both require ADX > 25
# ---------------------------------------------------------------------------

class TestRegimeADXThreshold:
    """Live RegimeDetector._detect goes through the shared classify_regime (P1-3)."""

    @staticmethod
    def _shape(kind):
        import numpy as np
        if kind == "above":   # steady uptrend → close above EMA50 & EMA200
            return np.linspace(100, 200, 260)
        if kind == "below":   # steady downtrend → close below both
            return np.linspace(200, 100, 260)
        # mixed: long decline then sharp rally → above EMA50, below EMA200
        return np.r_[np.linspace(200, 100, 230), np.linspace(100, 125, 20)]

    def _run_detect(self, kind, adx):
        from src.analysis.market_regime import RegimeDetector
        from unittest.mock import patch
        import pandas as pd

        closes = pd.Series(self._shape(kind), index=pd.bdate_range("2023-01-02", periods=len(self._shape(kind))))
        df = pd.DataFrame({"Close": closes, "High": closes * 1.01, "Low": closes * 0.99,
                           "Volume": [1_000_000] * len(closes)})
        with patch("src.analysis.market_regime.yf.Ticker") as mock_ticker, \
             patch("src.analysis.market_regime.calculate_adx",
                   return_value=pd.Series([adx] * len(df), index=df.index)), \
             patch("src.market.pcr.fetch_pcr", return_value=None), \
             patch("src.market.pcr.pcr_threshold_adjustment", return_value=0), \
             patch("src.market.pcr.pcr_label", return_value="neutral"):
            mock_ticker.return_value.history.return_value = df
            mock_ticker.return_value.fast_info.last_price = None
            RegimeDetector._cache = None
            return RegimeDetector()._detect()

    def test_bull_requires_adx_above_25(self):
        assert self._run_detect("above", adx=24)["regime"] == "sideways"

    def test_bull_confirmed_at_adx_26(self):
        assert self._run_detect("above", adx=26)["regime"] == "bull"

    def test_bear_requires_adx_above_bear_min(self):
        import config
        assert self._run_detect("below", adx=config.REGIME_BEAR_ADX_MIN - 1)["regime"] == "sideways"

    def test_bear_confirmed_above_bear_min(self):
        import config
        assert self._run_detect("below", adx=config.REGIME_BEAR_ADX_MIN + 1)["regime"] == "bear"

    def test_mixed_ema_always_sideways(self):
        r = self._run_detect("mixed", adx=30)
        assert r["ema_50"] < r["nifty_price"] < r["ema_200"]
        assert r["regime"] == "sideways"


# ---------------------------------------------------------------------------
# Phase 1a — Mode-specific smart tiers
# ---------------------------------------------------------------------------

class TestModeSmartTiers:
    def test_btst_tiers(self):
        from src.core.screener import BTSTScreener
        assert BTSTScreener(mode="btst")._smart_tiers == [1, 3, 5]

    def test_swing_tiers(self):
        """P3-2: swing pinned to the sim-validated hold (3y A/B: 15d HOLDOUT ₹−42 / 50.8% WR
        vs 10d ₹+2,538 / 60.7%). Live used to pick 15d on 37/40 stocks."""
        import config
        from src.core.screener import BTSTScreener
        assert config.SWING_HOLD_DAYS == 10
        assert BTSTScreener(mode="swing")._smart_tiers == [10]

    def test_swing_tier_follows_config(self, monkeypatch):
        import config
        from src.core.screener import BTSTScreener
        monkeypatch.setattr(config, "SWING_HOLD_DAYS", 7)
        assert BTSTScreener(mode="swing")._smart_tiers == [7]

    def test_long_tiers(self):
        from src.core.screener import BTSTScreener
        assert BTSTScreener(mode="long")._smart_tiers == [20, 25, 30]

    def test_default_mode_is_btst(self):
        from src.core.screener import BTSTScreener
        s = BTSTScreener()
        assert s.mode == "btst"
        assert s._smart_tiers == [1, 3, 5]

    def test_mode_stored_on_instance(self):
        from src.core.screener import BTSTScreener
        assert BTSTScreener(mode="swing").mode == "swing"


# ---------------------------------------------------------------------------
# Phase 1c — Bull threshold: _determine_signal_type uses MIN_CONFIDENCE_BULL
# ---------------------------------------------------------------------------

class TestBullThreshold:
    def _screener_with_regime(self, regime_name: str):
        from src.core.screener import BTSTScreener
        s = BTSTScreener.__new__(BTSTScreener)
        s.current_regime = {"regime": regime_name}
        s.delivery_unavailable_symbols = []
        s.mode = "btst"
        return s

    def test_bull_buys_at_65(self):
        s = self._screener_with_regime("bull")
        assert s._determine_signal_type(65, make_stock(), tier="short", delivery_available=True) == "BUY"

    def test_bull_holds_at_64(self):
        s = self._screener_with_regime("bull")
        assert s._determine_signal_type(64, make_stock(), tier="short", delivery_available=True) == "HOLD"

    def test_bull_buys_at_70(self):
        # 70 was HOLD before (< old threshold 75); must be BUY now
        s = self._screener_with_regime("bull")
        assert s._determine_signal_type(70, make_stock(), tier="short", delivery_available=True) == "BUY"

    def test_sideways_short_tier_threshold_is_87(self):
        # sideways short (no RS data): MIN_CONFIDENCE_THRESHOLD(75) + sideways_adj(12) = 87 → WATCH not BUY
        s = self._screener_with_regime("sideways")
        assert s._determine_signal_type(86, make_stock(), tier="short", delivery_available=True) == "HOLD"
        assert s._determine_signal_type(87, make_stock(), tier="short", delivery_available=True) == "WATCH"

    def test_bear_short_tier_threshold_is_85(self):
        # bear short (no RS data): MIN_CONFIDENCE_THRESHOLD(75) + bear_adj(10) = 85 → WATCH not BUY
        s = self._screener_with_regime("bear")
        assert s._determine_signal_type(84, make_stock(), tier="short", delivery_available=True) == "HOLD"
        assert s._determine_signal_type(85, make_stock(), tier="short", delivery_available=True) == "WATCH"

    def test_unknown_regime_treated_as_bear(self):
        s = self._screener_with_regime("unknown")
        assert s._determine_signal_type(74, make_stock(), tier="short", delivery_available=True) == "HOLD"


# ---------------------------------------------------------------------------
# Phase 1b — R:R fix: BTST tiers 1-5d produce R:R >= 1.8
# ---------------------------------------------------------------------------

class TestRRFix:
    def _df(self, price=1000.0, day_low_offset=10.0, n=30):
        closes = [price] * n
        lows = [price * 0.99] * n
        lows[-1] = price - day_low_offset
        highs = [price * 1.01] * n
        return make_df(closes, lows=lows, highs=highs)

    def test_rr_clears_min_rr_for_day1(self):
        from src.core.indicators.signals import get_dynamic_target
        r = get_dynamic_target(self._df(), holding_days=1)
        assert r["risk_reward"] >= 1.5  # short-tier: target = SL × 1.5

    def test_rr_clears_min_rr_for_day3(self):
        from src.core.indicators.signals import get_dynamic_target
        r = get_dynamic_target(self._df(), holding_days=3)
        assert r["risk_reward"] >= 1.5

    def test_rr_clears_min_rr_for_day5(self):
        from src.core.indicators.signals import get_dynamic_target
        r = get_dynamic_target(self._df(), holding_days=5)
        assert r["risk_reward"] >= 1.5

    def test_sl_floor_1pct_when_price_equals_low(self):
        from src.core.indicators.signals import get_dynamic_target
        # day_low_offset=0 → sl_from_low=0 → floor must kick in at 1.0%
        r = get_dynamic_target(self._df(day_low_offset=0.0), holding_days=1)
        assert r["stop_loss_pct"] >= 1.0

    def test_sl_capped_at_3_5pct(self):
        from src.core.indicators.signals import get_dynamic_target
        # 80pt drop on ₹1000 stock = 8% raw SL → must be capped at 3.5%
        r = get_dynamic_target(self._df(day_low_offset=80.0), holding_days=1)
        assert r["stop_loss_pct"] <= 3.5

    def test_target_is_1_5x_sl(self):
        from src.core.indicators.signals import get_dynamic_target
        r = get_dynamic_target(self._df(day_low_offset=10.0), holding_days=1)
        # target = min(sl * 1.5, max_target); if not capped, should be exactly 1.5×
        expected = r["stop_loss_pct"] * 1.5
        import config as _c
        try:
            max_t = _c.MAX_TARGET_LARGE_CAP_SHORT
        except AttributeError:
            max_t = _c.MAX_TARGET_LARGE_CAP
        if r["target_pct"] < max_t:
            assert abs(r["target_pct"] - expected) < 0.05

    def test_day10_uses_atr_branch_not_btst(self):
        from src.core.indicators.signals import get_dynamic_target
        # For days > 5: ATR branch. For low-vol stocks, ATR-based SL < 1.0%
        # (BTST branch enforces 1.0% floor, ATR branch does not).
        price = 1000.0
        small_range = price * 0.003  # ~0.3% daily → ATR-based SL ≈ 0.45%
        df = make_df(
            [price] * 30,
            highs=[price + small_range / 2] * 30,
            lows=[price - small_range / 2] * 30,
        )
        r1  = get_dynamic_target(df, holding_days=1)
        r10 = get_dynamic_target(df, holding_days=10)
        # BTST: floor 1.0% enforced on day 1
        assert r1["stop_loss_pct"] >= 1.0
        # ATR branch day 10: SL comes from ATR×1.5, not the 1% floor
        assert r10["stop_loss_pct"] != pytest.approx(r1["stop_loss_pct"], abs=0.01)

    def test_buffer_scales_with_holding_days(self):
        from src.core.indicators.signals import get_dynamic_target
        # day 1: buffer=0.3, day 3+: buffer=0.6 → day 3 SL >= day 1 SL (more gap risk)
        df = self._df(day_low_offset=5.0)
        r1 = get_dynamic_target(df, holding_days=1)
        r3 = get_dynamic_target(df, holding_days=3)
        assert r3["stop_loss_pct"] >= r1["stop_loss_pct"]


# ---------------------------------------------------------------------------
# Phase 3 — Long mode scoring (scoring_long.py)
# ---------------------------------------------------------------------------

class TestLongFundamentalsScore:
    def _fund(self, score):
        f = MagicMock()
        f.score = score
        return f

    def test_none_result_returns_zero(self):
        from src.core.scoring_long import calculate_long_fundamentals_score
        assert calculate_long_fundamentals_score(None) == 0

    def test_none_score_returns_zero(self):
        from src.core.scoring_long import calculate_long_fundamentals_score
        assert calculate_long_fundamentals_score(self._fund(None)) == 0

    def test_perfect_score_maps_to_weight(self):
        from src.core.scoring_long import calculate_long_fundamentals_score
        assert calculate_long_fundamentals_score(self._fund(5)) == config.LONG_FUNDAMENTALS_WEIGHT

    def test_zero_score_maps_to_zero(self):
        from src.core.scoring_long import calculate_long_fundamentals_score
        assert calculate_long_fundamentals_score(self._fund(0)) == 0

    def test_partial_score_linear(self):
        from src.core.scoring_long import calculate_long_fundamentals_score
        result = calculate_long_fundamentals_score(self._fund(3))
        assert result == int(3 / 5 * config.LONG_FUNDAMENTALS_WEIGHT)


class TestLongVolumeScore:
    def test_bounds_strong_accum_spike(self):
        from src.core.scoring_long import calculate_long_volume_score
        stock = make_stock(volume_spike=3.0)
        df = make_df(
            [101, 99, 101, 99, 101, 99, 101, 99, 101, 99],
            opens=[100] * 10,
            volumes=[2_000_000, 500_000] * 5,
        )
        ind = make_indicators({"Volume_Spike": 3.0})
        score = calculate_long_volume_score(stock, ind, df).total
        assert 0 <= score <= config.LONG_VOLUME_WEIGHT

    def test_max_score_strong_accum_and_spike(self):
        from src.core.scoring_long import calculate_long_volume_score
        stock = make_stock(volume_spike=3.0)
        closes = [101, 99] * 15
        opens  = [100] * 30
        vols   = [2_000_000 if c > o else 500_000 for c, o in zip(closes, opens)]
        df = make_df(closes, opens=opens, volumes=vols)
        ind = make_indicators({"Volume_Spike": 3.0})
        score = calculate_long_volume_score(stock, ind, df, delivery_trend_score=4).total
        assert score == config.LONG_VOLUME_WEIGHT

    def test_no_spike_no_accum_zero(self):
        from src.core.scoring_long import calculate_long_volume_score
        stock = make_stock(volume_spike=0.5)
        df = make_df(
            [99, 101] * 5,
            opens=[100] * 10,
            volumes=[2_000_000, 500_000] * 5,  # down days have higher vol → distribution
        )
        ind = make_indicators({"Volume_Spike": 0.5})
        score = calculate_long_volume_score(stock, ind, df).total
        assert score == 0

    def test_flat_candles_in_bounds(self):
        from src.core.scoring_long import calculate_long_volume_score
        stock = make_stock()
        df = make_df([100.0] * 25)
        ind = make_indicators({"Volume_Spike": float("nan")})
        score = calculate_long_volume_score(stock, ind, df).total
        assert 0 <= score <= config.LONG_VOLUME_WEIGHT

    def test_20d_lookback_used(self):
        # Accumulation pattern only in bars 1-20 (beyond 10d window).
        # If lookback were 10, those bars would be excluded → score=0.
        # With correct 20d lookback, strong accum bars are included → score>0.
        from src.core.scoring_long import calculate_long_volume_score
        closes = [101, 99] * 10 + [100.0] * 5   # strong accum in first 20, flat last 5
        opens  = [100] * 25
        vols   = [2_000_000 if c > o else 500_000 for c, o in zip(closes, opens)]
        vols[-5:] = [1_000_000] * 5              # flat bars: equal vol, no signal
        df = make_df(closes, opens=opens, volumes=vols)
        stock = make_stock()
        ind = make_indicators({"Volume_Spike": 1.0})
        score = calculate_long_volume_score(stock, ind, df).total
        assert score > 0

    def test_volume_spike_ignored(self):
        # Long mode ignores single-day spike — accum-only scoring.
        # Same df, same delivery; only Volume_Spike differs → scores must be equal.
        from src.core.scoring_long import calculate_long_volume_score
        closes = [101, 99] * 15
        opens  = [100] * 30
        vols   = [2_000_000 if c > o else 500_000 for c, o in zip(closes, opens)]
        df = make_df(closes, opens=opens, volumes=vols)
        stock_lo = make_stock(volume_spike=0.5)
        stock_hi = make_stock(volume_spike=5.0)
        ind_lo = make_indicators({"Volume_Spike": 0.5})
        ind_hi = make_indicators({"Volume_Spike": 5.0})
        score_lo = calculate_long_volume_score(stock_lo, ind_lo, df).total
        score_hi = calculate_long_volume_score(stock_hi, ind_hi, df).total
        assert score_lo == score_hi


class TestLongMomentumScore:
    def _ind(self, rsi=55.0):
        return make_indicators({"RSI": rsi})

    def test_ideal_rsi_zone_scores_highest(self):
        from src.core.scoring_long import calculate_long_momentum_score
        stock = make_stock()
        df = make_df([100 + i for i in range(30)])
        s_ideal      = calculate_long_momentum_score(stock, self._ind(55), df).total
        s_overbought = calculate_long_momentum_score(stock, self._ind(80), df).total
        assert s_ideal > s_overbought

    def test_rsi_below_40_applies_penalty(self):
        from src.core.scoring_long import calculate_long_momentum_score
        stock = make_stock()
        df_flat = make_df([100.0] * 30)
        # with no 20d trend bonus, RSI < 40 should score 0 (penalty zeroes it)
        score = calculate_long_momentum_score(stock, self._ind(35), df_flat).total
        assert score == 0

    def test_bounds(self):
        from src.core.scoring_long import calculate_long_momentum_score
        stock = make_stock()
        df = make_df([100 + i * 0.5 for i in range(250)])
        score = calculate_long_momentum_score(stock, self._ind(60), df).total
        assert 0 <= score <= config.LONG_MOMENTUM_WEIGHT

    def test_no_df_no_rsi_returns_zero(self):
        from src.core.scoring_long import calculate_long_momentum_score
        stock = make_stock()
        ind = make_indicators({"RSI": float("nan")})
        assert calculate_long_momentum_score(stock, ind, df=None, period_rsi=None).total == 0

    def test_52w_proximity_bonus_applied(self):
        from src.core.scoring_long import calculate_long_momentum_score
        # Best zone: 5-15% below 52w high (approaching breakout, room to run)
        # At resistance (0-5% below): 0 pts — rejection risk
        # Too far (>25% below): 0 pts — no near-term catalyst
        stock_best = make_stock(price=90.0)
        df_best    = make_df([90.0] * 200, highs=[100.0] * 200)   # 10% below → best zone
        stock_at   = make_stock(price=100.0)
        df_at_high = make_df([100.0] * 200, highs=[100.0] * 200)  # 0% below → at resistance, 0 pts
        s_best = calculate_long_momentum_score(stock_best, self._ind(55), df_best).total
        s_at   = calculate_long_momentum_score(stock_at,   self._ind(55), df_at_high).total
        assert s_best > s_at


class TestLongTechnicalScore:
    def _ind(self, adx=35.0, sma_50=95.0):
        return make_indicators({"ADX": adx, "SMA_50": sma_50})

    def _df_with_sma200(self, price, sma200_level, n=210):
        closes = [sma200_level] * (n - 1) + [price]
        return make_df(closes)

    def test_adx_below_15_returns_zero(self):
        from src.core.scoring_long import calculate_long_technical_score
        # < 15: truly choppy, no directional movement → hard zero
        ind = self._ind(adx=14.9)
        df = self._df_with_sma200(price=110, sma200_level=100)
        assert calculate_long_technical_score(ind, df).total == 0

    def test_adx_15_to_20_applies_30pct_penalty(self):
        from src.core.scoring_long import calculate_long_technical_score
        df = self._df_with_sma200(price=110, sma200_level=100)
        s_full    = calculate_long_technical_score(self._ind(adx=35), df).total
        s_weak    = calculate_long_technical_score(self._ind(adx=17), df).total
        # 15-20: 30% penalty → weak scores ~70% of full
        assert int(s_full * 0.60) <= s_weak <= int(s_full * 0.80) + 1

    def test_adx_20_to_30_applies_20pct_penalty(self):
        from src.core.scoring_long import calculate_long_technical_score
        df = self._df_with_sma200(price=110, sma200_level=100)
        s_full    = calculate_long_technical_score(self._ind(adx=35), df).total
        s_forming = calculate_long_technical_score(self._ind(adx=25), df).total
        # 20-30: 20% penalty → forming scores ~80% of full
        assert int(s_full * 0.70) <= s_forming <= s_full

    def test_above_sma200_scores_higher_than_below(self):
        from src.core.scoring_long import calculate_long_technical_score
        df_above = self._df_with_sma200(price=110, sma200_level=100)
        df_below = self._df_with_sma200(price=90,  sma200_level=100)
        # Pass Close matching df last row so SMA200 comparison is valid
        ind_above = make_indicators({"ADX": 35.0, "SMA_50": 95.0, "Close": 110.0})
        ind_below = make_indicators({"ADX": 35.0, "SMA_50": 95.0, "Close": 90.0})
        s_above = calculate_long_technical_score(ind_above, df_above).total
        s_below = calculate_long_technical_score(ind_below, df_below).total
        assert s_above > s_below

    def test_bounds(self):
        from src.core.scoring_long import calculate_long_technical_score
        df = self._df_with_sma200(price=115, sma200_level=100)
        score = calculate_long_technical_score(self._ind(adx=40), df).total
        assert 0 <= score <= config.LONG_TECHNICAL_WEIGHT

    def test_short_df_skips_sma200(self):
        from src.core.scoring_long import calculate_long_technical_score
        df = make_df([100.0] * 50)  # < 200 rows
        ind = self._ind(adx=35, sma_50=95.0)
        score = calculate_long_technical_score(ind, df).total
        assert 0 <= score <= config.LONG_TECHNICAL_WEIGHT


# ---------------------------------------------------------------------------
# Phase 2 — Swing mode scoring (scoring_swing.py)
# ---------------------------------------------------------------------------

class TestSwingVolumeScore:
    def _ind(self, vol_spike=2.0):
        return make_indicators({"Volume_Spike": vol_spike})

    def test_returns_named_breakdown(self):
        from src.core.scoring_swing import calculate_swing_volume_score
        stock = make_stock()
        df = make_df([100.0] * 10)
        result = calculate_swing_volume_score(stock, self._ind(), df)
        assert hasattr(result, 'total') and hasattr(result, 'spike_score')
        assert hasattr(result, 'accum_score') and hasattr(result, 'delivery_score')
        assert hasattr(result, 'delivery_available')

    def test_bounds(self):
        from src.core.scoring_swing import calculate_swing_volume_score
        stock = make_stock(volume_spike=3.0)
        df = make_df([100.0] * 20)
        result = calculate_swing_volume_score(stock, self._ind(3.0), df, delivery_pct=65.0)
        assert 0 <= result.total <= config.SWING_VOLUME_WEIGHT

    def test_no_delivery_available_false(self):
        from src.core.scoring_swing import calculate_swing_volume_score
        stock = make_stock()
        df = make_df([100.0] * 10)
        result = calculate_swing_volume_score(stock, self._ind(), df, delivery_pct=None)
        assert result.delivery_available is False
        assert result.delivery_score == 0

    def test_high_delivery_scores_delivery_max(self):
        from src.core.scoring_swing import calculate_swing_volume_score
        stock = make_stock()
        df = make_df([100.0] * 10)
        result = calculate_swing_volume_score(
            stock, self._ind(), df, delivery_pct=config.DELIVERY_HIGH_THRESHOLD
        )
        assert result.delivery_available is True
        assert result.delivery_score == config.SWING_VOLUME_WEIGHT

    def test_no_spike_no_accum_no_delivery_zero(self):
        from src.core.scoring_swing import calculate_swing_volume_score
        stock = make_stock(volume_spike=0.5, day_high=101.0, day_low=100.0, price=100.2)
        df = make_df(
            [99, 101] * 5,
            opens=[100] * 10,
            volumes=[2_000_000, 500_000] * 5,
        )
        ind = make_indicators({"Volume_Spike": 0.5})
        result = calculate_swing_volume_score(stock, ind, df, delivery_pct=None)
        assert result.total == 0


class TestSwingMomentumScore:
    # breakout scorer (pullback now default ON) — pin flag off to test the breakout path
    @pytest.fixture(autouse=True)
    def _breakout(self, monkeypatch):
        monkeypatch.setattr(config, "SWING_PULLBACK_ENABLED", False)

    def test_bounds(self):
        from src.core.scoring_swing import calculate_swing_momentum_score
        stock = make_stock(change_pct=2.0)
        df = make_df([100 + i * 0.5 for i in range(70)])
        ind = make_indicators({"ATR": 2.0})
        score = calculate_swing_momentum_score(stock, ind, df).total
        assert 0 <= score <= config.SWING_MOMENTUM_WEIGHT

    def test_strong_5d_trend_scores_higher(self):
        from src.core.scoring_swing import calculate_swing_momentum_score
        stock = make_stock(change_pct=1.5)
        ind = make_indicators({"ATR": 2.0})
        # Uptrend: last 6 closes rising >3%
        df_up   = make_df([100, 101, 102, 103, 104, 105])
        df_flat = make_df([100, 100, 100, 100, 100, 100])
        s_up   = calculate_swing_momentum_score(stock, ind, df_up).total
        s_flat = calculate_swing_momentum_score(stock, ind, df_flat).total
        assert s_up > s_flat

    def test_no_df_no_crash(self):
        from src.core.scoring_swing import calculate_swing_momentum_score
        stock = make_stock(change_pct=2.0)
        ind = make_indicators({"ATR": float("nan")})
        score = calculate_swing_momentum_score(stock, ind, df=None).total
        assert 0 <= score <= config.SWING_MOMENTUM_WEIGHT

    def test_negative_5d_trend_penalised(self):
        from src.core.scoring_swing import calculate_swing_momentum_score
        stock = make_stock(change_pct=0.5)
        ind = make_indicators({"ATR": 2.0})
        df_down = make_df([105, 104, 103, 102, 101, 100])
        df_up   = make_df([100, 101, 102, 103, 104, 105])
        s_down = calculate_swing_momentum_score(stock, ind, df_down).total
        s_up   = calculate_swing_momentum_score(stock, ind, df_up).total
        assert s_down < s_up


class TestSwingTechnicalScore:
    def _ind(self, rsi=45.0, adx=25.0, macd=1.0, macd_sig=0.5,
             ema_20=99.0, sma_50=95.0):
        return make_indicators({
            "RSI": rsi, "ADX": adx,
            "MACD": macd, "MACD_Signal": macd_sig,
            "EMA_20": ema_20, "SMA_50": sma_50,
        })

    def test_adx_below_20_returns_zero(self):
        from src.core.scoring_swing import calculate_swing_technical_score
        ind = self._ind(adx=15.0)
        assert calculate_swing_technical_score(ind, 90.0, 110.0).total == 0

    def test_bounds(self):
        from src.core.scoring_swing import calculate_swing_technical_score
        score = calculate_swing_technical_score(self._ind(), 90.0, 110.0).total
        assert 0 <= score <= config.SWING_TECHNICAL_WEIGHT

    def test_nan_adx_no_gate(self):
        from src.core.scoring_swing import calculate_swing_technical_score
        ind = self._ind(adx=float("nan"))
        score = calculate_swing_technical_score(ind, 90.0, 110.0).total
        assert 0 <= score <= config.SWING_TECHNICAL_WEIGHT

    def test_sma50_rising_above_scores_highest(self):
        from src.core.scoring_swing import calculate_swing_technical_score
        # flat-then-jump: SMA50_10ago≈80 < SMA_50=95 → sma50_rising=True → sma50_slope_pts fires
        closes_rising = [80.0] * 55 + [95.0] * 10
        df_rising = make_df(closes_rising)
        ind_above = self._ind(rsi=60, sma_50=95.0)   # price=100, >5% above SMA50
        ind_below = self._ind(rsi=60, sma_50=105.0)  # price below SMA50
        s_above = calculate_swing_technical_score(ind_above, 90.0, 110.0, df=df_rising).total
        s_below = calculate_swing_technical_score(ind_below, 90.0, 110.0, df=df_rising).total
        assert s_above > s_below


class TestSwingPatternScore:
    def test_returns_tuple(self):
        from src.core.scoring_swing import calculate_swing_pattern_score
        stock = make_stock()
        ind = make_indicators()
        df = make_df([100.0] * 5)
        result = calculate_swing_pattern_score(stock, ind, 95.0, 110.0, df=df)
        assert isinstance(result, tuple) and len(result) == 3

    def test_bounds(self):
        from src.core.scoring_swing import calculate_swing_pattern_score
        stock = make_stock(price=102.0, day_high=103.0, day_low=98.0)
        ind = make_indicators({"EMA_20": 99.0, "SMA_50": 95.0})
        df = make_df([100.0] * 10)
        score, _, _ = calculate_swing_pattern_score(stock, ind, 95.0, 110.0, df=df)
        assert 0 <= score <= config.SWING_PATTERN_WEIGHT

    def test_inside_bar_detected(self):
        from src.core.scoring_swing import calculate_swing_pattern_score
        stock = make_stock(price=100.0)
        ind = make_indicators()
        # c1: wide bar; c0: inside c1
        df = make_df(
            [100.0, 100.0, 101.0],   # c0 closes at 101 — top half of 98.5-101.5 range
            opens=[100.0, 99.0,  100.0],
            highs=[101.0, 102.0, 101.5],
            lows= [99.0,  98.0,  98.5],
        )
        _, _, pattern = calculate_swing_pattern_score(stock, ind, 95.0, 110.0, df=df)
        assert pattern == "Inside bar"

    def test_below_sma50_penalises_trend_score(self):
        from src.core.scoring_swing import calculate_swing_pattern_score
        stock_above = make_stock(price=102.0)
        stock_below = make_stock(price=92.0)
        ind_above = make_indicators({"EMA_20": 99.0, "SMA_50": 95.0})  # price > sma50
        ind_below = make_indicators({"EMA_20": 95.0, "SMA_50": 95.0})  # price < sma50
        df = make_df([100.0] * 5)
        s_above, _, _ = calculate_swing_pattern_score(stock_above, ind_above, 90.0, 110.0, df=df)
        s_below, _, _ = calculate_swing_pattern_score(stock_below, ind_below, 90.0, 110.0, df=df)
        assert s_above > s_below


# ---------------------------------------------------------------------------
# Phase 4 — ATR-based position thresholds (_refresh_single)
# ---------------------------------------------------------------------------

class TestATRPositionThresholds:
    """ATR multiples replace hardcoded % triggers in _refresh_single.

    Test setup: entry=100, ATR=4 (4% of price).
      breakeven_trigger = max(1.0×4, 1.5) = 4.0%
      trailing_trigger  = max(1.5×4, 3.0) = 6.0%
      pyramid_trigger   = max(2.0×4, 3.0) = 8.0%
      noise_floor       = -0.8×4          = -3.2%
    """

    ENTRY = 100.0
    ATR   = 4.0   # 4% of price

    def _make_pos(self, hard_stop=95.0, sl_at_breakeven=False, days_remaining=20):
        from src.core.models.positions import Position
        from datetime import timedelta
        return Position(
            id="atr-test",
            symbol="TEST.NS",
            entry_price=self.ENTRY,
            entry_date=date.today() - timedelta(days=30 - days_remaining),
            shares=10,
            position_value=self.ENTRY * 10,
            hard_stop_price=hard_stop,
            first_target_price=self.ENTRY * 1.10,
            second_target_price=self.ENTRY * 1.20,
            confidence_score=75,
            market_cap_category="large_cap",
            sl_at_breakeven=sl_at_breakeven,
        )

    def _refresh(self, pos, pnl_pct, atr=None):
        """Run _refresh_single with patched ATR and price derived from pnl_pct."""
        from src.trading.position_tracker import PositionTracker
        from unittest.mock import MagicMock, patch

        atr = atr if atr is not None else self.ATR
        current_price = self.ENTRY * (1 + pnl_pct / 100)
        df = make_df([current_price] * 30)
        mock_fetcher = MagicMock()
        mock_fetcher.fetch_ohlcv.return_value = df

        trail_result = {
            "trailing_stop_price": current_price - atr * 2,
            "recent_high": current_price,
            "atr": atr,
            "distance_pct": atr / current_price * 100,
        }

        tracker = PositionTracker.__new__(PositionTracker)
        tracker.positions = []

        with patch("src.trading.position_tracker.calculate_trailing_stop", return_value=trail_result):
            tracker._refresh_single(pos, mock_fetcher)
        return pos

    # ── Breakeven SL: fires at 1.0×ATR (= 4.0%) ──────────────────

    def test_breakeven_triggers_at_1x_atr(self):
        pos = self._make_pos()
        self._refresh(pos, pnl_pct=4.5)   # 4.5% > 4.0% trigger
        assert pos.sl_at_breakeven is True
        assert pos.hard_stop_price == self.ENTRY

    def test_breakeven_does_not_trigger_below_1x_atr(self):
        pos = self._make_pos()
        self._refresh(pos, pnl_pct=3.5)   # 3.5% < 4.0% trigger
        assert pos.sl_at_breakeven is False

    # ── Trailing stop: activates at 1.5×ATR (= 6.0%) ─────────────

    def test_trailing_activates_at_1_5x_atr(self):
        pos = self._make_pos()
        self._refresh(pos, pnl_pct=6.5)   # 6.5% > 6.0% trigger
        assert pos.trailing_stop_active is True

    def test_trailing_does_not_activate_below_1_5x_atr(self):
        pos = self._make_pos()
        self._refresh(pos, pnl_pct=5.5)   # 5.5% < 6.0% trigger
        assert pos.trailing_stop_active is False

    # ── Pyramid: fires at 2.0×ATR (= 8.0%) ───────────────────────

    def test_pyramid_triggers_at_2x_atr(self):
        pos = self._make_pos()
        self._refresh(pos, pnl_pct=8.5)   # 8.5% > 8.0% trigger
        assert pos.pyramid_triggered is True

    def test_pyramid_does_not_trigger_below_2x_atr(self):
        pos = self._make_pos()
        # atr_pct = ATR/current_price (not entry): at pnl=6%, price=106, atr_pct≈3.77%,
        # pyramid_trigger≈7.55% — 6.0 clearly below
        self._refresh(pos, pnl_pct=6.0)
        assert pos.pyramid_triggered is False

    # ── Noise floor: -0.8×ATR (= -3.2%) ──────────────────────────

    def test_small_loss_within_noise_floor_is_hold(self):
        pos = self._make_pos(hard_stop=80.0)   # stop far away
        self._refresh(pos, pnl_pct=-2.5)        # -2.5% > -3.2% floor → HOLD
        assert pos.action == "HOLD"

    def test_loss_beyond_noise_floor_is_not_hold(self):
        pos = self._make_pos(hard_stop=80.0)
        self._refresh(pos, pnl_pct=-4.0)        # -4.0% < -3.2% floor → WATCH/AVERAGE/EXIT
        assert pos.action != "HOLD"

    # ── Fallback when ATR unavailable (atr=0) ─────────────────────

    def test_fallback_breakeven_at_2pct_when_atr_zero(self):
        pos = self._make_pos()
        self._refresh(pos, pnl_pct=2.5, atr=0)   # 2.5% > fallback 2.0%
        assert pos.sl_at_breakeven is True

    def test_fallback_breakeven_not_at_1_5pct_when_atr_zero(self):
        pos = self._make_pos()
        self._refresh(pos, pnl_pct=1.5, atr=0)   # 1.5% < fallback 2.0%
        assert pos.sl_at_breakeven is False

    def test_fallback_trailing_at_3pct_when_atr_zero(self):
        pos = self._make_pos()
        self._refresh(pos, pnl_pct=3.5, atr=0)   # 3.5% > fallback 3.0%
        assert pos.trailing_stop_active is True

    def test_fallback_trailing_not_at_2_5pct_when_atr_zero(self):
        pos = self._make_pos()
        self._refresh(pos, pnl_pct=2.5, atr=0)   # 2.5% < fallback 3.0%
        assert pos.trailing_stop_active is False

    # ── Floor prevents premature triggers on low-vol stocks ───────

    def test_floor_prevents_trailing_before_3pct_low_atr(self):
        # ATR=1% → 1.5×ATR=1.5%, but floor=3.0% applies
        pos = self._make_pos()
        self._refresh(pos, pnl_pct=2.0, atr=1.0)   # 2.0% < floor 3.0%
        assert pos.trailing_stop_active is False

    def test_floor_triggers_trailing_above_3pct_low_atr(self):
        pos = self._make_pos()
        self._refresh(pos, pnl_pct=3.5, atr=1.0)   # 3.5% > floor 3.0%
        assert pos.trailing_stop_active is True
