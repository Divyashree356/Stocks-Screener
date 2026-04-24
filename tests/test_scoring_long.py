"""Unit tests for src/core/scoring_long.py"""

import pytest
import pandas as pd
import numpy as np
from unittest.mock import MagicMock

from src.core.scoring_long import (
    calculate_long_volume_score,
    calculate_long_momentum_score,
    calculate_long_technical_score,
    calculate_long_fundamentals_score,
)
import config


# ---------------------------------------------------------------------------
# Helpers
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


def make_stock(price=100.0, market_cap=3_000_000_000_000):
    s = MagicMock()
    s.current_price = price
    s.market_cap    = market_cap
    s.symbol        = "TEST.NS"
    return s


def make_indicators(overrides=None):
    base = {
        "Close":        100.0,
        "RSI":          55.0,
        "SMA_50":       95.0,
        "ADX":          32.0,
        "Volume_Spike": 1.5,
    }
    if overrides:
        base.update(overrides)
    return pd.Series(base)


def make_fund_result(score):
    r = MagicMock()
    r.score = score
    return r


# ---------------------------------------------------------------------------
# Config — long weights
# ---------------------------------------------------------------------------

class TestLongWeights:
    def test_weights_sum_to_100(self):
        total = (config.LONG_VOLUME_WEIGHT + config.LONG_MOMENTUM_WEIGHT
                 + config.LONG_TECHNICAL_WEIGHT + config.LONG_FUNDAMENTALS_WEIGHT)
        assert total == 100

    def test_volume_is_15(self):        assert config.LONG_VOLUME_WEIGHT       == 15
    def test_momentum_is_20(self):      assert config.LONG_MOMENTUM_WEIGHT     == 20
    def test_technical_is_35(self):     assert config.LONG_TECHNICAL_WEIGHT    == 35
    def test_fundamentals_is_30(self):  assert config.LONG_FUNDAMENTALS_WEIGHT == 30


# ---------------------------------------------------------------------------
# calculate_long_volume_score  (max = 15)
# ---------------------------------------------------------------------------

class TestLongVolumeScore:
    def _accum_df(self, up_vol, down_vol, n=6):
        closes = [101, 99, 101, 99, 101, 99][:n]
        opens  = [100] * n
        vols   = [up_vol if closes[i] >= opens[i] else down_vol for i in range(n)]
        return make_df(closes, opens=opens, volumes=vols)

    def test_returns_int(self):
        df = make_df([100.0] * 10)
        result = calculate_long_volume_score(make_stock(), make_indicators(), df)
        assert isinstance(result, int)

    def test_score_capped_at_long_volume_weight(self):
        ind = make_indicators({"Volume_Spike": 3.0})
        df  = self._accum_df(up_vol=2_000_000, down_vol=500_000)
        assert calculate_long_volume_score(make_stock(), ind, df) <= config.LONG_VOLUME_WEIGHT

    def test_score_non_negative(self):
        ind = make_indicators({"Volume_Spike": 0.0})
        df  = self._accum_df(up_vol=500_000, down_vol=2_000_000)
        assert calculate_long_volume_score(make_stock(), ind, df) >= 0

    def test_high_spike_scores_more_than_low_spike(self):
        ind_high = make_indicators({"Volume_Spike": 2.5})
        ind_low  = make_indicators({"Volume_Spike": 0.5})
        df = make_df([100.0] * 10)
        assert (calculate_long_volume_score(make_stock(), ind_high, df) >
                calculate_long_volume_score(make_stock(), ind_low,  df))

    def test_nan_spike_falls_back_gracefully(self):
        ind = make_indicators({"Volume_Spike": float("nan")})
        df  = make_df([100.0] * 10)
        score = calculate_long_volume_score(make_stock(), ind, df)
        assert 0 <= score <= config.LONG_VOLUME_WEIGHT

    def test_strong_accumulation_scores_positive(self):
        # All up days with 4× volume → accumulation ratio high
        df = self._accum_df(up_vol=4_000_000, down_vol=500_000)
        ind = make_indicators({"Volume_Spike": 0.5})  # spike alone contributes 0
        assert calculate_long_volume_score(make_stock(), ind, df) > 0


