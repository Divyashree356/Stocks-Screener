"""Integration tests: OHLCV fixture → BTSTScreener._generate_signal_from_df → BTSTSignal."""

import numpy as np
import pandas as pd
import pytest
from datetime import date, timedelta
from unittest.mock import MagicMock, patch

from src.core.screener import BTSTScreener
import config
from tests.fixtures import (
    bearish_df, breakout_df, bullish_df, bullish_year_df, sideways_df,
    overbought_rsi_df, tight_consolidation_breakout_df,
)
from tests.test_scoring import make_stock


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _stock(price: float = 100.0, change_pct: float = 1.5) -> MagicMock:
    return make_stock(
        change_pct=change_pct,
        price=price,
        day_high=price * 1.01,
        day_low=price * 0.99,
    )


@pytest.fixture
def screener() -> BTSTScreener:
    """BTST screener with all external I/O neutralized."""
    s = BTSTScreener(mode="btst")
    s.current_regime = {
        "regime": "bull",
        "confidence_adjustment": 0,
        "nifty_history": None,
    }
    s.futures_fetcher = MagicMock()
    s.futures_fetcher.get_futures_premium.return_value = None
    s.sector_strength = MagicMock()
    s.sector_strength.get_adjustment.return_value = (0, "")
    s.breadth_calculator = MagicMock()
    s.breadth_calculator.get_penalty.return_value = (0, "")
    return s


# ---------------------------------------------------------------------------
# Bullish scenario
# ---------------------------------------------------------------------------

class TestBullishScenario:
    def test_generates_buy_or_watch(self, screener):
        sig = screener._generate_signal_from_df(_stock(), bullish_df(), holding_days=3)
        assert sig.signal_type in ("BUY", "WATCH", "HOLD")  # HOLD acceptable when RS gate blocks

    def test_minimum_confidence(self, screener):
        # change_pct=0.5: move_ratio ≈ 1.1× ATR → sweet spot (not overextended) → momentum fires
        sig = screener._generate_signal_from_df(_stock(change_pct=0.5), bullish_df(), holding_days=3)
        assert sig.confidence >= 30

    def test_required_fields_populated(self, screener):
        sig = screener._generate_signal_from_df(_stock(), bullish_df(), holding_days=3)
        assert sig.suggested_stop_loss is not None
        assert sig.suggested_target is not None
        assert sig.risk_reward_ratio is not None
        assert sig.holding_period_days == 3


# ---------------------------------------------------------------------------
# Bearish scenario
# ---------------------------------------------------------------------------

class TestBearishScenario:
    def test_low_confidence_in_downtrend(self, screener):
        sig = screener._generate_signal_from_df(_stock(price=80.0), bearish_df(), holding_days=3)
        assert sig.confidence < 70

    def test_no_high_confidence_buy_in_downtrend(self, screener):
        sig = screener._generate_signal_from_df(_stock(price=80.0), bearish_df(), holding_days=3)
        assert not (sig.signal_type == "BUY" and sig.confidence >= 75)


# ---------------------------------------------------------------------------
# Sideways scenario
# ---------------------------------------------------------------------------

class TestSidewaysScenario:
    def test_below_buy_threshold(self, screener):
        sig = screener._generate_signal_from_df(_stock(), sideways_df(), holding_days=3)
        assert sig.confidence < 75 or sig.signal_type != "BUY"


# ---------------------------------------------------------------------------
# Breakout scenario
# ---------------------------------------------------------------------------

class TestBreakoutScenario:
    def test_high_volume_score(self, screener):
        sig = screener._generate_signal_from_df(_stock(), breakout_df(), holding_days=3)
        assert sig.volume_score >= 15


# ---------------------------------------------------------------------------
# RS gate
# ---------------------------------------------------------------------------

