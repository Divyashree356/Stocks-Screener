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
        assert result["risk_reward"] >= 1.8  # R:R fix still applies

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

    def test_hard_stop_hit_sets_exit_not_closed(self):
        from src.trading.position_tracker import PositionTracker
        from unittest.mock import patch, MagicMock

        tracker = PositionTracker.__new__(PositionTracker)
        tracker.positions = []

        pos = self._make_position(entry=100.0, hard_stop=95.0, sl_at_breakeven=False)
        df = self._make_ohlcv_df(price=93.0, n=30)

        mock_fetcher = MagicMock()
        mock_fetcher.fetch_ohlcv.return_value = df

        tracker._refresh_single(pos, mock_fetcher)

        assert pos.status == "open"
        assert pos.action == "EXIT"
        assert "hard sl" in pos.action_reason.lower() or "hard stop" in pos.action_reason.lower()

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
    def _run_detect(self, price, ema_50, ema_200, adx):
        from src.analysis.market_regime import RegimeDetector
        from unittest.mock import patch, MagicMock
        import pandas as pd

        n = 210
        closes = pd.Series([price] * n,
                           index=pd.date_range("2023-01-01", periods=n, freq="D"))
        df = pd.DataFrame({
            "Close": closes,
            "High": closes * 1.01,
            "Low": closes * 0.99,
            "Volume": [1_000_000] * n,
        })

        with patch("src.analysis.market_regime.yf.Ticker") as mock_ticker, \
             patch("src.analysis.market_regime.calculate_ema") as mock_ema, \
             patch("src.analysis.market_regime.calculate_adx") as mock_adx, \
             patch("src.analysis.market_regime.RegimeDetector._detect",
                   wraps=RegimeDetector()._detect):
            mock_ticker.return_value.history.return_value = df
            mock_ema.side_effect = [
                pd.Series([ema_50] * n, index=df.index),
                pd.Series([ema_200] * n, index=df.index),
            ]
            mock_adx.return_value = pd.Series([adx] * n, index=df.index)

            with patch("src.market.pcr.fetch_pcr", return_value=None), \
                 patch("src.market.pcr.pcr_threshold_adjustment", return_value=0), \
                 patch("src.market.pcr.pcr_label", return_value="neutral"):
                detector = RegimeDetector()
                RegimeDetector._cache = None
                return detector._detect()

    def test_bull_requires_adx_above_25(self):
        # price above both EMAs, ADX=24 → sideways (not bull)
        result = self._run_detect(price=110, ema_50=100, ema_200=100, adx=24)
        assert result["regime"] == "sideways"

    def test_bull_confirmed_at_adx_26(self):
        result = self._run_detect(price=110, ema_50=100, ema_200=100, adx=26)
        assert result["regime"] == "bull"

    def test_bear_requires_adx_above_25(self):
        # price below both EMAs, ADX=24 → sideways (not bear)
        result = self._run_detect(price=90, ema_50=100, ema_200=100, adx=24)
        assert result["regime"] == "sideways"

    def test_bear_confirmed_at_adx_26(self):
        result = self._run_detect(price=90, ema_50=100, ema_200=100, adx=26)
        assert result["regime"] == "bear"

    def test_mixed_ema_always_sideways(self):
        # price above EMA50 but below EMA200 → sideways regardless of ADX
        result = self._run_detect(price=105, ema_50=100, ema_200=110, adx=30)
        assert result["regime"] == "sideways"


# ---------------------------------------------------------------------------
# Phase 1a — Mode-specific smart tiers
# ---------------------------------------------------------------------------

class TestModeSmartTiers:
    def test_btst_tiers(self):
        from src.core.screener import BTSTScreener
        assert BTSTScreener(mode="btst")._smart_tiers == [1, 3, 5]

    def test_swing_tiers(self):
        from src.core.screener import BTSTScreener
        assert BTSTScreener(mode="swing")._smart_tiers == [7, 10, 15]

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
        # sideways short: MIN_CONFIDENCE_THRESHOLD(75) + sideways_adj(12) = 87
        s = self._screener_with_regime("sideways")
        assert s._determine_signal_type(86, make_stock(), tier="short", delivery_available=True) == "HOLD"
        assert s._determine_signal_type(87, make_stock(), tier="short", delivery_available=True) == "BUY"

    def test_bear_short_tier_threshold_is_85(self):
        # bear short: MIN_CONFIDENCE_THRESHOLD(75) + bear_adj(10) = 85
        s = self._screener_with_regime("bear")
        assert s._determine_signal_type(84, make_stock(), tier="short", delivery_available=True) == "HOLD"
        assert s._determine_signal_type(85, make_stock(), tier="short", delivery_available=True) == "BUY"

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
        assert r["risk_reward"] >= config.MIN_RISK_REWARD

    def test_rr_clears_min_rr_for_day3(self):
        from src.core.indicators.signals import get_dynamic_target
        r = get_dynamic_target(self._df(), holding_days=3)
        assert r["risk_reward"] >= config.MIN_RISK_REWARD

    def test_rr_clears_min_rr_for_day5(self):
        from src.core.indicators.signals import get_dynamic_target
        r = get_dynamic_target(self._df(), holding_days=5)
        assert r["risk_reward"] >= config.MIN_RISK_REWARD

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

    def test_target_is_2x_sl(self):
        from src.core.indicators.signals import get_dynamic_target
        r = get_dynamic_target(self._df(day_low_offset=10.0), holding_days=1)
        # target = min(sl * 2.0, max_target); if not capped, should be exactly 2×
        expected = r["stop_loss_pct"] * 2.0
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