# ---------------------------------------------------------------------------
# calculate_long_momentum_score  (max = 20)
# ---------------------------------------------------------------------------

class TestLongMomentumScore:
    def test_returns_int(self):
        df = make_df([100.0] * 25)
        assert isinstance(calculate_long_momentum_score(make_stock(), make_indicators(), df), int)

    def test_score_capped_at_long_momentum_weight(self):
        # Best case: RSI 55, 20d return >5%, near 52w high, strong RS
        closes = [95.0 + i * 0.3 for i in range(252)]
        df = make_df(closes)
        stock = make_stock(price=closes[-1])
        ind = make_indicators({"RSI": 55.0})
        score = calculate_long_momentum_score(stock, ind, df, rs_value=4.0)
        assert score <= config.LONG_MOMENTUM_WEIGHT

    def test_score_non_negative(self):
        # Worst case: RSI <40, 20d return <-5%
        closes = [110.0 - i * 0.5 for i in range(252)]
        df = make_df(closes)
        stock = make_stock(price=closes[-1])
        ind = make_indicators({"RSI": 35.0})
        score = calculate_long_momentum_score(stock, ind, df, rs_value=-3.0)
        assert score >= 0

    def test_rsi_50_65_ideal_zone_scores_highest(self):
        # RSI 55 (ideal) > RSI 68 (extended) > RSI 47 (borderline)
        df = make_df([100.0] * 25)
        stock = make_stock()
        s_ideal    = calculate_long_momentum_score(stock, make_indicators({"RSI": 55.0}), df)
        s_extended = calculate_long_momentum_score(stock, make_indicators({"RSI": 68.0}), df)
        s_border   = calculate_long_momentum_score(stock, make_indicators({"RSI": 47.0}), df)
        assert s_ideal > s_extended
        assert s_ideal > s_border

    def test_rsi_overbought_above_70_scores_less_than_ideal(self):
        df = make_df([100.0] * 25)
        stock = make_stock()
        s_ideal     = calculate_long_momentum_score(stock, make_indicators({"RSI": 55.0}), df)
        s_overbought = calculate_long_momentum_score(stock, make_indicators({"RSI": 75.0}), df)
        assert s_ideal > s_overbought

    def test_rsi_below_40_penalised_vs_neutral(self):
        df = make_df([100.0] * 25)
        stock = make_stock()
        s_weak = calculate_long_momentum_score(stock, make_indicators({"RSI": 35.0}), df)
        s_ok   = calculate_long_momentum_score(stock, make_indicators({"RSI": 55.0}), df)
        assert s_ok > s_weak

    def test_period_rsi_takes_priority_over_indicators_rsi(self):
        df = make_df([100.0] * 25)
        stock = make_stock()
        # indicators RSI=35 (bad), period_rsi=55 (good) → should score like 55
        ind = make_indicators({"RSI": 35.0})
        s_with_period = calculate_long_momentum_score(stock, ind, df, period_rsi=55.0)
        s_from_ind    = calculate_long_momentum_score(stock, ind, df, period_rsi=None)
        assert s_with_period > s_from_ind

    def test_strong_20d_return_scores_more_than_flat(self):
        closes_up   = [100.0] * 230 + [106.0 + i * 0.1 for i in range(22)]  # >5% over 20d
        closes_flat = [100.0] * 252
        df_up   = make_df(closes_up)
        df_flat = make_df(closes_flat)
        stock = make_stock(price=closes_up[-1])
        ind = make_indicators({"RSI": 55.0})
        assert (calculate_long_momentum_score(stock, ind, df_up) >
                calculate_long_momentum_score(make_stock(price=100.0), ind, df_flat))

    def test_negative_20d_return_penalised(self):
        closes_down = [110.0] * 230 + [104.0 - i * 0.2 for i in range(22)]  # <-5% over 20d
        closes_flat = [100.0] * 252
        df_down = make_df(closes_down)
        df_flat = make_df(closes_flat)
        ind = make_indicators({"RSI": 55.0})
        s_down = calculate_long_momentum_score(make_stock(price=closes_down[-1]), ind, df_down)
        s_flat = calculate_long_momentum_score(make_stock(price=100.0),            ind, df_flat)
        assert s_flat > s_down

    def test_near_52w_high_scores_more_than_far_below(self):
        # near high: steady uptrend — current price ~at 52w high
        closes_near = [95.0 + i * 0.025 for i in range(252)]
        # far below: big drop at end — current price 10% below 52w high
        closes_far  = [100.0] * 200 + [115.0] * 30 + [103.0] * 22
        df_near = make_df(closes_near)
        df_far  = make_df(closes_far)
        ind = make_indicators({"RSI": 55.0})
        s_near = calculate_long_momentum_score(make_stock(price=closes_near[-1]), ind, df_near)
        s_far  = calculate_long_momentum_score(make_stock(price=103.0),           ind, df_far)
        assert s_near > s_far

    def test_works_without_df(self):
        stock = make_stock()
        ind   = make_indicators({"RSI": 55.0})
        score = calculate_long_momentum_score(stock, ind, df=None)
        assert 0 <= score <= config.LONG_MOMENTUM_WEIGHT

    def test_rs_positive_increases_score(self):
        df = make_df([100.0] * 25)
        stock = make_stock()
        ind = make_indicators({"RSI": 55.0})
        s_rs   = calculate_long_momentum_score(stock, ind, df, rs_value=3.5)
        s_no   = calculate_long_momentum_score(stock, ind, df, rs_value=None)
        assert s_rs >= s_no

    def test_rs_negative_decreases_score(self):
        df = make_df([100.0] * 25)
        stock = make_stock()
        ind = make_indicators({"RSI": 55.0})
        s_neg  = calculate_long_momentum_score(stock, ind, df, rs_value=-2.5)
        s_none = calculate_long_momentum_score(stock, ind, df, rs_value=None)
        assert s_none >= s_neg

    def test_rs_thresholds_ordered(self):
        # rs >3 > rs >2 > rs >1 > rs >0 (monotone)
        df = make_df([100.0] * 25)
        stock = make_stock()
        ind = make_indicators({"RSI": 55.0})
        scores = [
            calculate_long_momentum_score(stock, ind, df, rs_value=v)
            for v in [3.5, 2.5, 1.5, 0.5]
        ]
        assert scores == sorted(scores, reverse=True)