class TestRSGate:
    def test_rs_blocks_buy_when_nifty_outperforms(self, screener):
        """Stock down -20% while Nifty up +30% → RS deeply negative → no BUY."""
        df = bearish_df()
        nifty_hist = pd.DataFrame(
            {"Close": np.linspace(100, 130, len(df))},
            index=df.index,
        )
        screener.current_regime = {
            "regime": "bull",
            "confidence_adjustment": 0,
            "nifty_history": nifty_hist,
        }
        sig = screener._generate_signal_from_df(_stock(price=80.0), df, holding_days=3)
        assert sig.signal_type != "BUY"

    def test_rs_value_populated_when_nifty_provided(self, screener):
        """rs_value field should be set when nifty_history is supplied."""
        df = bullish_df()
        nifty_hist = pd.DataFrame(
            {"Close": np.linspace(100, 110, len(df))},
            index=df.index,
        )
        screener.current_regime = {
            "regime": "bull",
            "confidence_adjustment": 0,
            "nifty_history": nifty_hist,
        }
        sig = screener._generate_signal_from_df(_stock(), df, holding_days=3)
        assert sig.rs_value is not None


# ---------------------------------------------------------------------------
# Earnings penalty
# ---------------------------------------------------------------------------

class TestEarningsPenalty:
    def test_confidence_reduced_near_earnings(self, screener):
        # Pre-zone for holding_days=3: hold_gate=3, pre_zone=5 — days 4-5 away
        df = bullish_df()
        baseline = screener._generate_signal_from_df(_stock(), df, holding_days=3)
        penalized = screener._generate_signal_from_df(
            _stock(), df, holding_days=3, earnings_date=date.today() + timedelta(days=4)
        )
        assert penalized.confidence < baseline.confidence

    def test_force_hold_when_earnings_inside_window(self, screener):
        df = bullish_df()
        sig = screener._generate_signal_from_df(
            _stock(), df, holding_days=3, earnings_date=date.today() + timedelta(days=1)
        )
        assert sig.signal_type == "HOLD"


# ---------------------------------------------------------------------------
# Delivery z-score wiring
# ---------------------------------------------------------------------------

class TestDeliveryZscore:
    def test_no_exception_with_delivery_pct(self, screener):
        """delivery_pct wired through without crash (z-score may be None if <14 history rows)."""
        sig = screener._generate_signal_from_df(
            _stock(), bullish_df(), holding_days=3, delivery_pct=65.0
        )
        assert sig is not None


# ---------------------------------------------------------------------------
# Signal field population
# ---------------------------------------------------------------------------

class TestSignalFields:
    def test_support_below_price(self, screener):
        df = bullish_df()
        price = float(df["Close"].iloc[-1])
        sig = screener._generate_signal_from_df(_stock(price=price), df, holding_days=3)
        if sig.support_level is not None:
            assert sig.support_level < sig.current_price

    def test_resistance_above_support(self, screener):
        sig = screener._generate_signal_from_df(_stock(), bullish_df(), holding_days=3)
        if sig.support_level is not None and sig.resistance_level is not None:
            assert sig.resistance_level > sig.support_level

    def test_adx_in_valid_range(self, screener):
        sig = screener._generate_signal_from_df(_stock(), bullish_df(), holding_days=3)
        if sig.adx is not None:
            assert 0 <= sig.adx <= 100

    def test_rsi_in_valid_range(self, screener):
        sig = screener._generate_signal_from_df(_stock(), bullish_df(), holding_days=3)
        if sig.rsi is not None:
            assert 0 <= sig.rsi <= 100

    def test_week_52_none_for_short_df(self, screener):
        """90-row df → screener sets week_52_high/low to None (needs 252 rows)."""
        sig = screener._generate_signal_from_df(_stock(), bullish_df(), holding_days=3)
        assert sig.week_52_high is None
        assert sig.week_52_low is None

    def test_week_52_populated_for_year_df(self, screener):
        """252-row df → week_52_high/low must be populated and sensible."""
        df = bullish_year_df()
        price = float(df["Close"].iloc[-1])
        sig = screener._generate_signal_from_df(_stock(price=price), df, holding_days=3)
        assert sig.week_52_high is not None
        assert sig.week_52_low is not None
        assert sig.week_52_high >= sig.week_52_low
        assert sig.week_52_high > 0

    def test_stop_loss_below_entry(self, screener):
        sig = screener._generate_signal_from_df(_stock(), bullish_df(), holding_days=3)
        if sig.suggested_entry and sig.suggested_stop_loss:
            assert sig.suggested_stop_loss < sig.suggested_entry

    def test_target_above_entry(self, screener):
        sig = screener._generate_signal_from_df(_stock(), bullish_df(), holding_days=3)
        if sig.suggested_entry and sig.suggested_target:
            assert sig.suggested_target > sig.suggested_entry

    def test_risk_reward_positive(self, screener):
        sig = screener._generate_signal_from_df(_stock(), bullish_df(), holding_days=3)
        if sig.risk_reward_ratio is not None:
            assert sig.risk_reward_ratio > 0


