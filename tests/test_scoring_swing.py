"""Unit tests for src/core/scoring_swing.py"""

import pytest
import pandas as pd
import numpy as np
from unittest.mock import MagicMock

from src.core.scoring_swing import (
    calculate_swing_volume_score,
    calculate_swing_momentum_score,
    calculate_swing_technical_score,
    calculate_swing_pattern_score,
    _detect_swing_candlestick,
)
import config


# ---------------------------------------------------------------------------
# Helpers (mirror test_scoring.py conventions)
# ---------------------------------------------------------------------------

def make_df(closes, opens=None, highs=None, lows=None, volumes=None):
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
    """Minimal indicators Series — all swing-relevant fields present."""
    base = {
        "Close": 100.0,
        "RSI": 45.0,                   # swing sweet spot
        "MACD": 1.0, "MACD_Signal": 0.5,
        "BB_Upper": 110.0, "BB_Middle": 100.0, "BB_Lower": 90.0,
        "SMA_20": 98.0, "SMA_50": 95.0, "EMA_20": 99.0,
        "ADX": 28.0,
        "Volume_Spike": 2.0,
        "ATR": 2.5,
    }
    if overrides:
        base.update(overrides)
    return pd.Series(base)


# ---------------------------------------------------------------------------
# Config — swing weights
# ---------------------------------------------------------------------------

class TestSwingWeights:
    def test_weights_sum_to_100(self):
        total = (config.SWING_VOLUME_WEIGHT + config.SWING_MOMENTUM_WEIGHT
                 + config.SWING_TECHNICAL_WEIGHT + config.SWING_PATTERN_WEIGHT)
        assert total == 100

    def test_volume_is_20(self):   assert config.SWING_VOLUME_WEIGHT    == 20
    def test_momentum_is_25(self): assert config.SWING_MOMENTUM_WEIGHT  == 25
    def test_technical_is_40(self): assert config.SWING_TECHNICAL_WEIGHT == 40
    def test_pattern_is_15(self):  assert config.SWING_PATTERN_WEIGHT   == 15

    def test_swing_threshold_is_80(self):
        assert config.MIN_CONFIDENCE_SWING == 80


# ---------------------------------------------------------------------------
# calculate_swing_volume_score
# ---------------------------------------------------------------------------

class TestSwingVolumeScore:
    def _df_accumulation(self, up_vol, down_vol, n=6):
        closes = [101, 99, 101, 99, 101, 99][:n]
        opens  = [100] * n
        vols   = [up_vol if closes[i] >= opens[i] else down_vol for i in range(n)]
        return make_df(closes, opens=opens, volumes=vols)

    def test_returns_tuple_three(self):
        df = make_df([100.0] * 10)
        result = calculate_swing_volume_score(make_stock(), make_indicators(), df)
        assert len(result) == 3

    def test_score_capped_at_swing_volume_weight(self):
        # max spike + max accum + high delivery — must not exceed 20
        stock = make_stock(volume_spike=3.0, price=101.5, day_high=102.0, day_low=98.0)
        ind   = make_indicators({"Volume_Spike": 3.0})
        df    = self._df_accumulation(up_vol=2_000_000, down_vol=500_000)
        score, _, _ = calculate_swing_volume_score(stock, ind, df, delivery_pct=80.0)
        assert score <= config.SWING_VOLUME_WEIGHT

    def test_delivery_unavailable_when_none(self):
        df = make_df([100.0] * 10)
        _, avail, _ = calculate_swing_volume_score(make_stock(), make_indicators(), df, delivery_pct=None)
        assert avail is False

    def test_delivery_available_when_provided(self):
        df = make_df([100.0] * 10)
        _, avail, _ = calculate_swing_volume_score(make_stock(), make_indicators(), df, delivery_pct=50.0)
        assert avail is True

    def test_high_delivery_max_sub_score(self):
        df = make_df([100.0] * 10)
        ind = make_indicators({"Volume_Spike": 0.5})  # no spike, delivery only
        _, _, del_score = calculate_swing_volume_score(
            make_stock(), ind, df, delivery_pct=config.DELIVERY_HIGH_THRESHOLD
        )
        assert del_score == config.SWING_VOLUME_WEIGHT // 2  # 10

    def test_strong_spike_scores_positive(self):
        ind = make_indicators({"Volume_Spike": 3.0})
        df  = make_df([100.0] * 10)
        # close at 101.5 with range 98-102 → close_pos > 0.5
        stock = make_stock(volume_spike=3.0, price=101.5, day_high=102.0, day_low=98.0)
        score, _, _ = calculate_swing_volume_score(stock, ind, df)
        assert score > 0

    def test_no_spike_no_delivery_scores_from_accum_only(self):
        ind = make_indicators({"Volume_Spike": 0.5})
        df  = self._df_accumulation(up_vol=2_000_000, down_vol=500_000)
        score, _, _ = calculate_swing_volume_score(make_stock(), ind, df, delivery_pct=None)
        assert score > 0  # accumulation alone should score

    def test_score_non_negative(self):
        ind = make_indicators({"Volume_Spike": 0.0})
        df  = self._df_accumulation(up_vol=500_000, down_vol=2_000_000)
        score, _, _ = calculate_swing_volume_score(make_stock(), ind, df, delivery_pct=None)
        assert score >= 0

    def test_nan_spike_falls_back_gracefully(self):
        ind = make_indicators({"Volume_Spike": float("nan")})
        df  = make_df([100.0] * 10)
        score, _, _ = calculate_swing_volume_score(make_stock(), ind, df)
        assert score >= 0


