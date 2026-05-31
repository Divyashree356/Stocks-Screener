"""Tests for Phase 5: Relative Strength vs Nifty gate + scoring."""

import pytest
import pandas as pd
from unittest.mock import MagicMock
from datetime import date

import config
from src.core.indicators.signals import calculate_relative_strength
from src.core.scoring import calculate_momentum_score
from src.core.scoring_swing import calculate_swing_momentum_score
from src.core.scoring_long import calculate_long_momentum_score


# ---------------------------------------------------------------------------
# Helpers (mirrors test_scoring.py helpers)
# ---------------------------------------------------------------------------

def make_df(closes, opens=None, highs=None, lows=None, volumes=None):
    n = len(closes)
    opens   = opens   or [c * 0.99 for c in closes]
    highs   = highs   or [c * 1.01 for c in closes]
    lows    = lows    or [c * 0.99 for c in closes]
    volumes = volumes or [1_000_000] * n
    idx = pd.date_range("2024-01-01", periods=n, freq="B")  # business days
    return pd.DataFrame({"Open": opens, "High": highs, "Low": lows,
                         "Close": closes, "Volume": volumes}, index=idx)


def make_stock(change_pct=1.5, price=100.0):
    s = MagicMock()
    s.change_percent = change_pct
    s.current_price  = price
    s.day_high       = price * 1.01
    s.day_low        = price * 0.99
    s.volume_spike   = 1.5
    s.market_cap     = 3_000_000_000_000
    s.symbol         = "TEST.NS"
    return s


def make_indicators(overrides=None):
    base = {
        "Close": 100.0, "RSI": 50.0,
        "MACD": 1.0, "MACD_Signal": 0.5,
        "BB_Upper": 110.0, "BB_Middle": 100.0, "BB_Lower": 90.0,
        "SMA_20": 98.0, "SMA_50": 95.0, "EMA_20": 99.0,
        "ADX": 30.0, "Volume_Spike": 1.5, "Momentum": 3.0,
        "ATR": 2.0,
    }
    if overrides:
        base.update(overrides)
    return pd.Series(base)


def make_screener_with_regime(regime_name: str, mode: str = "btst"):
    from src.core.screener import BTSTScreener
    s = BTSTScreener.__new__(BTSTScreener)
    s.current_regime = {
        "regime": regime_name,
        "nifty_history": pd.DataFrame(),
        "confidence_adjustment": 0,
    }
    s.delivery_unavailable_symbols = []
    s.mode = mode
    return s


# ---------------------------------------------------------------------------
# calculate_relative_strength — core function
# ---------------------------------------------------------------------------

class TestCalculateRelativeStrength:
    def _df(self, closes):
        return make_df(closes)

    def test_outperforming_stock(self):
        # stock +5%, nifty +2% → RS_outperformance = +3%
        stock_df = self._df([100, 101, 102, 103, 105])
        nifty_df = self._df([100, 100.5, 101, 101.5, 102])
        result = calculate_relative_strength(stock_df, nifty_df, period=4)
        outperf = result["stock_return_pct"] - result["benchmark_return_pct"]
        assert outperf > 0

    def test_underperforming_stock(self):
        # stock +1%, nifty +5% → RS_outperformance negative
        stock_df = self._df([100, 100.2, 100.5, 100.7, 101])
        nifty_df = self._df([100, 101, 102, 103, 105])
        result = calculate_relative_strength(stock_df, nifty_df, period=4)
        outperf = result["stock_return_pct"] - result["benchmark_return_pct"]
        assert outperf < 0

    def test_equal_performance_zero_outperformance(self):
        closes = [100, 101, 102, 103, 104]
        result = calculate_relative_strength(self._df(closes), self._df(closes), period=4)
        outperf = result["stock_return_pct"] - result["benchmark_return_pct"]
        assert abs(outperf) < 0.01

    def test_empty_stock_df_returns_error(self):
        result = calculate_relative_strength(pd.DataFrame(), make_df([100, 101, 102, 103, 104]), period=4)
        assert "error" in result

    def test_empty_benchmark_df_returns_error(self):
        result = calculate_relative_strength(make_df([100, 101, 102, 103, 104]), pd.DataFrame(), period=4)
        assert "error" in result

    def test_too_short_df_returns_error(self):
        # period=5 but only 3 rows
        result = calculate_relative_strength(make_df([100, 101, 102]), make_df([100, 101, 102]), period=5)
        assert "error" in result

    def test_rs_ratio_outperforming_above_one(self):
        stock_df = self._df([100, 101, 102, 103, 106])
        nifty_df = self._df([100, 100.5, 101, 101.5, 102])
        result = calculate_relative_strength(stock_df, nifty_df, period=4)
        assert result["rs_ratio"] > 1.0

    def test_rs_ratio_underperforming_below_one(self):
        stock_df = self._df([100, 100.2, 100.4, 100.6, 101])
        nifty_df = self._df([100, 101, 102, 103, 105])
        result = calculate_relative_strength(stock_df, nifty_df, period=4)
        assert result["rs_ratio"] < 1.0