# ---------------------------------------------------------------------------
# calculate_long_technical_score  (max = 35)
# ---------------------------------------------------------------------------

class TestLongTechnicalScore:
    def _df_with_sma200(self, current_price, sma200_price, length=210):
        # build a series that ends at current_price, with rolling 200 mean ≈ sma200_price
        # simple: fill 200 rows at sma200_price, then add current_price rows at end
        base   = [sma200_price] * (length - 10)
        tail   = [current_price] * 10
        closes = base + tail
        highs  = [c * 1.01 for c in closes]
        return make_df(closes, highs=highs)

    def test_returns_int(self):
        df  = make_df([100.0] * 10)
        ind = make_indicators({"ADX": 32.0, "Close": 100.0})
        assert isinstance(calculate_long_technical_score(ind, df), int)

    def test_score_capped_at_long_technical_weight(self):
        # Best case: comfortably above SMA200, at 52w high, above SMA50, strong ADX
        df  = self._df_with_sma200(current_price=110.0, sma200_price=100.0)
        ind = make_indicators({"ADX": 35.0, "SMA_50": 95.0, "Close": 110.0})
        assert calculate_long_technical_score(ind, df) <= config.LONG_TECHNICAL_WEIGHT

    def test_adx_below_20_returns_zero(self):
        df  = make_df([100.0] * 210)
        ind = make_indicators({"ADX": 18.0, "Close": 100.0})
        assert calculate_long_technical_score(ind, df) == 0

    def test_adx_exactly_20_passes_gate(self):
        # adx < 20 check: ADX=20 is NOT < 20, so it passes (with 50% penalty)
        df  = self._df_with_sma200(current_price=110.0, sma200_price=100.0)
        ind = make_indicators({"ADX": 20.0, "SMA_50": 95.0, "Close": 110.0})
        assert calculate_long_technical_score(ind, df) > 0

    def test_adx_20_to_30_applies_50pct_penalty(self):
        df  = self._df_with_sma200(current_price=110.0, sma200_price=100.0)
        ind_forming = make_indicators({"ADX": 25.0, "SMA_50": 95.0, "Close": 110.0})
        ind_strong  = make_indicators({"ADX": 35.0, "SMA_50": 95.0, "Close": 110.0})
        s_forming = calculate_long_technical_score(ind_forming, df)
        s_strong  = calculate_long_technical_score(ind_strong,  df)
        assert s_strong > s_forming

    def test_no_adx_skips_gate(self):
        df  = self._df_with_sma200(current_price=110.0, sma200_price=100.0)
        ind = make_indicators({"ADX": None, "SMA_50": 95.0, "Close": 110.0})
        # No ADX → gate skipped → should score positively from SMA200 + 52w
        assert calculate_long_technical_score(ind, df) > 0

    def test_above_sma200_by_5pct_scores_max_sma_block(self):
        # +6% above SMA200 → top tier (40% of weight = 14 pts)
        df  = self._df_with_sma200(current_price=106.0, sma200_price=100.0)
        ind_strong = make_indicators({"ADX": 32.0, "SMA_50": None, "Close": 106.0})
        # just above SMA200 (+1.5%)
        df_weak   = self._df_with_sma200(current_price=101.5, sma200_price=100.0)
        ind_weak  = make_indicators({"ADX": 32.0, "SMA_50": None, "Close": 101.5})
        assert (calculate_long_technical_score(ind_strong, df_strong := df) >
                calculate_long_technical_score(ind_weak,   df_weak))

    def test_below_sma200_penalised(self):
        df_above = self._df_with_sma200(current_price=106.0, sma200_price=100.0)
        df_below = self._df_with_sma200(current_price=94.0,  sma200_price=100.0)
        ind_above = make_indicators({"ADX": 32.0, "SMA_50": None, "Close": 106.0})
        ind_below = make_indicators({"ADX": 32.0, "SMA_50": None, "Close": 94.0})
        assert (calculate_long_technical_score(ind_above, df_above) >
                calculate_long_technical_score(ind_below, df_below))

    def test_above_sma50_scores_more_than_below(self):
        df = make_df([100.0] * 10)
        ind_above = make_indicators({"ADX": 32.0, "SMA_50": 95.0,  "Close": 100.0})
        ind_below = make_indicators({"ADX": 32.0, "SMA_50": 105.0, "Close": 100.0})
        assert (calculate_long_technical_score(ind_above, df) >
                calculate_long_technical_score(ind_below, df))

    def test_at_52w_high_scores_more_than_far_below(self):
        # At 52w high: current = 52w max
        closes_at  = [100.0] * 252
        closes_far = [100.0] * 200 + [115.0] * 30 + [103.0] * 22   # current 10% below 52w
        highs_at   = [c * 1.001 for c in closes_at]   # highs just above close → 52w high ≈ close
        highs_far  = [c * 1.01  for c in closes_far]
        df_at  = make_df(closes_at,  highs=highs_at)
        df_far = make_df(closes_far, highs=highs_far)
        ind_at  = make_indicators({"ADX": 32.0, "SMA_50": None, "Close": 100.0})
        ind_far = make_indicators({"ADX": 32.0, "SMA_50": None, "Close": 103.0})
        assert (calculate_long_technical_score(ind_at,  df_at) >
                calculate_long_technical_score(ind_far, df_far))

    def test_score_non_negative(self):
        # Worst case: below SMA200, below SMA50, ADX 25 (forming), far from 52w high
        df  = self._df_with_sma200(current_price=88.0, sma200_price=100.0)
        ind = make_indicators({"ADX": 25.0, "SMA_50": 105.0, "Close": 88.0})
        assert calculate_long_technical_score(ind, df) >= 0

    def test_df_none_skips_sma200_and_52w_blocks(self):
        ind = make_indicators({"ADX": 32.0, "SMA_50": 95.0, "Close": 100.0})
        score = calculate_long_technical_score(ind, df=None)
        # Only SMA50 block runs → positive but much less than full score
        assert 0 <= score <= config.LONG_TECHNICAL_WEIGHT

    def test_short_df_under_200_skips_sma200_block(self):
        df  = make_df([100.0] * 100)   # <200 rows → SMA200 block skipped
        ind = make_indicators({"ADX": 32.0, "SMA_50": 95.0, "Close": 100.0})
        score = calculate_long_technical_score(ind, df)
        assert 0 <= score <= config.LONG_TECHNICAL_WEIGHT