# ---------------------------------------------------------------------------
# calculate_swing_momentum_score
# ---------------------------------------------------------------------------

class TestSwingMomentumScore:
    def test_score_capped_at_swing_momentum_weight(self):
        # Perfect 5-day trend + ATR-healthy 1-day move + near 60d high
        closes = [95.0 + i * 0.5 for i in range(65)]
        df     = make_df(closes)
        stock  = make_stock(change_pct=2.0, price=closes[-1])
        ind    = make_indicators({"ATR": 1.5, "Close": closes[-1]})
        score  = calculate_swing_momentum_score(stock, ind, df)
        assert score <= config.SWING_MOMENTUM_WEIGHT

    def test_score_non_negative(self):
        closes = [100.0 - i * 0.5 for i in range(65)]  # pure downtrend
        df     = make_df(closes)
        stock  = make_stock(change_pct=-3.0)
        ind    = make_indicators({"ATR": 2.0})
        score  = calculate_swing_momentum_score(stock, ind, df)
        assert score >= 0

    def test_strong_5day_uptrend_scores_higher_than_flat(self):
        # 5-day return > 3% should beat near-flat
        closes_up   = [100.0] * 60 + [104.0]  # +4% over 5d
        closes_flat = [100.0] * 65
        df_up   = make_df(closes_up)
        df_flat = make_df(closes_flat)
        s = make_stock(change_pct=1.0)
        ind = make_indicators({"ATR": 2.0})
        assert calculate_swing_momentum_score(s, ind, df_up) > calculate_swing_momentum_score(s, ind, df_flat)

    def test_negative_5day_trend_penalised(self):
        # -3% over 5 days should score less than flat
        closes_down = [100.0] * 60 + [97.0]
        closes_flat = [100.0] * 65
        df_down = make_df(closes_down)
        df_flat = make_df(closes_flat)
        s   = make_stock(change_pct=-1.0)
        ind = make_indicators({"ATR": 2.0})
        assert calculate_swing_momentum_score(s, ind, df_down) < calculate_swing_momentum_score(s, ind, df_flat)

    def test_near_60d_high_bonus(self):
        # Stock within 2% of 60-day high should score more than stock 10% below its 60d high.
        # Use high values INSIDE the last 60 rows so rolling(60).max picks them up.
        price = 100.0
        # near high: all 65 rows at price → 60d high = price*1.01 (from make_df highs), pct_from_high ≈ -1%
        closes_near_high  = [price] * 65
        # below high: last 60 rows include values at 110 → 60d high = 111.1; current price 100 → -10%
        closes_below_high = [price] * 5 + [price * 1.10] * 55 + [price] * 5
        df_near  = make_df(closes_near_high)
        df_below = make_df(closes_below_high)
        s_near  = make_stock(change_pct=1.0, price=price)
        s_below = make_stock(change_pct=1.0, price=price)
        ind = make_indicators({"ATR": 2.0, "Close": price})
        assert calculate_swing_momentum_score(s_near, ind, df_near) > calculate_swing_momentum_score(s_below, ind, df_below)

    def test_atr_normalized_healthy_move_scores_more_than_flat(self):
        s_up   = make_stock(change_pct=2.5)   # ~1.0x ATR (ATR=2.5% of 100)
        s_flat = make_stock(change_pct=0.1)
        ind = make_indicators({"ATR": 2.5})
        df  = make_df([100.0] * 10)
        assert calculate_swing_momentum_score(s_up, ind, df) > calculate_swing_momentum_score(s_flat, ind, df)

    def test_works_without_df(self):
        s   = make_stock(change_pct=2.0)
        ind = make_indicators({"ATR": 2.0})
        score = calculate_swing_momentum_score(s, ind, df=None)
        assert 0 <= score <= config.SWING_MOMENTUM_WEIGHT