# ---------------------------------------------------------------------------
# RS scoring component — BTST momentum score
# ---------------------------------------------------------------------------

class TestBTSTMomentumRSBonus:
    def _score(self, rs_value):
        stock = make_stock(change_pct=1.5)
        ind   = make_indicators()
        df    = make_df([100 + i for i in range(25)])
        return calculate_momentum_score(stock, ind, df, tier="short", rs_value=rs_value).total

    def test_rs_none_no_change(self):
        s_without = calculate_momentum_score(
            make_stock(change_pct=1.5), make_indicators(),
            make_df([100 + i for i in range(25)]), tier="short", rs_value=None
        ).total
        s_with_none = self._score(None)
        assert s_without == s_with_none

    def test_strong_rs_adds_points(self):
        s_no_rs   = self._score(None)
        s_with_rs = self._score(3.5)   # RS +3.5% → +5 pts
        assert s_with_rs > s_no_rs

    def test_rs_increments_by_tier(self):
        # RS > 3% > RS > 2% > RS > 1% > RS > 0% — each should give fewer pts
        s_rs3 = self._score(3.5)
        s_rs2 = self._score(2.5)
        s_rs1 = self._score(1.5)
        s_rs0 = self._score(0.5)
        assert s_rs3 >= s_rs2 >= s_rs1 >= s_rs0

    def test_negative_rs_penalises(self):
        s_no_rs      = self._score(None)
        s_slight_neg = self._score(-0.5)   # -0.5% to 0%: no penalty
        s_neg        = self._score(-1.5)   # -2% to -1%: -2 pts
        s_heavy_neg  = self._score(-2.5)   # < -2%: -3 pts
        assert s_no_rs >= s_slight_neg
        assert s_slight_neg >= s_neg
        assert s_neg >= s_heavy_neg

    def test_score_bounded_by_momentum_weight(self):
        # Even with max RS bonus, score must not exceed MOMENTUM_WEIGHT
        score = self._score(10.0)   # huge RS
        assert score <= config.MOMENTUM_WEIGHT

    def test_score_non_negative(self):
        score = self._score(-10.0)  # huge negative RS
        assert score >= 0


# ---------------------------------------------------------------------------
# RS delta 1d — today's alpha vs Nifty (BTST short tier only)
# ---------------------------------------------------------------------------

class TestRSDelta1d:
    def _base(self):
        return calculate_momentum_score(
            make_stock(change_pct=1.5), make_indicators(),
            make_df([100 + i for i in range(25)]), tier="short",
            rs_value=None, rs_delta_1d=None,
        ).total

    def _score(self, rs_delta_1d, tier="short"):
        return calculate_momentum_score(
            make_stock(change_pct=1.5), make_indicators(),
            make_df([100 + i for i in range(25)]), tier=tier,
            rs_value=None, rs_delta_1d=rs_delta_1d,
        ).total

    def test_strong_alpha_adds_high_bonus(self):
        # delta > +3% → RS_DELTA_1D_BONUS_HIGH
        assert self._score(4.0) == self._base() + config.RS_DELTA_1D_BONUS_HIGH

    def test_moderate_alpha_adds_mid_bonus(self):
        # delta +1–3% → RS_DELTA_1D_BONUS_MID
        assert self._score(2.0) == self._base() + config.RS_DELTA_1D_BONUS_MID

    def test_beta_rider_no_bonus(self):
        # delta 0–1% → no change
        assert self._score(0.5) == self._base()

    def test_slight_underperform_no_penalty(self):
        # delta -1–0% → no change
        assert self._score(-0.5) == self._base()

    def test_underperform_applies_penalty(self):
        # delta < -1% → RS_DELTA_1D_PENALTY
        assert self._score(-2.0) == self._base() - config.RS_DELTA_1D_PENALTY

    def test_none_delta_no_change(self):
        assert self._score(None) == self._base()

    def test_ignored_for_medium_tier(self):
        base_med = self._score(None, tier="medium")
        assert self._score(5.0, tier="medium") == base_med

    def test_ignored_for_long_tier(self):
        base_long = self._score(None, tier="long")
        assert self._score(5.0, tier="long") == base_long

    def test_score_bounded_by_momentum_weight(self):
        assert self._score(10.0) <= config.MOMENTUM_WEIGHT

    def test_score_non_negative(self):
        assert self._score(-10.0) >= 0


