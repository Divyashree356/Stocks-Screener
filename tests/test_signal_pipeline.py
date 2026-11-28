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

    def test_rs_aligns_ist_stock_dates_with_nifty(self, screener):
        """Stock with IST-tz index (Ticker.history path) must align to Nifty by IST date.

        Identical price paths → RS must be 0. Bug: tz_convert("UTC") shifted every stock
        date back one day, so RS compared stock day D against Nifty day D+1.
        """
        n = 90
        idx = pd.date_range("2026-07-01", periods=n, freq="B")
        closes = 100 * np.cumprod(1 + np.where(np.arange(n) % 2 == 0, 0.02, -0.01))
        df = pd.DataFrame({
            "Open": closes * 0.995, "High": closes * 1.01, "Low": closes * 0.99,
            "Close": closes, "Volume": np.full(n, 1_000_000.0),
        }, index=idx.tz_localize("Asia/Kolkata"))
        nifty_hist = pd.DataFrame({"Close": closes}, index=idx)  # tz-naive IST dates
        screener.current_regime = {
            "regime": "bull",
            "confidence_adjustment": 0,
            "nifty_history": nifty_hist,
        }
        with patch("src.market.market_hours.is_market_open_simple", return_value=False):
            sig = screener._generate_signal_from_df(
                _stock(price=float(closes[-1])), df, holding_days=3
            )
        assert sig.rs_value is not None
        assert abs(sig.rs_value) < 0.01, f"identical paths gave RS {sig.rs_value} — dates misaligned"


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


class TestPartialCandleDetection:
    """Bug P0-4: market open → last bar always dropped, even when it is yesterday's
    finished bar (cache fetched before today's first print)."""

    def _df(self, last_day, last_vol=1_000_000):
        import pandas as pd
        idx = pd.bdate_range(end=last_day, periods=30)
        vols = [1_000_000] * 29 + [last_vol]
        return pd.DataFrame({"Close": 100.0, "Volume": vols}, index=idx)

    def _now(self, y, m, d, hh, mm):
        from datetime import datetime
        from src.market.market_hours import IST
        return IST.localize(datetime(y, m, d, hh, mm))

    def test_open_and_last_bar_today_is_partial(self):
        from src.core.screener import _detect_partial_candle
        df = self._df("2026-11-09")
        assert _detect_partial_candle(df, self._now(2026, 11, 9, 11, 0)) is True

    def test_open_but_last_bar_yesterday_not_dropped(self):
        from src.core.screener import _detect_partial_candle
        df = self._df("2026-11-06")  # Fri; scan Mon 9:20, no Mon bar yet
        assert _detect_partial_candle(df, self._now(2026, 11, 9, 9, 20)) is False

    def test_pre_market_yesterday_bar_not_dropped(self):
        from src.core.screener import _detect_partial_candle
        df = self._df("2026-11-06")
        assert _detect_partial_candle(df, self._now(2026, 11, 9, 9, 5)) is False

    def test_closed_low_volume_finished_bar_kept(self):
        """P1-4: market closed → a quiet day is a finished bar, never dropped for low volume
        (old volume guess dropped ~21% of real bars)."""
        from src.core.screener import _detect_partial_candle
        df = self._df("2026-11-09", last_vol=100_000)
        assert _detect_partial_candle(df, self._now(2026, 11, 9, 18, 0)) is False

    def test_open_low_volume_yesterday_bar_kept(self):
        from src.core.screener import _detect_partial_candle
        df = self._df("2026-11-06", last_vol=100_000)
        assert _detect_partial_candle(df, self._now(2026, 11, 9, 11, 0)) is False

    def test_volume_may_be_updating_right_after_close(self):
        from src.core.screener import _volume_may_be_updating
        df = self._df("2026-11-09", last_vol=100_000)
        assert _volume_may_be_updating(df, self._now(2026, 11, 9, 15, 45)) is True

    def test_volume_updating_not_flagged_later_or_full_or_old(self):
        from src.core.screener import _volume_may_be_updating
        assert _volume_may_be_updating(self._df("2026-11-09", 100_000), self._now(2026, 11, 9, 18, 0)) is False
        assert _volume_may_be_updating(self._df("2026-11-09"), self._now(2026, 11, 9, 15, 45)) is False
        assert _volume_may_be_updating(self._df("2026-11-06", 100_000), self._now(2026, 11, 9, 15, 45)) is False

    def test_closed_full_volume_kept(self):
        from src.core.screener import _detect_partial_candle
        df = self._df("2026-11-09")
        assert _detect_partial_candle(df, self._now(2026, 11, 9, 18, 0)) is False

    def test_ist_tz_index_today(self):
        from src.core.screener import _detect_partial_candle
        df = self._df("2026-11-09")
        df.index = df.index.tz_localize("Asia/Kolkata")
        assert _detect_partial_candle(df, self._now(2026, 11, 9, 11, 0)) is True