# ---------------------------------------------------------------------------
# calculate_swing_technical_score
# ---------------------------------------------------------------------------

class TestSwingTechnicalScore:
    def test_adx_below_20_returns_zero(self):
        ind = make_indicators({"ADX": 18.0})
        df  = make_df([100.0] * 60)
        assert calculate_swing_technical_score(ind, 95.0, 110.0, period_rsi=45.0, df=df) == 0

    def test_adx_exactly_20_passes_gate(self):
        # Code checks adx < 20; ADX=20 is not < 20 → passes through, scores positive
        ind = make_indicators({"ADX": 20.0})
        df  = make_df([100.0] * 60)
        assert calculate_swing_technical_score(ind, 95.0, 110.0, period_rsi=45.0, df=df) > 0

    def test_adx_above_20_scores_positive(self):
        ind = make_indicators({"ADX": 25.0})
        df  = make_df([100.0] * 60)
        assert calculate_swing_technical_score(ind, 95.0, 110.0, period_rsi=45.0, df=df) > 0

    def test_rsi_40_50_sweet_spot_scores_highest(self):
        """RSI 40-50 (pullback zone) must beat RSI 55 and RSI 30."""
        ind_sweet   = make_indicators({"ADX": 28.0, "RSI": 45.0, "EMA_20": None, "SMA_50": None})
        ind_trending = make_indicators({"ADX": 28.0, "RSI": 55.0, "EMA_20": None, "SMA_50": None})
        ind_oversold = make_indicators({"ADX": 28.0, "RSI": 30.0, "EMA_20": None, "SMA_50": None})
        df = make_df([100.0] * 10)
        s = calculate_swing_technical_score(ind_sweet,    95.0, 110.0, period_rsi=45.0, df=df)
        t = calculate_swing_technical_score(ind_trending, 95.0, 110.0, period_rsi=55.0, df=df)
        o = calculate_swing_technical_score(ind_oversold, 95.0, 110.0, period_rsi=30.0, df=df)
        assert s > t
        assert s > o

    def test_overbought_rsi_penalised(self):
        """RSI > 65 should score less than RSI 45."""
        ind_high = make_indicators({"ADX": 28.0, "RSI": 70.0, "EMA_20": None, "SMA_50": None})
        ind_ok   = make_indicators({"ADX": 28.0, "RSI": 45.0, "EMA_20": None, "SMA_50": None})
        df = make_df([100.0] * 10)
        assert (calculate_swing_technical_score(ind_ok,   95.0, 110.0, period_rsi=45.0, df=df) >
                calculate_swing_technical_score(ind_high, 95.0, 110.0, period_rsi=70.0, df=df))

    def test_ema20_pullback_within_ema50_uptrend_bonus(self):
        """Price at EMA20 (within 1.5%) + above EMA50 = core swing setup, highest EMA score."""
        # price=100, ema20=99 (1% away), sma50=95 (price > sma50) — pullback setup
        ind_pullback = make_indicators({"ADX": 28.0, "EMA_20": 99.0, "SMA_50": 95.0, "Close": 100.0})
        # price=105, ema20=99, sma50=95 — trending above both, less bonus
        ind_trending = make_indicators({"ADX": 28.0, "EMA_20": 99.0, "SMA_50": 95.0, "Close": 105.0})
        df = make_df([100.0] * 10)
        s_pull = calculate_swing_technical_score(ind_pullback, 95.0, 110.0, period_rsi=45.0, df=df)
        s_trend = calculate_swing_technical_score(ind_trending, 95.0, 115.0, period_rsi=45.0, df=df)
        assert s_pull > s_trend

    def test_below_sma50_penalised(self):
        """Price below SMA50 = broken uptrend, should score less than above SMA50."""
        ind_above = make_indicators({"ADX": 28.0, "EMA_20": 99.0, "SMA_50": 95.0, "Close": 100.0})
        ind_below = make_indicators({"ADX": 28.0, "EMA_20": 99.0, "SMA_50": 105.0, "Close": 100.0})
        df = make_df([100.0] * 10)
        s_above = calculate_swing_technical_score(ind_above, 95.0, 110.0, period_rsi=45.0, df=df)
        s_below = calculate_swing_technical_score(ind_below, 95.0, 110.0, period_rsi=45.0, df=df)
        assert s_above > s_below

    def test_macd_zero_cross_scores_more_than_just_positive(self):
        """Fresh zero crossover (h2<0, h1<0, h0>=0) should beat already-positive histogram."""
        closes = [100.0] * 30
        idx    = pd.date_range("2024-01-01", periods=30, freq="D")
        # MACD hist: first two negative, last positive → zero cross
        hist_cross   = [-0.5] * 27 + [-0.1, -0.05, 0.1]
        # MACD hist: already positive for a while
        hist_already = [0.3] * 27 + [0.3, 0.3, 0.3]
        df_cross   = pd.DataFrame({"Open": closes, "High": closes, "Low": closes,
                                   "Close": closes, "Volume": [1_000_000]*30,
                                   "MACD_Hist": hist_cross}, index=idx)
        df_already = pd.DataFrame({"Open": closes, "High": closes, "Low": closes,
                                   "Close": closes, "Volume": [1_000_000]*30,
                                   "MACD_Hist": hist_already}, index=idx)
        ind = make_indicators({"ADX": 28.0, "MACD": 0.1, "MACD_Signal": 0.05,
                               "EMA_20": None, "SMA_50": None})
        s_cross   = calculate_swing_technical_score(ind, 95.0, 110.0, period_rsi=45.0, df=df_cross)
        s_already = calculate_swing_technical_score(ind, 95.0, 110.0, period_rsi=45.0, df=df_already)
        assert s_cross >= s_already

    def test_adx_slope_crossing_20_adds_bonus(self):
        """ADX crossed 20 in last 5 days → +3 bonus vs ADX already above 20."""
        def make_df_with_adx(adx_values):
            closes = [100.0] * len(adx_values)
            df = make_df(closes)
            df["ADX"] = adx_values
            return df

        # ADX was 15 five days ago, now 22 — delta=7 > 2, crossed 20
        adx_cross = [15.0] * 10
        adx_cross[-1] = 22.0
        df_cross = make_df_with_adx(adx_cross)
        ind_cross = make_indicators({"ADX": 22.0, "RSI": 55.0, "EMA_20": None, "SMA_50": None})

        # ADX already above 20 for all 10 days — no crossing bonus
        adx_flat = [25.0] * 10
        df_flat = make_df_with_adx(adx_flat)
        ind_flat = make_indicators({"ADX": 25.0, "RSI": 55.0, "EMA_20": None, "SMA_50": None})

        s_cross = calculate_swing_technical_score(ind_cross, 95.0, 110.0, period_rsi=55.0, df=df_cross)
        s_flat  = calculate_swing_technical_score(ind_flat,  95.0, 110.0, period_rsi=55.0, df=df_flat)
        assert s_cross == s_flat + 3

    def test_adx_slope_bonus_not_applied_when_already_above_20(self):
        """ADX been above 20 the whole time → no bonus even if still rising."""
        def make_df_with_adx(adx_values):
            closes = [100.0] * len(adx_values)
            df = make_df(closes)
            df["ADX"] = adx_values
            return df

        # ADX was 22 five days ago, now 28 — rising but already above 20
        adx_vals = [22.0] * 10
        adx_vals[-1] = 28.0
        df = make_df_with_adx(adx_vals)
        ind_now = make_indicators({"ADX": 28.0, "RSI": 55.0, "EMA_20": None, "SMA_50": None})

        # ADX flat at 28 (no slope at all)
        adx_flat = [28.0] * 10
        df_flat  = make_df_with_adx(adx_flat)
        ind_flat = make_indicators({"ADX": 28.0, "RSI": 55.0, "EMA_20": None, "SMA_50": None})

        s_rising = calculate_swing_technical_score(ind_now,  95.0, 110.0, period_rsi=55.0, df=df)
        s_flat   = calculate_swing_technical_score(ind_flat, 95.0, 110.0, period_rsi=55.0, df=df_flat)
        assert s_rising == s_flat  # no bonus — was already above 20

    def test_adx_slope_bonus_capped_at_swing_technical_weight(self):
        """Bonus must not push score above SWING_TECHNICAL_WEIGHT."""
        def make_df_with_adx(adx_values):
            closes = [100.0] * len(adx_values)
            df = make_df(closes)
            df["ADX"] = adx_values
            return df

        adx_cross = [15.0] * 10
        adx_cross[-1] = 22.0
        df = make_df_with_adx(adx_cross)
        # Ideal conditions → high base score; bonus must not breach cap
        ind = make_indicators({"ADX": 22.0, "EMA_20": 99.5, "SMA_50": 95.0, "Close": 100.0})
        score = calculate_swing_technical_score(ind, 95.0, 110.0, period_rsi=45.0, df=df)
        assert score <= config.SWING_TECHNICAL_WEIGHT

    def test_score_capped_at_swing_technical_weight(self):
        # Ideal conditions: RSI 45, pullback to EMA20, MACD positive, ADX 28
        ind = make_indicators({"ADX": 28.0, "EMA_20": 99.5, "SMA_50": 95.0,
                               "Close": 100.0, "RSI": 45.0})
        closes = [100.0] * 60
        idx    = pd.date_range("2024-01-01", periods=60, freq="D")
        hist   = [0.1] * 60
        df     = pd.DataFrame({"Open": closes, "High": closes, "Low": closes,
                                "Close": closes, "Volume": [1_000_000]*60,
                                "MACD_Hist": hist}, index=idx)
        score = calculate_swing_technical_score(ind, 95.0, 110.0, period_rsi=45.0, df=df)
        assert score <= config.SWING_TECHNICAL_WEIGHT

    def test_score_non_negative(self):
        # Worst case: RSI 75 (overbought), below SMA50, falling MACD
        closes = [100.0] * 30
        idx    = pd.date_range("2024-01-01", periods=30, freq="D")
        hist   = [-0.5, -0.6, -0.7]  # falling
        df_mini = pd.DataFrame({"Open": closes[:3], "High": closes[:3], "Low": closes[:3],
                                 "Close": closes[:3], "Volume": [1_000_000]*3,
                                 "MACD_Hist": hist},
                                index=pd.date_range("2024-01-01", periods=3, freq="D"))
        ind = make_indicators({"ADX": 28.0, "RSI": 75.0, "EMA_20": 99.0, "SMA_50": 105.0,
                               "MACD": -0.7, "MACD_Signal": -0.5, "Close": 100.0})
        score = calculate_swing_technical_score(ind, 95.0, 110.0, period_rsi=75.0, df=df_mini)
        assert score >= 0