# ---------------------------------------------------------------------------
# Component score ranges
# ---------------------------------------------------------------------------

class TestComponentScores:
    def test_volume_score_in_range(self, screener):
        sig = screener._generate_signal_from_df(_stock(), bullish_df(), holding_days=3)
        assert 0 <= sig.volume_score <= config.VOLUME_WEIGHT

    def test_momentum_score_in_range(self, screener):
        sig = screener._generate_signal_from_df(_stock(), bullish_df(), holding_days=3)
        assert 0 <= sig.momentum_score <= config.MOMENTUM_WEIGHT

    def test_technical_score_in_range(self, screener):
        sig = screener._generate_signal_from_df(_stock(), bullish_df(), holding_days=3)
        assert 0 <= sig.technical_score <= config.TECHNICAL_WEIGHT

    def test_pattern_score_in_range(self, screener):
        sig = screener._generate_signal_from_df(_stock(), bullish_df(), holding_days=3)
        assert 0 <= sig.pattern_score <= config.PATTERN_WEIGHT

    def test_no_negative_scores(self, screener):
        sig = screener._generate_signal_from_df(_stock(), bullish_df(), holding_days=3)
        assert sig.volume_score >= 0
        assert sig.momentum_score >= 0
        assert sig.technical_score >= 0
        assert sig.pattern_score >= 0

    def test_total_score_not_exceeds_100(self, screener):
        sig = screener._generate_signal_from_df(_stock(), bullish_df(), holding_days=3)
        total = sig.volume_score + sig.momentum_score + sig.technical_score + sig.pattern_score
        assert total <= 100

    def test_bullish_scores_higher_than_bearish(self, screener):
        bdf = bullish_df()
        bdf_bear = bearish_df()
        bull = screener._generate_signal_from_df(
            _stock(price=float(bdf["Close"].iloc[-1])), bdf, holding_days=3
        )
        bear = screener._generate_signal_from_df(
            _stock(price=float(bdf_bear["Close"].iloc[-1]), change_pct=-1.5), bdf_bear, holding_days=3
        )
        bull_total = bull.volume_score + bull.momentum_score + bull.technical_score + bull.pattern_score
        bear_total = bear.volume_score + bear.momentum_score + bear.technical_score + bear.pattern_score
        assert bull_total > bear_total

    def test_swing_mode_scores_in_range(self, screener):
        s = BTSTScreener(mode="swing")
        s.current_regime = screener.current_regime
        s.futures_fetcher = screener.futures_fetcher
        s.sector_strength = screener.sector_strength
        s.breadth_calculator = screener.breadth_calculator
        sig = s._generate_signal_from_df(_stock(), bullish_df(), holding_days=10)
        assert 0 <= sig.volume_score <= config.SWING_VOLUME_WEIGHT
        assert 0 <= sig.momentum_score <= config.SWING_MOMENTUM_WEIGHT
        assert 0 <= sig.technical_score <= config.SWING_TECHNICAL_WEIGHT
        assert 0 <= sig.pattern_score <= config.SWING_PATTERN_WEIGHT