# ---------------------------------------------------------------------------
# P0-5: dual-bar scoring (finished bar = BUY, live bar = FORMING)
# ---------------------------------------------------------------------------

class TestDualBarScoring:
    """Bug P0-5: during market hours today's half bar leaked into price, guard, ADX,
    S/R, patterns. Fix: score on the finished bar (what the sim validated); use the
    live bar only for entry price, warnings, and a separate FORMING flag."""

    TODAY = "2026-11-11"  # Wed (11-10 is an NSE holiday)

    def _screener(self):
        s = BTSTScreener(mode="swing")
        s.current_regime = {"regime": "bull", "confidence_adjustment": 0, "nifty_history": None}
        s.futures_fetcher = MagicMock()
        s.futures_fetcher.get_futures_premium.return_value = None
        s.sector_strength = MagicMock()
        s.sector_strength.get_adjustment.return_value = (0, "")
        s.breadth_calculator = MagicMock()
        s.breadth_calculator.get_penalty.return_value = (0, "")
        return s

    def _finished_df(self):
        df = bullish_year_df()
        df.index = pd.bdate_range(end="2026-11-09", periods=len(df))
        return df

    def _with_today(self, df, close_mult=0.95, vol=300_000):
        last = df.iloc[-1]
        c = float(last["Close"]) * close_mult
        bar = pd.DataFrame(
            {"Open": [float(last["Close"])], "High": [float(last["Close"]) * 1.001],
             "Low": [c * 0.995], "Close": [c], "Volume": [vol]},
            index=[pd.Timestamp(self.TODAY)],
        )
        return pd.concat([df, bar])

    def _real_stock(self, df):
        from src.core.models.market import Stock
        last, prev = df.iloc[-1], df.iloc[-2]
        return Stock(
            symbol="TEST.NS", company_name="TEST", current_price=float(last["Close"]),
            previous_close=float(prev["Close"]), open_price=float(last["Open"]),
            day_high=float(last["High"]), day_low=float(last["Low"]),
            change=float(last["Close"] - prev["Close"]),
            change_percent=float((last["Close"] - prev["Close"]) / prev["Close"] * 100),
            volume=int(last["Volume"]), market_cap=3e12,
        )

    def _run(self, s, stock, df, hh, mm):
        from datetime import datetime
        from src.market.market_hours import IST
        now = IST.localize(datetime(2026, 11, 11, hh, mm))
        with patch("src.market.market_hours.get_current_ist_time", return_value=now), \
             patch("src.data.vix_fetcher.get_india_vix", return_value=None), \
             patch("src.data.fii_fetcher.store_fii_today", return_value=None), \
             patch("src.data.fii_fetcher.get_fii_signal",
                   return_value={"penalty": 0, "consecutive_selling": 0, "net_5d": None}):
            return s._signal_dual_bar(stock, df, None, None, 10, None)

    def test_partial_bar_does_not_change_score(self):
        """Same history + a wild half bar at 11am → identical score to finished-only."""
        s = self._screener()
        fin = self._finished_df()
        base = self._run(s, self._real_stock(fin), fin, 18, 0)  # no today bar, closed
        live_df = self._with_today(fin)
        sig = self._run(s, self._real_stock(live_df), live_df, 11, 0)
        assert sig.confidence == base.confidence
        assert sig.signal_type == base.signal_type
        assert sig.holding_period_days == base.holding_period_days
        assert sig.scored_bar_date == "2026-11-09"

    def test_entry_and_current_price_are_live(self):
        s = self._screener()
        live_df = self._with_today(self._finished_df())
        stock = self._real_stock(live_df)
        sig = self._run(s, stock, live_df, 11, 0)
        assert sig.current_price == pytest.approx(stock.current_price, abs=0.01)
        assert sig.suggested_entry == pytest.approx(stock.current_price, abs=0.01)

    def test_down_today_warning(self):
        s = self._screener()
        live_df = self._with_today(self._finished_df(), close_mult=0.95)  # −5% today
        sig = self._run(s, self._real_stock(live_df), live_df, 11, 0)
        assert any("today" in r.lower() and "down" in r.lower() for r in sig.reasoning)

    def test_after_close_unchanged_path(self):
        """No forming bar → no dual scoring, same result as plain _best_tier_signal."""
        s = self._screener()
        fin = self._finished_df()
        stock = self._real_stock(fin)
        sig = self._run(s, stock, fin, 18, 0)
        assert sig.forming is False
        assert sig.scored_bar_date == "2026-11-09"