# ---------------------------------------------------------------------------
# RS scoring component — Swing momentum score
# ---------------------------------------------------------------------------

class TestSwingMomentumRSBonus:
    def _score(self, rs_value):
        stock = make_stock(change_pct=1.5)
        ind   = make_indicators({"ATR": 2.0})
        df    = make_df([100.0] * 70)  # flat → stock at 60d high → high60_pts positive, RS penalty has room
        return calculate_swing_momentum_score(stock, ind, df, rs_value=rs_value).total

    def test_rs_none_no_change(self):
        s_without = calculate_swing_momentum_score(
            make_stock(change_pct=1.5), make_indicators({"ATR": 2.0}),
            make_df([100.0] * 70), rs_value=None
        ).total
        assert s_without == self._score(None)

    def test_strong_rs_adds_points(self):
        assert self._score(3.5) > self._score(None)

    def test_negative_rs_penalises(self):
        assert self._score(-2.5) < self._score(None)

    def test_bounded_by_swing_momentum_weight(self):
        assert self._score(10.0) <= config.SWING_MOMENTUM_WEIGHT

    def test_non_negative(self):
        assert self._score(-10.0) >= 0


# ---------------------------------------------------------------------------
# RS scoring component — Long momentum score
# ---------------------------------------------------------------------------

class TestLongMomentumRSBonus:
    def _score(self, rs_value):
        stock = make_stock(change_pct=1.0)
        ind   = make_indicators({"RSI": 58.0})
        df    = make_df([100 + i * 0.3 for i in range(250)])
        return calculate_long_momentum_score(stock, ind, df, period_rsi=58.0, rs_value=rs_value).total

    def test_strong_rs_adds_points(self):
        assert self._score(3.5) > self._score(None)

    def test_negative_rs_penalises(self):
        assert self._score(-2.5) < self._score(None)

    def test_bounded_by_long_momentum_weight(self):
        assert self._score(10.0) <= config.LONG_MOMENTUM_WEIGHT

    def test_non_negative(self):
        assert self._score(-10.0) >= 0


# ---------------------------------------------------------------------------
# _determine_signal_type — RS gate logic
# ---------------------------------------------------------------------------