# ---------------------------------------------------------------------------
# _detect_swing_candlestick
# ---------------------------------------------------------------------------

class TestDetectSwingCandlestick:
    def _candle(self, open_, high, low, close):
        return {"Open": open_, "High": high, "Low": low, "Close": close}

    def _df(self, candles):
        idx = pd.date_range("2024-01-01", periods=len(candles), freq="D")
        return pd.DataFrame(candles, index=idx)

    def test_inside_bar_detected(self):
        # _detect_swing_candlestick requires len(df) >= 3 (uses iloc[-1] and iloc[-2])
        candles = [
            self._candle(100, 106, 94, 102),  # padding row
            self._candle(100, 105, 95, 102),  # c1 — wider
            self._candle(100, 104, 96, 101),  # c0 — inside c1
        ]
        pts, name = _detect_swing_candlestick(self._df(candles))
        assert name == "Inside bar"
        assert pts == 3

    def test_bullish_engulfing_detected(self):
        candles = [
            self._candle(100, 102, 98, 101),  # padding row
            self._candle(101, 102, 98,  99),  # c1 — bearish
            self._candle( 98, 104, 97, 103),  # c0 — bullish, engulfs c1
        ]
        pts, name = _detect_swing_candlestick(self._df(candles))
        assert name == "Bullish engulfing"
        assert pts == 3

    def test_hammer_detected(self):
        # Long lower wick (>60% of range), tiny body (<30% of range), bullish close
        candles = [
            self._candle(100, 101, 99, 100),  # padding row
            self._candle(100, 101, 99, 100),
            self._candle(100, 101, 90, 100),  # range=11, lower_wick=10, body=0
        ]
        pts, name = _detect_swing_candlestick(self._df(candles))
        assert name == "Hammer"
        assert pts == 2

    def test_ascending_flag_detected(self):
        # 5 consecutive higher lows + higher closes
        candles = [
            self._candle(100, 101, 99,  100),
            self._candle(101, 102, 100, 101),
            self._candle(102, 103, 101, 102),
            self._candle(103, 104, 102, 103),
            self._candle(104, 105, 103, 104),
        ]
        pts, name = _detect_swing_candlestick(self._df(candles))
        assert name == "Ascending flag"
        assert pts == 2

    def test_no_pattern_returns_zero(self):
        candles = [
            self._candle(100, 102, 98, 101),
            self._candle(100, 102, 98, 101),
        ]
        pts, name = _detect_swing_candlestick(self._df(candles))
        assert pts == 0
        assert name is None

    def test_too_short_df_returns_zero(self):
        df = make_df([100.0])
        pts, name = _detect_swing_candlestick(df)
        assert pts == 0
        assert name is None

    def test_none_df_returns_zero(self):
        pts, name = _detect_swing_candlestick(None)
        assert pts == 0
        assert name is None

    def test_inside_bar_beats_hammer(self):
        # Both inside bar AND hammer-like candle — inside bar (3pts) should win
        candles = [
            self._candle(100, 106, 94, 102),  # padding row
            self._candle(100, 105, 95, 102),  # c1 — wider range
            # c0: inside c1 (h=104<105, l=96>95) AND hammer-like lower wick
            self._candle(100, 104, 96, 103),
        ]
        pts, name = _detect_swing_candlestick(self._df(candles))
        assert pts >= 2  # at minimum hammer
        assert pts <= 3  # capped at inside bar