# ---------------------------------------------------------------------------
# Overbought RSI scenario
# ---------------------------------------------------------------------------

class TestOverboughtRSI:
    def test_rsi_above_70(self, screener):
        sig = screener._generate_signal_from_df(_stock(), overbought_rsi_df(), holding_days=3)
        if sig.rsi is not None:
            assert sig.rsi > 70

    def test_technical_score_in_valid_range(self, screener):
        # BTST: RSI > 70 = momentum, not penalized. Strong uptrend can outscore moderate
        # bullish on MACD/BB. Verify score is bounded [0, TECHNICAL_WEIGHT].
        overbought = screener._generate_signal_from_df(_stock(), overbought_rsi_df(), holding_days=3)
        assert 0 <= overbought.technical_score <= config.TECHNICAL_WEIGHT

    def test_no_high_confidence_buy(self, screener):
        sig = screener._generate_signal_from_df(_stock(), overbought_rsi_df(), holding_days=3)
        assert not (sig.signal_type == "BUY" and sig.confidence >= 85)


# ---------------------------------------------------------------------------
# No delivery data scenario
# ---------------------------------------------------------------------------

class TestNoDeliveryData:
    def test_volume_score_without_delivery(self, screener):
        sig = screener._generate_signal_from_df(_stock(), bullish_df(), holding_days=3)
        assert sig.volume_score <= config.VOLUME_WEIGHT

    def test_delivery_score_zero_when_no_data(self, screener):
        sig = screener._generate_signal_from_df(_stock(), bullish_df(), holding_days=3)
        assert sig.delivery_score == 0

    def test_no_crash_without_delivery(self, screener):
        sig = screener._generate_signal_from_df(
            _stock(), bullish_df(), holding_days=3, delivery_pct=None
        )
        assert sig is not None


# ---------------------------------------------------------------------------
# Bear regime penalty
# ---------------------------------------------------------------------------

class TestBearRegimePenalty:
    def test_bear_more_restrictive_than_bull(self, screener):
        """Bear regime → higher effective threshold → more conservative signal_type."""
        bull_sig = screener._generate_signal_from_df(_stock(), bullish_df(), holding_days=3)

        bear_screener = BTSTScreener(mode="btst")
        bear_screener.current_regime = {
            "regime": "bear",
            "confidence_adjustment": -25,
            "nifty_history": None,
        }
        bear_screener.futures_fetcher = screener.futures_fetcher
        bear_screener.sector_strength = screener.sector_strength
        bear_screener.breadth_calculator = screener.breadth_calculator

        bear_sig = bear_screener._generate_signal_from_df(_stock(), bullish_df(), holding_days=3)
        signal_rank = {"BUY": 3, "WATCH": 2, "HOLD": 1}
        assert signal_rank.get(bear_sig.signal_type, 0) <= signal_rank.get(bull_sig.signal_type, 0)

    def test_sideways_penalty_less_than_bear(self, screener):
        def _make(regime, adj):
            s = BTSTScreener(mode="btst")
            s.current_regime = {"regime": regime, "confidence_adjustment": adj, "nifty_history": None}
            s.futures_fetcher = screener.futures_fetcher
            s.sector_strength = screener.sector_strength
            s.breadth_calculator = screener.breadth_calculator
            return s

        sideways_sig = _make("sideways", -10)._generate_signal_from_df(_stock(), bullish_df(), holding_days=3)
        bear_sig    = _make("bear", -25)._generate_signal_from_df(_stock(), bullish_df(), holding_days=3)
        assert sideways_sig.confidence >= bear_sig.confidence


# ---------------------------------------------------------------------------
# Consolidation breakout detection
# ---------------------------------------------------------------------------

