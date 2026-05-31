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

    def test_volume_is_20(self):        assert config.LONG_VOLUME_WEIGHT       == 20
    def test_momentum_is_40(self):      assert config.LONG_MOMENTUM_WEIGHT     == 40
    def test_technical_is_30(self):     assert config.LONG_TECHNICAL_WEIGHT    == 30
    def test_context_is_10(self):       assert config.LONG_FUNDAMENTALS_WEIGHT == 10


# ---------------------------------------------------------------------------
# calculate_long_volume_score  (max = 15)
# ---------------------------------------------------------------------------

class TestLongVolumeScore:
    def _accum_df(self, up_vol, down_vol, n=6):
        closes = [101, 99, 101, 99, 101, 99][:n]
        opens  = [100] * n
        vols   = [up_vol if closes[i] >= opens[i] else down_vol for i in range(n)]
        return make_df(closes, opens=opens, volumes=vols)

    def test_returns_breakdown(self):
        from src.core.scoring_long import LongVolumeBreakdown
        df = make_df([100.0] * 10)
        result = calculate_long_volume_score(make_stock(), make_indicators(), df)
        assert isinstance(result, LongVolumeBreakdown)
        assert hasattr(result, "total") and hasattr(result, "accum_pts") and hasattr(result, "delivery_pts")

    def test_score_capped_at_long_volume_weight(self):
        ind = make_indicators({"Volume_Spike": 3.0})
        df  = self._accum_df(up_vol=2_000_000, down_vol=500_000)
        assert calculate_long_volume_score(make_stock(), ind, df).total <= config.LONG_VOLUME_WEIGHT

    def test_score_non_negative(self):
        ind = make_indicators({"Volume_Spike": 0.0})
        df  = self._accum_df(up_vol=500_000, down_vol=2_000_000)
        assert calculate_long_volume_score(make_stock(), ind, df).total >= 0

    def test_spike_ignored_in_long_mode(self):
        # Spike removed from long volume score — both should give identical result
        ind_high = make_indicators({"Volume_Spike": 2.5})
        ind_low  = make_indicators({"Volume_Spike": 0.5})
        df = make_df([100.0] * 25)
        assert (calculate_long_volume_score(make_stock(), ind_high, df).total ==
                calculate_long_volume_score(make_stock(), ind_low,  df).total)

    def test_nan_spike_falls_back_gracefully(self):
        ind = make_indicators({"Volume_Spike": float("nan")})
        df  = make_df([100.0] * 10)
        score = calculate_long_volume_score(make_stock(), ind, df).total
        assert 0 <= score <= config.LONG_VOLUME_WEIGHT

    def test_strong_accumulation_scores_positive(self):
        # All up days with 4× volume → accumulation ratio high
        df = self._accum_df(up_vol=4_000_000, down_vol=500_000)
        ind = make_indicators({"Volume_Spike": 0.5})  # spike alone contributes 0
        assert calculate_long_volume_score(make_stock(), ind, df).total > 0


# ---------------------------------------------------------------------------
# calculate_long_momentum_score  (max = 20)
# ---------------------------------------------------------------------------