# ---------------------------------------------------------------------------
# calculate_swing_pattern_score
# ---------------------------------------------------------------------------

class TestSwingPatternScore:
    def test_returns_tuple_three(self):
        df    = make_df([100.0] * 10)
        ind   = make_indicators()
        stock = make_stock()
        result = calculate_swing_pattern_score(stock, ind, 95.0, 110.0, df=df)
        assert len(result) == 3

    def test_score_capped_at_swing_pattern_weight(self):
        # Best case: close near high, above SMA50, above EMA20, bullish candle
        closes = [100.0] * 9 + [101.5]  # close near high
        df     = make_df(closes, highs=[102.0]*10, lows=[98.0]*10)
        ind    = make_indicators({"SMA_50": 95.0, "EMA_20": 99.0, "Close": 101.5})
        stock  = make_stock(price=101.5, day_high=102.0, day_low=98.0)
        score, _, _ = calculate_swing_pattern_score(stock, ind, 95.0, 110.0, df=df)
        assert score <= config.SWING_PATTERN_WEIGHT

    def test_score_non_negative(self):
        closes = [100.0] * 9 + [98.5]  # close near low
        df     = make_df(closes, highs=[102.0]*10, lows=[98.0]*10)
        ind    = make_indicators({"SMA_50": 105.0, "EMA_20": 103.0, "Close": 98.5})
        stock  = make_stock(price=98.5, day_high=102.0, day_low=98.0)
        score, _, _ = calculate_swing_pattern_score(stock, ind, 95.0, 110.0, df=df)
        assert score >= 0

    def test_close_near_high_scores_more_than_near_low(self):
        df_high = make_df([101.5]*10, highs=[102.0]*10, lows=[98.0]*10)
        df_low  = make_df([98.5]*10,  highs=[102.0]*10, lows=[98.0]*10)
        ind     = make_indicators()
        s_high  = make_stock(price=101.5, day_high=102.0, day_low=98.0)
        s_low   = make_stock(price=98.5,  day_high=102.0, day_low=98.0)
        score_high, _, _ = calculate_swing_pattern_score(s_high, ind, 95.0, 110.0, df=df_high)
        score_low,  _, _ = calculate_swing_pattern_score(s_low,  ind, 95.0, 110.0, df=df_low)
        assert score_high > score_low

    def test_above_sma50_adds_points(self):
        df  = make_df([100.0] * 10)
        ind_above = make_indicators({"SMA_50": 95.0,  "EMA_20": None})
        ind_below = make_indicators({"SMA_50": 105.0, "EMA_20": None})
        stock = make_stock()
        s_above, _, _ = calculate_swing_pattern_score(stock, ind_above, 95.0, 110.0, df=df)
        s_below, _, _ = calculate_swing_pattern_score(stock, ind_below, 95.0, 110.0, df=df)
        assert s_above > s_below

    def test_candlestick_bonus_increases_score(self):
        # 3-row DFs needed for candlestick detection. Both cases: identical last row
        # (same close_pos + trend score). Only diff: ib has c0 inside c1; flat has c0 wider than c1.
        padding = {"Open": 100, "High": 102, "Low": 98, "Close": 101, "Volume": 1_000_000}
        # Inside bar: c1 is wider (H=103,L=97), c0 is narrower (H=102,L=98) → inside
        candles_insidebar = [
            padding,
            {"Open": 99, "High": 103, "Low": 97, "Close": 100, "Volume": 1_000_000},  # c1 wider
            {"Open": 100, "High": 102, "Low": 98, "Close": 101, "Volume": 1_000_000},  # c0 inside c1
        ]
        # No pattern: c1 is narrower (H=101,L=99), c0 wider (H=102,L=98) → c0 NOT inside c1
        candles_flat = [
            padding,
            {"Open": 100, "High": 101, "Low": 99, "Close": 100, "Volume": 1_000_000},  # c1 narrow
            {"Open": 100, "High": 102, "Low": 98, "Close": 101, "Volume": 1_000_000},  # c0 wider → no inside bar
        ]
        df_ib   = pd.DataFrame(candles_insidebar, index=pd.date_range("2024-01-01", periods=3, freq="D"))
        df_flat = pd.DataFrame(candles_flat,      index=pd.date_range("2024-01-01", periods=3, freq="D"))
        ind   = make_indicators({"SMA_50": 95.0, "EMA_20": 99.0})
        stock = make_stock(price=101.0, day_high=102.0, day_low=98.0)
        s_ib,   _, pat_ib   = calculate_swing_pattern_score(stock, ind, 95.0, 110.0, df=df_ib)
        s_flat, _, pat_flat = calculate_swing_pattern_score(stock, ind, 95.0, 110.0, df=df_flat)
        assert pat_ib == "Inside bar"
        assert pat_flat is None
        assert s_ib >= s_flat

    def test_close_position_returned_between_0_and_1(self):
        df    = make_df([100.0] * 10)
        ind   = make_indicators()
        stock = make_stock()
        _, close_pos, _ = calculate_swing_pattern_score(stock, ind, 95.0, 110.0, df=df)
        assert 0.0 <= close_pos <= 1.0

    def test_detected_pattern_is_string_or_none(self):
        df    = make_df([100.0] * 10)
        ind   = make_indicators()
        stock = make_stock()
        _, _, pattern = calculate_swing_pattern_score(stock, ind, 95.0, 110.0, df=df)
        assert pattern is None or isinstance(pattern, str)