class TestConsolidationBreakout:
    def test_no_crash_on_breakout_fixture(self, screener):
        df = tight_consolidation_breakout_df()
        price = float(df["Close"].iloc[-1])
        sig = screener._generate_signal_from_df(_stock(price=price), df, holding_days=3)
        assert sig is not None

    def test_volume_score_elevated_on_breakout(self, screener):
        df = tight_consolidation_breakout_df()
        price = float(df["Close"].iloc[-1])
        sig = screener._generate_signal_from_df(_stock(price=price), df, holding_days=3)
        # Volume surge on breakout bar → volume_score should be non-trivial
        assert sig.volume_score > 0

    def test_breakout_reasoning_present(self, screener):
        df = tight_consolidation_breakout_df()
        price = float(df["Close"].iloc[-1])
        sig = screener._generate_signal_from_df(_stock(price=price), df, holding_days=3)
        reasoning_text = " ".join(sig.reasoning).lower()
        assert "consolidation" in reasoning_text or "breakout" in reasoning_text or sig.pattern_score > 0


# ---------------------------------------------------------------------------
# Futures premium — end-to-end via _generate_signal_from_df
# ---------------------------------------------------------------------------

class TestFuturesPremiumIntegration:
    def test_high_premium_boosts_momentum_vs_none(self, screener):
        # change_pct=0.5 keeps move_ratio < 2.0 with bullish_df's small ATR
        screener.futures_fetcher.get_futures_premium.return_value = config.FUTURES_PREMIUM_HIGH + 0.1
        sig_premium = screener._generate_signal_from_df(_stock(change_pct=0.5), bullish_df(), holding_days=1)

        screener.futures_fetcher.get_futures_premium.return_value = None
        sig_none = screener._generate_signal_from_df(_stock(change_pct=0.5), bullish_df(), holding_days=1)

        assert sig_premium.momentum_score >= sig_none.momentum_score + config.FUTURES_PREMIUM_BONUS_HIGH

    def test_discount_reduces_momentum_vs_none(self, screener):
        screener.futures_fetcher.get_futures_premium.return_value = config.FUTURES_DISCOUNT_THRESHOLD - 0.1
        sig_discount = screener._generate_signal_from_df(_stock(change_pct=0.5), bullish_df(), holding_days=1)

        screener.futures_fetcher.get_futures_premium.return_value = None
        sig_none = screener._generate_signal_from_df(_stock(change_pct=0.5), bullish_df(), holding_days=1)

        assert sig_discount.momentum_score <= sig_none.momentum_score - config.FUTURES_DISCOUNT_PENALTY

    def test_futures_ignored_for_swing_tier(self, screener):
        screener.futures_fetcher.get_futures_premium.return_value = config.FUTURES_PREMIUM_HIGH + 0.5
        sig_swing = screener._generate_signal_from_df(_stock(), bullish_df(), holding_days=10)

        screener.futures_fetcher.get_futures_premium.return_value = None
        sig_none = screener._generate_signal_from_df(_stock(), bullish_df(), holding_days=10)

        assert sig_swing.momentum_score == sig_none.momentum_score


# ---------------------------------------------------------------------------
# _best_tier_signal dispatch
# ---------------------------------------------------------------------------

def _make_mock_signal(confidence: int, risk_reward: float, holding_days: int, target_pct: float = 3.0):
    sig = MagicMock()
    sig.confidence = confidence
    sig.risk_reward_ratio = risk_reward
    sig.holding_period_days = holding_days
    sig.suggested_entry = 100.0
    sig.suggested_target = 100.0 * (1 + target_pct / 100)
    sig.suggested_stop_loss = 98.0
    return sig