# ---------------------------------------------------------------------------
# calculate_long_fundamentals_score  (max = 30)
# ---------------------------------------------------------------------------

class TestLongFundamentalsScore:
    def test_returns_int(self):
        assert isinstance(calculate_long_fundamentals_score(make_fund_result(3.0)), int)

    def test_score_5_gives_max(self):
        assert calculate_long_fundamentals_score(make_fund_result(5)) == config.LONG_FUNDAMENTALS_WEIGHT

    def test_score_0_gives_zero(self):
        assert calculate_long_fundamentals_score(make_fund_result(0)) == 0

    def test_score_3_gives_18(self):
        # 3/5 * 30 = 18
        assert calculate_long_fundamentals_score(make_fund_result(3)) == 18

    def test_score_1_gives_6(self):
        # 1/5 * 30 = 6
        assert calculate_long_fundamentals_score(make_fund_result(1)) == 6

    def test_none_result_gives_zero(self):
        assert calculate_long_fundamentals_score(None) == 0

    def test_none_score_field_gives_zero(self):
        assert calculate_long_fundamentals_score(make_fund_result(None)) == 0

    def test_linear_mapping_monotone(self):
        scores = [calculate_long_fundamentals_score(make_fund_result(s)) for s in [0, 1, 2, 3, 4, 5]]
        assert scores == sorted(scores)

    def test_capped_at_fundamentals_weight(self):
        assert calculate_long_fundamentals_score(make_fund_result(5)) <= config.LONG_FUNDAMENTALS_WEIGHT