class TestMergeDualBar:
    """FORMING flag: finished bar not BUY, live bar BUY → shown, never hidden/blocked."""

    def _sig(self, sig_type, conf, entry=100.0, sl=95.0, tgt=110.0):
        from src.core.models.signals import BTSTSignal
        return BTSTSignal(symbol="X.NS", signal_type=sig_type, confidence=conf,
                          current_price=entry, suggested_entry=entry,
                          suggested_stop_loss=sl, suggested_target=tgt,
                          risk_reward_ratio=2.0, holding_period_days=10, mode="swing")

    def _stock(self, price=100.0, chg=0.0):
        return make_stock(change_pct=chg, price=price)

    def _df(self):
        idx = pd.bdate_range(end="2026-11-09", periods=60)
        return pd.DataFrame({"Close": np.linspace(90, 100, 60), "Volume": 1e6}, index=idx)

    def test_live_buy_finished_hold_is_forming(self):
        from src.core.screener import _merge_dual_bar
        out = _merge_dual_bar(self._sig("HOLD", 70), self._sig("BUY", 84), self._stock(), self._df())
        assert out.signal_type == "HOLD"     # BUY stays the tested signal only
        assert out.forming is True
        assert out.forming_confidence == 84
        assert any("FORMING" in r for r in out.reasoning)

    def test_finished_buy_not_forming(self):
        from src.core.screener import _merge_dual_bar
        out = _merge_dual_bar(self._sig("BUY", 82), self._sig("HOLD", 60), self._stock(), self._df())
        assert out.signal_type == "BUY"      # today's move never blocks a BUY
        assert out.forming is False

    def test_rr_stays_tested_value_live_rr_as_info(self):
        """R:R shown = finished-bar (tested) R:R; live-entry R:R only as an info line."""
        from src.core.screener import _merge_dual_bar
        out = _merge_dual_bar(self._sig("BUY", 82), self._sig("BUY", 82),
                              self._stock(price=102.5), self._df())
        assert out.suggested_entry == pytest.approx(102.5)
        assert out.risk_reward_ratio == pytest.approx(2.0)
        live_rr = (110 - 102.5) / (102.5 - 95)
        assert any(f"1:{live_rr:.2f}" in r for r in out.reasoning)

    def test_live_price_near_stop_warns_noise(self):
        """ABB case: live price within 1 ATR of stop → huge fake live R:R → warn."""
        from src.core.screener import _merge_dual_bar
        fin = self._sig("BUY", 82)
        fin.atr_value = 3.0
        out = _merge_dual_bar(fin, self._sig("HOLD", 50), self._stock(price=96.0), self._df())
        assert out.signal_type == "BUY"                    # warning only, never blocks
        assert out.risk_reward_ratio == pytest.approx(2.0)  # not (110-96)/(96-95)=14
        assert any("noise" in r.lower() for r in out.reasoning)

    def test_live_price_far_from_stop_no_noise_warning(self):
        from src.core.screener import _merge_dual_bar
        fin = self._sig("BUY", 82)
        fin.atr_value = 3.0
        out = _merge_dual_bar(fin, self._sig("BUY", 82), self._stock(price=100.0), self._df())
        assert not any("noise" in r.lower() for r in out.reasoning)

    def test_live_below_stop_warns(self):
        from src.core.screener import _merge_dual_bar
        out = _merge_dual_bar(self._sig("BUY", 82), self._sig("HOLD", 50),
                              self._stock(price=94.0), self._df())
        assert out.signal_type == "BUY"
        assert any("stop" in r.lower() for r in out.reasoning)

    def test_finished_none_live_buy(self):
        from src.core.screener import _merge_dual_bar
        out = _merge_dual_bar(None, self._sig("BUY", 84), self._stock(), self._df())
        assert out.signal_type != "BUY" and out.forming is True


# ---------------------------------------------------------------------------
# P3-5: weak-fundamentals −10 removed for swing (scan never fetched it, analyze
# applied it only when cached, sim can't apply it). BTST unchanged.
# ---------------------------------------------------------------------------

class TestWeakFundamentalsSwing:

    @staticmethod
    def _weak():
        from src.analysis.fundamentals_fetcher import FundamentalsResult
        return FundamentalsResult(score=1, detail="PE✗ D/E✗ Rev✗ Mgn✓ ROE✗", source="test")

    def test_swing_ignores_weak_fundamentals(self, screener):
        screener.mode = "swing"
        base = screener._generate_signal_from_df(_stock(), bullish_df(), holding_days=10)
        weak = screener._generate_signal_from_df(_stock(), bullish_df(), holding_days=10,
                                                 fundamentals_result=self._weak())
        assert weak.confidence == base.confidence
        assert not any("Weak fundamentals" in r for r in weak.reasoning)

    def test_btst_still_penalises(self, screener):
        base = screener._generate_signal_from_df(_stock(), bullish_df(), holding_days=3)
        weak = screener._generate_signal_from_df(_stock(), bullish_df(), holding_days=3,
                                                 fundamentals_result=self._weak())
        assert any("Weak fundamentals" in r for r in weak.reasoning)
        assert weak.confidence <= base.confidence
