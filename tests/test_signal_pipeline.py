"""Integration tests: OHLCV fixture → BTSTScreener._generate_signal_from_df → BTSTSignal."""

import numpy as np
import pandas as pd
import pytest
from datetime import date, timedelta
from unittest.mock import MagicMock

from src.core.screener import BTSTScreener
from tests.fixtures import bearish_df, breakout_df, bullish_df, sideways_df
from tests.test_scoring import make_stock


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _stock(price: float = 100.0) -> MagicMock:
    return make_stock(
        change_pct=1.5,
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
        assert sig.signal_type in ("BUY", "WATCH")

    def test_minimum_confidence(self, screener):
        sig = screener._generate_signal_from_df(_stock(), bullish_df(), holding_days=3)
        assert sig.confidence >= 55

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