class TestRSGate:
    def _screener(self, regime):
        return make_screener_with_regime(regime)

    # --- Sideways regime ---

    def test_sideways_strong_rs_high_conf_returns_buy(self):
        # RS > 2%, confidence >= RS_BUY_CONFIDENCE_SIDEWAYS (70) → BUY
        s = self._screener("sideways")
        result = s._determine_signal_type(
            config.RS_BUY_CONFIDENCE_SIDEWAYS, make_stock(),
            tier="short", rs_value=config.RS_STRONG_THRESHOLD + 0.1
        )
        assert result == "BUY"

    def test_sideways_strong_rs_low_conf_returns_watch_or_hold(self):
        # RS > 2% but confidence too low for BUY → does not force BUY
        s = self._screener("sideways")
        result = s._determine_signal_type(
            config.RS_BUY_CONFIDENCE_SIDEWAYS - 1, make_stock(),
            tier="short", rs_value=config.RS_STRONG_THRESHOLD + 0.1
        )
        assert result in ("WATCH", "HOLD")

    def test_sideways_weak_rs_watch_conf_returns_watch(self):
        # RS 0–2%, confidence >= RS_WATCH_CONFIDENCE_SIDEWAYS (75) → WATCH
        s = self._screener("sideways")
        result = s._determine_signal_type(
            config.RS_WATCH_CONFIDENCE_SIDEWAYS, make_stock(),
            tier="short", rs_value=1.0   # 0 < 1.0 < RS_STRONG_THRESHOLD
        )
        assert result == "WATCH"

    def test_sideways_negative_rs_falls_to_old_threshold(self):
        # RS < 0 → falls through to old threshold (87 for short). 80 < 87 → HOLD
        # delivery_available=True disables normalization so threshold stays at base 87
        s = self._screener("sideways")
        result = s._determine_signal_type(80, make_stock(), tier="short", delivery_available=True, rs_value=-1.0)
        assert result == "HOLD"

    def test_sideways_negative_rs_old_threshold_watch(self):
        # RS < 0 → falls through. 87 >= 87 → WATCH (not BUY — sideways)
        s = self._screener("sideways")
        result = s._determine_signal_type(87, make_stock(), tier="short", rs_value=-1.0)
        assert result == "WATCH"

    def test_sideways_no_rs_original_behavior(self):
        # rs_value=None → skip RS block entirely, old threshold applies
        # delivery_available=True disables normalization so threshold stays at base 87
        s = self._screener("sideways")
        r_hold = s._determine_signal_type(86, make_stock(), tier="short", delivery_available=True, rs_value=None)
        r_watch = s._determine_signal_type(87, make_stock(), tier="short", delivery_available=True, rs_value=None)
        assert r_hold == "HOLD"
        assert r_watch == "WATCH"

    # --- Bear regime ---

    def test_bear_strong_rs_high_conf_returns_buy(self):
        s = self._screener("bear")
        result = s._determine_signal_type(
            config.RS_BUY_CONFIDENCE_BEAR, make_stock(),
            tier="short", rs_value=config.RS_STRONG_THRESHOLD + 0.1
        )
        assert result == "BUY"

    def test_bear_strong_rs_sideways_conf_not_enough(self):
        # Bear needs higher confidence than sideways for BUY
        s = self._screener("bear")
        result = s._determine_signal_type(
            config.RS_BUY_CONFIDENCE_SIDEWAYS, make_stock(),
            tier="short", rs_value=config.RS_STRONG_THRESHOLD + 0.1
        )
        # RS_BUY_CONFIDENCE_SIDEWAYS (70) < RS_BUY_CONFIDENCE_BEAR (82) → not BUY
        assert result in ("WATCH", "HOLD")

    def test_bear_no_rs_original_behavior(self):
        # delivery_available=True disables normalization so threshold stays at base 85
        s = self._screener("bear")
        r_hold  = s._determine_signal_type(84, make_stock(), tier="short", delivery_available=True, rs_value=None)
        r_watch = s._determine_signal_type(85, make_stock(), tier="short", delivery_available=True, rs_value=None)
        assert r_hold  == "HOLD"
        assert r_watch == "WATCH"

    # --- Bull regime ---

    def test_bull_no_drag_unchanged(self):
        # RS = +1% in bull, confidence fine → BUY as before
        s = self._screener("bull")
        result = s._determine_signal_type(70, make_stock(), tier="short", rs_value=1.0)
        assert result == "BUY"

    def test_bull_drag_stock_downgraded_to_watch(self):
        # RS < RS_BULL_DRAG_THRESHOLD (-3%) in bull → BUY downgraded to WATCH
        s = self._screener("bull")
        result = s._determine_signal_type(
            70, make_stock(), tier="short",
            rs_value=config.RS_BULL_DRAG_THRESHOLD - 0.1
        )
        assert result == "WATCH"

    def test_bull_drag_hold_stays_hold(self):
        # RS < drag threshold but confidence too low anyway → HOLD not WATCH
        # delivery_available=True disables delivery normalization so threshold stays at MIN_CONFIDENCE_BULL (65)
        s = self._screener("bull")
        result = s._determine_signal_type(
            60, make_stock(), tier="short",
            delivery_available=True,
            rs_value=config.RS_BULL_DRAG_THRESHOLD - 0.1
        )
        assert result == "HOLD"

    def test_bull_no_rs_data_unaffected(self):
        # rs_value=None in bull → original behavior preserved
        # delivery_available=True disables delivery normalization so threshold stays at MIN_CONFIDENCE_BULL (65)
        s = self._screener("bull")
        assert s._determine_signal_type(65, make_stock(), tier="short", delivery_available=True, rs_value=None) == "BUY"
        assert s._determine_signal_type(64, make_stock(), tier="short", delivery_available=True, rs_value=None) == "HOLD"

    # --- Avoid signal not broken ---

    def test_avoid_signal_preserved(self):
        # change_percent < -2% → AVOID regardless of RS
        s = self._screener("sideways")
        stock = make_stock(change_pct=-3.0)
        result = s._determine_signal_type(50, stock, tier="short", rs_value=1.0)
        assert result == "AVOID"


# ---------------------------------------------------------------------------
# BTSTSignal model — new fields present
# ---------------------------------------------------------------------------

class TestBTSTSignalRSFields:
    def test_rs_value_field_exists(self):
        from src.core.models.signals import BTSTSignal
        sig = BTSTSignal(
            symbol="TEST.NS", signal_type="HOLD", confidence=50,
            current_price=100.0, holding_period_days=1,
            rs_value=1.5, rs_lookback_days=3,
        )
        assert sig.rs_value == 1.5
        assert sig.rs_lookback_days == 3

    def test_rs_fields_default_none(self):
        from src.core.models.signals import BTSTSignal
        sig = BTSTSignal(
            symbol="TEST.NS", signal_type="HOLD", confidence=50,
            current_price=100.0, holding_period_days=1,
        )
        assert sig.rs_value is None
        assert sig.rs_lookback_days is None