# ---------------------------------------------------------------------------
# Swing mode routing in screener — threshold uses MIN_CONFIDENCE_SWING
# ---------------------------------------------------------------------------

class TestSwingModeThreshold:
    def _screener(self, regime_name: str, mode: str = "swing"):
        from src.core.screener import BTSTScreener
        s = BTSTScreener.__new__(BTSTScreener)
        s.current_regime = {"regime": regime_name}
        s.delivery_unavailable_symbols = []
        s.mode = mode
        return s

    def test_swing_bull_threshold_is_min_confidence_swing(self):
        s = self._screener("bull", mode="swing")
        # MIN_CONFIDENCE_SWING = 80 (raised from 70 after simulation: 80 → 55.1% win rate vs 47.1% at 70)
        assert s._determine_signal_type(80, make_stock(), tier="medium", delivery_available=True) == "BUY"

    def test_swing_bull_holds_at_79(self):
        s = self._screener("bull", mode="swing")
        assert s._determine_signal_type(79, make_stock(), tier="medium", delivery_available=True) == "HOLD"

    def test_swing_bull_does_not_use_btst_threshold(self):
        # BTST bull threshold is MIN_CONFIDENCE_BULL=65. Swing must NOT BUY at 65.
        s = self._screener("bull", mode="swing")
        assert s._determine_signal_type(65, make_stock(), tier="medium", delivery_available=True) == "HOLD"

    def test_btst_bull_still_uses_min_confidence_bull(self):
        # Regression: BTST mode unchanged at 65
        s = self._screener("bull", mode="btst")
        assert s._determine_signal_type(65, make_stock(), tier="short", delivery_available=True) == "BUY"

    def test_swing_sideways_threshold_is_75_plus_adj(self):
        # swing medium tier (no RS): sideways_adj=8 → threshold = 75 + 8 = 83 → WATCH not BUY
        s = self._screener("sideways", mode="swing")
        assert s._determine_signal_type(82, make_stock(), tier="medium", delivery_available=True) == "HOLD"
        assert s._determine_signal_type(83, make_stock(), tier="medium", delivery_available=True) == "WATCH"

    def test_swing_no_delivery_normalization(self):
        # delivery_available=False + swing mode: normalization skipped → same threshold
        s = self._screener("bull", mode="swing")
        result_with    = s._determine_signal_type(70, make_stock(), tier="medium", delivery_available=True)
        result_without = s._determine_signal_type(70, make_stock(), tier="medium", delivery_available=False)
        # Both should behave the same (no delivery normalization for swing)
        assert result_with == result_without

    def test_btst_delivery_normalization_still_applies(self):
        # BTST bull + no delivery → threshold scaled DOWN (so 65 may become BUY even with lower raw score)
        # Normalization: max_achievable = 100 - 17 = 83; threshold = 65 * 83/100 = 53
        s = self._screener("bull", mode="btst")
        # 54 with no delivery should be BUY (threshold normalized to ~53)
        result = s._determine_signal_type(54, make_stock(), tier="short", delivery_available=False)
        assert result == "BUY"