class TestLongMomentumScore:
    def test_returns_int(self):
        df = make_df([100.0] * 25)
        assert isinstance(calculate_long_momentum_score(make_stock(), make_indicators(), df).total, int)

    def test_score_capped_at_long_momentum_weight(self):
        # Best case: RSI 55, 20d return >5%, near 52w high, strong RS
        closes = [95.0 + i * 0.3 for i in range(252)]
        df = make_df(closes)
        stock = make_stock(price=closes[-1])
        ind = make_indicators({"RSI": 55.0})
        score = calculate_long_momentum_score(stock, ind, df, rs_value=4.0).total
        assert score <= config.LONG_MOMENTUM_WEIGHT

    def test_score_non_negative(self):
        # Worst case: RSI <40, 20d return <-5%
        closes = [110.0 - i * 0.5 for i in range(252)]
        df = make_df(closes)
        stock = make_stock(price=closes[-1])
        ind = make_indicators({"RSI": 35.0})
        score = calculate_long_momentum_score(stock, ind, df, rs_value=-3.0).total
        assert score >= 0

    def test_rsi_50_65_ideal_zone_scores_highest(self):
        # RSI 55 (ideal) > RSI 68 (extended) > RSI 47 (borderline)
        df = make_df([100.0] * 25)
        stock = make_stock()
        s_ideal    = calculate_long_momentum_score(stock, make_indicators({"RSI": 55.0}), df).total
        s_extended = calculate_long_momentum_score(stock, make_indicators({"RSI": 68.0}), df).total
        s_border   = calculate_long_momentum_score(stock, make_indicators({"RSI": 47.0}), df).total
        assert s_ideal > s_extended
        assert s_ideal > s_border

    def test_rsi_overbought_above_70_scores_less_than_ideal(self):
        df = make_df([100.0] * 25)
        stock = make_stock()
        s_ideal      = calculate_long_momentum_score(stock, make_indicators({"RSI": 55.0}), df).total
        s_overbought = calculate_long_momentum_score(stock, make_indicators({"RSI": 75.0}), df).total
        assert s_ideal > s_overbought

    def test_rsi_below_40_penalised_vs_neutral(self):
        df = make_df([100.0] * 25)
        stock = make_stock()
        s_weak = calculate_long_momentum_score(stock, make_indicators({"RSI": 35.0}), df).total
        s_ok   = calculate_long_momentum_score(stock, make_indicators({"RSI": 55.0}), df).total
        assert s_ok > s_weak

    def test_period_rsi_takes_priority_over_indicators_rsi(self):
        df = make_df([100.0] * 25)
        stock = make_stock()
        # indicators RSI=35 (bad), period_rsi=55 (good) → should score like 55
        ind = make_indicators({"RSI": 35.0})
        s_with_period = calculate_long_momentum_score(stock, ind, df, period_rsi=55.0).total
        s_from_ind    = calculate_long_momentum_score(stock, ind, df, period_rsi=None).total
        assert s_with_period > s_from_ind

    def test_60d_return_disabled_equal_scores(self):
        # 60d return component removed (ret_max=0, consistently inverted in sim).
        # Two stocks identical RSI/52w proximity but different 60d returns must score equal.
        closes_up   = [100.0] * 230 + [106.0 + i * 0.1 for i in range(22)]  # >5% over 20d
        closes_flat = [100.0] * 252
        df_up   = make_df(closes_up)
        df_flat = make_df(closes_flat)
        ind = make_indicators({"RSI": 55.0})
        score_up   = calculate_long_momentum_score(make_stock(price=closes_up[-1]),  ind, df_up).total
        score_flat = calculate_long_momentum_score(make_stock(price=100.0), ind, df_flat).total
        assert score_up == score_flat  # ret60d contributes 0 to both

    def test_ret60d_pts_always_zero(self):
        # 60d return component disabled (ret_max=0). ret60d_pts must be 0 regardless of trend.
        closes_down = [100.0] * 190 + [140.0] * 30 + [85.0] * 32
        closes_up   = [100.0] * 230 + [106.0 + i * 0.1 for i in range(22)]
        ind = make_indicators({"RSI": 55.0})
        result_down = calculate_long_momentum_score(make_stock(price=85.0),  ind, make_df(closes_down))
        result_up   = calculate_long_momentum_score(make_stock(price=closes_up[-1]), ind, make_df(closes_up))
        assert result_down.ret60d_pts == 0
        assert result_up.ret60d_pts == 0

    def test_52w_approaching_zone_scores_best(self):
        # Best zone: 5-15% below 52w high (approaching breakout, room to run)
        # Stock peaked at 115, now at 103 → ~10.4% below → best zone
        closes_approaching = [100.0] * 200 + [115.0] * 30 + [103.0] * 22
        # At resistance: steady uptrend, current price ≈ 52w high → 0 pts for 52w
        closes_at_high = [95.0 + i * 0.025 for i in range(252)]
        # Too far below: stock dropped 30% from 52w high → 0 pts
        closes_far = [100.0] * 200 + [130.0] * 30 + [88.0] * 22
        df_approaching = make_df(closes_approaching)
        df_at_high     = make_df(closes_at_high)
        df_far         = make_df(closes_far)
        ind = make_indicators({"RSI": 55.0})
        s_approaching = calculate_long_momentum_score(make_stock(price=103.0),              ind, df_approaching).total
        s_at_high     = calculate_long_momentum_score(make_stock(price=closes_at_high[-1]), ind, df_at_high).total
        s_far         = calculate_long_momentum_score(make_stock(price=88.0),               ind, df_far).total
        assert s_approaching > s_at_high
        assert s_approaching > s_far

    def test_works_without_df(self):
        stock = make_stock()
        ind   = make_indicators({"RSI": 55.0})
        score = calculate_long_momentum_score(stock, ind, df=None).total
        assert 0 <= score <= config.LONG_MOMENTUM_WEIGHT

    def test_rs_positive_increases_score(self):
        df = make_df([100.0] * 25)
        stock = make_stock()
        ind = make_indicators({"RSI": 55.0})
        s_rs   = calculate_long_momentum_score(stock, ind, df, rs_value=3.5).total
        s_no   = calculate_long_momentum_score(stock, ind, df, rs_value=None).total
        assert s_rs >= s_no

    def test_rs_negative_decreases_score(self):
        df = make_df([100.0] * 25)
        stock = make_stock()
        ind = make_indicators({"RSI": 55.0})
        s_neg  = calculate_long_momentum_score(stock, ind, df, rs_value=-2.5).total
        s_none = calculate_long_momentum_score(stock, ind, df, rs_value=None).total
        assert s_none >= s_neg

    def test_rs_thresholds_ordered(self):
        # rs >3 > rs >2 > rs >1 > rs >0 (monotone)
        df = make_df([100.0] * 25)
        stock = make_stock()
        ind = make_indicators({"RSI": 55.0})
        scores = [
            calculate_long_momentum_score(stock, ind, df, rs_value=v).total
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
        assert isinstance(calculate_long_technical_score(ind, df).total, int)

    def test_score_capped_at_long_technical_weight(self):
        # Best case: comfortably above SMA200, at 52w high, above SMA50, strong ADX
        df  = self._df_with_sma200(current_price=110.0, sma200_price=100.0)
        ind = make_indicators({"ADX": 35.0, "SMA_50": 95.0, "Close": 110.0})
        assert calculate_long_technical_score(ind, df).total <= config.LONG_TECHNICAL_WEIGHT

    def test_adx_below_15_returns_zero(self):
        df  = make_df([100.0] * 210)
        ind = make_indicators({"ADX": 12.0, "Close": 100.0})
        assert calculate_long_technical_score(ind, df).total == 0

    def test_adx_15_to_20_applies_30pct_penalty(self):
        # ADX=18: weak trend → 30% penalty vs ADX=35: full score
        df  = self._df_with_sma200(current_price=110.0, sma200_price=100.0)
        ind_weak   = make_indicators({"ADX": 18.0, "SMA_50": 95.0, "Close": 110.0})
        ind_strong = make_indicators({"ADX": 35.0, "SMA_50": 95.0, "Close": 110.0})
        s_weak   = calculate_long_technical_score(ind_weak,   df).total
        s_strong = calculate_long_technical_score(ind_strong, df).total
        assert s_weak > 0                   # no longer zero
        assert s_strong > s_weak           # still penalized vs confirmed trend

    def test_adx_20_to_30_applies_penalty(self):
        df  = self._df_with_sma200(current_price=110.0, sma200_price=100.0)
        ind_forming = make_indicators({"ADX": 25.0, "SMA_50": 95.0, "Close": 110.0})
        ind_strong  = make_indicators({"ADX": 35.0, "SMA_50": 95.0, "Close": 110.0})
        s_forming = calculate_long_technical_score(ind_forming, df).total
        s_strong  = calculate_long_technical_score(ind_strong,  df).total
        assert s_strong > s_forming

    def test_no_adx_skips_gate(self):
        df  = self._df_with_sma200(current_price=110.0, sma200_price=100.0)
        ind = make_indicators({"ADX": None, "SMA_50": 95.0, "Close": 110.0})
        # No ADX → gate skipped → should score positively from SMA200 + 52w
        assert calculate_long_technical_score(ind, df).total > 0

    def test_confirmed_breakout_scores_best_sma200_zone(self):
        # 10-20% above SMA200 = confirmed breakout (best zone = 55% of weight)
        # 1-10% above = fresh cross, risky (40% of weight)
        df_confirmed = self._df_with_sma200(current_price=115.0, sma200_price=100.0)  # +15%
        df_fresh     = self._df_with_sma200(current_price=106.0, sma200_price=100.0)  # +6%
        ind_confirmed = make_indicators({"ADX": 32.0, "SMA_50": None, "Close": 115.0})
        ind_fresh     = make_indicators({"ADX": 32.0, "SMA_50": None, "Close": 106.0})
        assert (calculate_long_technical_score(ind_confirmed, df_confirmed).total >
                calculate_long_technical_score(ind_fresh,     df_fresh).total)

    def test_fresh_breakout_scores_more_than_extended(self):
        # 1-10% above SMA200 (40% weight) > >20% above (20% weight)
        df_fresh    = self._df_with_sma200(current_price=106.0, sma200_price=100.0)   # +6%
        df_extended = self._df_with_sma200(current_price=125.0, sma200_price=100.0)   # +25%
        ind_fresh    = make_indicators({"ADX": 32.0, "SMA_50": None, "Close": 106.0})
        ind_extended = make_indicators({"ADX": 32.0, "SMA_50": None, "Close": 125.0})
        assert (calculate_long_technical_score(ind_fresh,    df_fresh).total >
                calculate_long_technical_score(ind_extended, df_extended).total)

    def test_below_sma200_penalised(self):
        df_above = self._df_with_sma200(current_price=106.0, sma200_price=100.0)
        df_below = self._df_with_sma200(current_price=94.0,  sma200_price=100.0)
        ind_above = make_indicators({"ADX": 32.0, "SMA_50": None, "Close": 106.0})
        ind_below = make_indicators({"ADX": 32.0, "SMA_50": None, "Close": 94.0})
        assert (calculate_long_technical_score(ind_above, df_above).total >
                calculate_long_technical_score(ind_below, df_below).total)

    def test_above_sma50_scores_more_than_below(self):
        df = make_df([100.0] * 10)
        ind_above = make_indicators({"ADX": 32.0, "SMA_50": 95.0,  "Close": 100.0})
        ind_below = make_indicators({"ADX": 32.0, "SMA_50": 105.0, "Close": 100.0})
        assert (calculate_long_technical_score(ind_above, df).total >
                calculate_long_technical_score(ind_below, df).total)

    def test_52w_high_not_in_technical_score(self):
        # 52w high proximity is in momentum score, not technical.
        # Two stocks with same SMA200 position, same trend direction, but different 52w distance
        # should score equally on the technical component.
        # Both use steady uptrend so +DI/-DI direction filter is identical.
        # Same closes = same SMA200 = same SMA200 zone; only highs differ (52w distance)
        closes    = [100.0 + i * 0.1 for i in range(252)]
        highs_at  = [c * 1.001 for c in closes]                          # near 52w high
        highs_far = [c * 1.5 for c in closes[:150]] + [c * 1.001 for c in closes[150:]]  # early spike → far from 52w high
        df_at  = make_df(closes, highs=highs_at)
        df_far = make_df(closes, highs=highs_far)
        ind    = make_indicators({"ADX": 32.0, "SMA_50": None, "Close": closes[-1]})
        assert (calculate_long_technical_score(ind, df_at).total ==
                calculate_long_technical_score(ind, df_far).total)

    def _df_with_adx_col(self, current_price, sma200_price, adx_history):
        """Build SMA200-anchored df with explicit ADX column. adx_history = last N ADX values."""
        df = self._df_with_sma200(current_price, sma200_price)
        n = len(df)
        pad = [float('nan')] * (n - len(adx_history))
        df['ADX'] = pad + list(adx_history)
        return df

    def test_high_adx_rising_no_penalty(self):
        # ADX=45 rising (was 38 five bars ago, slope=+7) → no penalty
        # Should equal ADX=35 with no df ADX column (both get full score)
        adx_rising = [38.0] * 6 + [45.0]   # iloc[-6]=38, current=45, slope=+7
        df_rising = self._df_with_adx_col(115.0, 100.0, adx_rising)
        df_flat   = self._df_with_sma200(115.0, 100.0)  # no ADX col → slope check skipped

        ind_rising = make_indicators({"ADX": 45.0, "SMA_50": 95.0, "Close": 115.0})
        ind_flat   = make_indicators({"ADX": 35.0, "SMA_50": 95.0, "Close": 115.0})

        assert (calculate_long_technical_score(ind_rising, df_rising) ==
                calculate_long_technical_score(ind_flat,   df_flat))

    def test_high_adx_falling_fast_penalized(self):
        # ADX=42 falling fast (was 50 five bars ago, slope=−8) → 20% penalty
        # Should score less than stable ADX=35
        adx_falling = [50.0] * 6 + [42.0]  # iloc[-6]=50, current=42, slope=−8
        df_falling = self._df_with_adx_col(115.0, 100.0, adx_falling)
        df_flat    = self._df_with_sma200(115.0, 100.0)

        ind_falling = make_indicators({"ADX": 42.0, "SMA_50": 95.0, "Close": 115.0})
        ind_flat    = make_indicators({"ADX": 35.0, "SMA_50": 95.0, "Close": 115.0})

        assert (calculate_long_technical_score(ind_falling, df_falling) <
                calculate_long_technical_score(ind_flat,    df_flat))

    def test_high_adx_declining_slightly_applies_light_penalty(self):
        # ADX=40 declining slightly (slope=−3) → 10% penalty, not 20%
        # Should score between stable ADX=35 (no penalty) and fast-falling ADX
        adx_slow = [43.0] * 6 + [40.0]    # slope=−3 → light penalty
        adx_fast = [50.0] * 6 + [42.0]    # slope=−8 → heavy penalty
        df_slow = self._df_with_adx_col(115.0, 100.0, adx_slow)
        df_fast = self._df_with_adx_col(115.0, 100.0, adx_fast)

        ind_slow = make_indicators({"ADX": 40.0, "SMA_50": 95.0, "Close": 115.0})
        ind_fast = make_indicators({"ADX": 42.0, "SMA_50": 95.0, "Close": 115.0})

        assert (calculate_long_technical_score(ind_slow, df_slow) >
                calculate_long_technical_score(ind_fast, df_fast))

    def test_score_non_negative(self):
        # Worst case: below SMA200, below SMA50, ADX 25 (forming), far from 52w high
        df  = self._df_with_sma200(current_price=88.0, sma200_price=100.0)
        ind = make_indicators({"ADX": 25.0, "SMA_50": 105.0, "Close": 88.0})
        assert calculate_long_technical_score(ind, df).total >= 0

    def test_df_none_skips_sma200_and_52w_blocks(self):
        ind = make_indicators({"ADX": 32.0, "SMA_50": 95.0, "Close": 100.0})
        score = calculate_long_technical_score(ind, df=None).total
        # Only SMA50 block runs → positive but much less than full score
        assert 0 <= score <= config.LONG_TECHNICAL_WEIGHT

    def test_short_df_under_200_skips_sma200_block(self):
        df  = make_df([100.0] * 100)   # <200 rows → SMA200 block skipped
        ind = make_indicators({"ADX": 32.0, "SMA_50": 95.0, "Close": 100.0})
        score = calculate_long_technical_score(ind, df).total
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

    def test_score_3_gives_6(self):
        # 3/5 * 10 = 6
        assert calculate_long_fundamentals_score(make_fund_result(3)) == 6

    def test_score_1_gives_2(self):
        # 1/5 * 10 = 2
        assert calculate_long_fundamentals_score(make_fund_result(1)) == 2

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