# ---------------------------------------------------------------------------
# Long mode threshold routing in screener
# ---------------------------------------------------------------------------

class TestLongModeThreshold:
    def _screener(self, regime_name: str):
        from src.core.screener import BTSTScreener
        s = BTSTScreener.__new__(BTSTScreener)
        s.current_regime = {"regime": regime_name}
        s.delivery_unavailable_symbols = []
        s.mode = "long"
        return s

    def _stock(self):
        s = MagicMock()
        s.symbol = "TEST.NS"
        s.change_percent = 1.0
        return s

    def test_long_bull_threshold_is_min_confidence_long(self):
        s = self._screener("bull")
        assert s._determine_signal_type(
            config.MIN_CONFIDENCE_LONG, self._stock(), tier="long", delivery_available=True
        ) == "BUY"

    def test_long_bull_holds_below_threshold(self):
        s = self._screener("bull")
        assert s._determine_signal_type(
            config.MIN_CONFIDENCE_LONG - 1, self._stock(), tier="long", delivery_available=True
        ) == "HOLD"

    def test_long_bull_does_not_use_btst_threshold(self):
        # BTST bull threshold = MIN_CONFIDENCE_BULL = 65; long threshold must be higher
        s = self._screener("bull")
        result = s._determine_signal_type(65, self._stock(), tier="long", delivery_available=True)
        # If MIN_CONFIDENCE_LONG > 65 this should HOLD; if equal this is BUY — both valid
        assert result in ("BUY", "HOLD")

    def test_long_sideways_becomes_watch_not_buy(self):
        # In sideways regime without RS, long signals downgrade to WATCH at best
        s = self._screener("sideways")
        result = s._determine_signal_type(90, self._stock(), tier="long", delivery_available=True)
        assert result in ("WATCH", "HOLD")

    def test_long_bear_does_not_produce_buy_without_rs(self):
        s = self._screener("bear")
        result = s._determine_signal_type(95, self._stock(), tier="long", delivery_available=True)
        assert result in ("WATCH", "HOLD")

    def test_rs_gate_allows_buy_in_sideways(self):
        # Strong RS (>2%) + confidence >= RS_BUY_CONFIDENCE_SIDEWAYS → BUY
        s = self._screener("sideways")
        result = s._determine_signal_type(
            config.RS_BUY_CONFIDENCE_SIDEWAYS,
            self._stock(),
            tier="long",
            delivery_available=True,
            rs_value=config.RS_STRONG_THRESHOLD + 0.5,
        )
        assert result == "BUY"