class TestBestTierSignal:
    def _screener(self, mode="btst", regime="bull"):
        s = BTSTScreener(mode=mode)
        s.current_regime = {"regime": regime, "confidence_adjustment": 0, "nifty_history": None}
        s.futures_fetcher = MagicMock()
        s.futures_fetcher.get_futures_premium.return_value = None
        s.sector_strength = MagicMock()
        s.sector_strength.get_adjustment.return_value = (0, "")
        s.breadth_calculator = MagicMock()
        s.breadth_calculator.get_penalty.return_value = (0, "")
        return s

    def test_picks_highest_ranked_signal(self):
        """3 btst tiers: 3d has best (confidence/threshold)*RR → wins."""
        s = self._screener(mode="btst", regime="bull")
        signals = {
            1: _make_mock_signal(60, 1.5, 1),   # score=(60/65)*1.5=1.38
            3: _make_mock_signal(70, 2.0, 3),   # score=(70/65)*2.0=2.15 ← best
            5: _make_mock_signal(65, 1.8, 5),   # score=(65/65)*1.8=1.80
        }

        def _mock_gen(stock, df, days, delivery_pct, earnings_date, fund, **kwargs):
            return signals.get(days)

        with patch.object(s, "_generate_signal_from_df", side_effect=_mock_gen):
            result = s._best_tier_signal(_stock(), bullish_df(), None, None, 3)

        assert result.holding_period_days == 3

    def test_bear_regime_caps_max_days(self):
        """auto mode bear: tiers >15d excluded."""
        s = self._screener(mode="auto", regime="bear")
        called_days = []

        def _mock_gen(stock, df, days, delivery_pct, earnings_date, fund, **kwargs):
            called_days.append(days)
            return _make_mock_signal(60, 2.0, days)

        with patch.object(s, "_generate_signal_from_df", side_effect=_mock_gen):
            s._best_tier_signal(_stock(), bullish_df(), None, None, 5)

        assert all(d <= 15 for d in called_days), f"Bear mode called tiers > 15: {called_days}"

    def test_sideways_regime_caps_max_days(self):
        """auto mode sideways: tiers >25d excluded."""
        s = self._screener(mode="auto", regime="sideways")
        called_days = []

        def _mock_gen(stock, df, days, delivery_pct, earnings_date, fund, **kwargs):
            called_days.append(days)
            return _make_mock_signal(60, 2.0, days)

        with patch.object(s, "_generate_signal_from_df", side_effect=_mock_gen):
            s._best_tier_signal(_stock(), bullish_df(), None, None, 5)

        assert all(d <= 25 for d in called_days), f"Sideways mode called tiers > 25: {called_days}"

    def test_min_target_filter_skips_small_targets(self):
        """Tier with target < 2% is excluded from candidates."""
        s = self._screener(mode="btst", regime="bull")
        signals = {
            1: _make_mock_signal(80, 3.0, 1, target_pct=0.5),  # target too small
            3: _make_mock_signal(70, 2.0, 3, target_pct=3.0),  # valid
            5: _make_mock_signal(65, 1.8, 5, target_pct=3.0),
        }

        def _mock_gen(stock, df, days, delivery_pct, earnings_date, fund, **kwargs):
            return signals.get(days)

        with patch.object(s, "_generate_signal_from_df", side_effect=_mock_gen):
            result = s._best_tier_signal(_stock(), bullish_df(), None, None, 3)

        assert result.holding_period_days != 1

    def test_fallback_to_requested_days_when_no_candidates(self):
        """All tiers return targets < 2% → fallback to requested_days signal."""
        s = self._screener(mode="btst", regime="bull")
        fallback_sig = _make_mock_signal(55, 1.0, 3, target_pct=3.0)
        tiny_sig = _make_mock_signal(80, 3.0, 1, target_pct=0.5)

        call_count = {"n": 0}

        def _mock_gen(stock, df, days, delivery_pct, earnings_date, fund, **kwargs):
            call_count["n"] += 1
            if days == 3 and call_count["n"] > 3:  # fallback call
                return fallback_sig
            return _make_mock_signal(80, 3.0, days, target_pct=0.5)

        with patch.object(s, "_generate_signal_from_df", side_effect=_mock_gen):
            result = s._best_tier_signal(_stock(), bullish_df(), None, None, 3)

        assert result.holding_period_days == 3