# ---------------------------------------------------------------------------
# Market regime — nifty_history in return dict
# ---------------------------------------------------------------------------

class TestRegimeNiftyHistory:
    def _run_detect(self, n=210):
        from src.analysis.market_regime import RegimeDetector
        from unittest.mock import patch
        import pandas as pd

        closes = pd.Series([100.0] * n, index=pd.date_range("2023-01-01", periods=n, freq="B"))
        df = pd.DataFrame({
            "Close": closes, "High": closes * 1.01,
            "Low": closes * 0.99, "Volume": [1_000_000] * n,
        })
        with patch("src.analysis.market_regime.yf.Ticker") as mock_ticker, \
             patch("src.analysis.market_regime.calculate_ema") as mock_ema, \
             patch("src.analysis.market_regime.calculate_adx") as mock_adx, \
             patch("src.market.pcr.fetch_pcr", return_value=None), \
             patch("src.market.pcr.pcr_threshold_adjustment", return_value=0), \
             patch("src.market.pcr.pcr_label", return_value="neutral"):
            mock_ticker.return_value.history.return_value = df
            mock_ema.side_effect = [
                pd.Series([105.0] * n, index=df.index),
                pd.Series([100.0] * n, index=df.index),
            ]
            mock_adx.return_value = pd.Series([30.0] * n, index=df.index)
            from src.analysis.market_regime import RegimeDetector as RD
            RD._cache = None
            return RD()._detect()

    def test_nifty_history_key_exists(self):
        result = self._run_detect()
        assert "nifty_history" in result

    def test_nifty_history_is_dataframe(self):
        result = self._run_detect()
        assert isinstance(result["nifty_history"], pd.DataFrame)

    def test_nifty_history_has_close_column(self):
        result = self._run_detect()
        assert "Close" in result["nifty_history"].columns

    def test_nifty_history_length(self):
        result = self._run_detect()
        assert len(result["nifty_history"]) == 35

    def test_unknown_regime_has_empty_nifty_history(self):
        from src.analysis.market_regime import RegimeDetector
        result = RegimeDetector._unknown_regime()
        assert "nifty_history" in result
        assert result["nifty_history"].empty


# ---------------------------------------------------------------------------
# RS date alignment guard
# ---------------------------------------------------------------------------

class TestRSDateAlignment:
    def test_misaligned_dates_return_none(self):
        """When stock and Nifty dates don't overlap, RS must be None (no crash)."""
        from src.core.screener import BTSTScreener
        import pandas as pd

        s = BTSTScreener.__new__(BTSTScreener)
        s.mode = "btst"
        s.current_regime = {
            "regime": "sideways",
            "nifty_history": pd.DataFrame(
                {"Close": [100, 101, 102]},
                index=pd.date_range("2024-06-01", periods=3, freq="B")
            ),
            "confidence_adjustment": 0,
        }

        # Stock df has completely different dates
        stock_df = make_df([200, 201, 202, 203, 204])  # dates start 2024-01-01

        nifty_history = s.current_regime["nifty_history"]
        # Replicate alignment logic
        lookback = config.RS_LOOKBACK_BTST
        nifty_tail = nifty_history[nifty_history.index.isin(stock_df.index)].tail(lookback + 1)
        stock_tail = stock_df[stock_df.index.isin(nifty_tail.index)].tail(lookback + 1)
        insufficient = len(nifty_tail) < lookback or len(stock_tail) < lookback
        assert insufficient, "No overlap — RS should be skipped"

    def test_aligned_dates_compute_rs(self):
        """When dates align, RS computation succeeds."""
        import pandas as pd
        from src.core import indicators

        shared_idx = pd.date_range("2024-01-01", periods=6, freq="B")
        stock_df = pd.DataFrame({"Close": [100, 101, 102, 103, 104, 106]}, index=shared_idx)
        nifty_df = pd.DataFrame({"Close": [100, 100.5, 101, 101.5, 102, 102]}, index=shared_idx)

        lookback = 3
        nifty_tail = nifty_df[nifty_df.index.isin(stock_df.index)].tail(lookback + 1)
        stock_tail = stock_df[stock_df.index.isin(nifty_tail.index)].tail(lookback + 1)

        assert len(nifty_tail) >= lookback
        result = indicators.calculate_relative_strength(stock_tail, nifty_tail, period=lookback)
        assert "error" not in result
        outperf = result["stock_return_pct"] - result["benchmark_return_pct"]
        assert outperf > 0   # stock outperformed
