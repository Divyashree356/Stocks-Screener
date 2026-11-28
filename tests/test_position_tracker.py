"""Unit tests for trailing stop, pyramid, and lifecycle paths in PositionTracker._refresh_single."""

import pytest
from datetime import date, timedelta
from unittest.mock import MagicMock, patch

import config
from tests.test_scoring import make_df


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

ENTRY = 100.0
ATR = 4.0  # 4% → breakeven=4%, trailing=6%, pyramid=8%


def _make_position(
    entry=ENTRY,
    hard_stop=95.0,
    second_target=None,
    sl_at_breakeven=False,
    trailing_stop_price=0.0,
    trailing_stop_active=False,
    pyramid_triggered=False,
    days_remaining=20,
):
    from src.core.models.positions import Position

    return Position(
        id="test-id",
        symbol="TEST.NS",
        entry_price=entry,
        entry_date=date.today() - timedelta(days=30 - days_remaining),
        shares=10,
        position_value=entry * 10,
        hard_stop_price=hard_stop,
        first_target_price=entry * 1.05,
        second_target_price=second_target if second_target is not None else entry * 1.15,
        confidence_score=75,
        market_cap_category="large_cap",
        sl_at_breakeven=sl_at_breakeven,
        trailing_stop_active=trailing_stop_active,
        trailing_stop_price=trailing_stop_price,
        pyramid_triggered=pyramid_triggered,
    )


def _refresh(pos, pnl_pct, atr=ATR, trail_stop_override=None):
    """Run _refresh_single with patched ATR and price derived from pnl_pct.

    trail_stop_override: if set, used as trailing_stop_price in the mock result.
    Default (None) places trailing stop below current price (current - ATR*2).
    """
    from src.trading.position_tracker import PositionTracker

    current_price = ENTRY * (1 + pnl_pct / 100)
    df = make_df([current_price] * 30)
    mock_fetcher = MagicMock()
    mock_fetcher.fetch_ohlcv.return_value = df

    trail_stop = trail_stop_override if trail_stop_override is not None else current_price - atr * 2
    trail_result = {
        "trailing_stop_price": trail_stop,
        "recent_high": current_price,
        "atr": atr,
        "distance_pct": atr / current_price * 100,
    }

    tracker = PositionTracker.__new__(PositionTracker)
    tracker.positions = []

    with patch("src.trading.position_tracker.calculate_trailing_stop", return_value=trail_result):
        tracker._refresh_single(pos, mock_fetcher)
    return pos


# ---------------------------------------------------------------------------
# TestTrailingStopHit — trailing active + price drops below stop → EXIT
# ---------------------------------------------------------------------------

class TestTrailingStopHit:
    def test_trailing_hit_sets_exit(self):
        """trailing_stop_active=True, price below stop → EXIT."""
        pos = _make_position(trailing_stop_active=True, hard_stop=80.0)
        # trail_stop_override > current_price forces the hit condition
        _refresh(pos, pnl_pct=3.0, trail_stop_override=106.0)
        assert pos.action == "EXIT"
        assert "trailing" in pos.action_reason.lower()

    def test_trailing_not_hit_when_price_above_stop(self):
        pos = _make_position(trailing_stop_active=True, hard_stop=80.0)
        _refresh(pos, pnl_pct=8.0, trail_stop_override=104.0)  # price=108 > stop=104
        assert pos.action != "EXIT"

    def test_trailing_inactive_does_not_exit_even_below_stop_price(self):
        """trailing_stop_active=False — price below trailing_stop_price doesn't fire."""
        pos = _make_position(trailing_stop_active=False, hard_stop=80.0)
        _refresh(pos, pnl_pct=3.0, trail_stop_override=106.0)  # would hit if active
        assert pos.action != "EXIT"


# ---------------------------------------------------------------------------
# TestPyramidBehavior — pyramid flag and resulting action
# ---------------------------------------------------------------------------

class TestPyramidBehavior:
    def test_pyramid_fires_sets_flag(self):
        pos = _make_position(pyramid_triggered=False)
        _refresh(pos, pnl_pct=9.0)
        assert pos.pyramid_triggered is True
        assert pos.pyramid_date == date.today()

    def test_pyramid_not_re_triggered_once_set(self):
        """Second refresh: pyramid_triggered stays True, pyramid_date unchanged."""
        pos = _make_position(pyramid_triggered=False)
        _refresh(pos, pnl_pct=9.0)
        saved_date = pos.pyramid_date

        _refresh(pos, pnl_pct=9.0)
        assert pos.pyramid_date == saved_date

    def test_pyramid_not_triggered_below_threshold(self):
        pos = _make_position(pyramid_triggered=False)
        _refresh(pos, pnl_pct=6.0)  # 6% < 8% threshold
        assert pos.pyramid_triggered is False

    def test_pyramid_first_fire_gives_add(self):
        """Pyramid fires for first time (sl_was_at_breakeven=False) → ADD."""
        pos = _make_position(pyramid_triggered=False, sl_at_breakeven=False, hard_stop=80.0)
        _refresh(pos, pnl_pct=9.0)
        assert pos.action == "ADD"
        assert "pyramid" in pos.action_reason.lower()
        assert pos.sl_at_breakeven is True  # also moved to breakeven in same call

    def test_pyramid_subsequent_call_gives_hold(self):
        """Second call: sl_at_breakeven already True (persisted) → ADD branch skipped → HOLD."""
        pos = _make_position(pyramid_triggered=True, sl_at_breakeven=True, hard_stop=80.0)
        _refresh(pos, pnl_pct=9.0)
        assert pos.action == "HOLD"

    def test_pyramid_and_breakeven_co_fire(self):
        """At pnl=9%: both breakeven (4%) and pyramid (8%) fire in same refresh."""
        pos = _make_position(pyramid_triggered=False, sl_at_breakeven=False)
        _refresh(pos, pnl_pct=9.0)
        assert pos.sl_at_breakeven is True
        assert pos.pyramid_triggered is True


# ---------------------------------------------------------------------------
# TestTargetAndExpiry
# ---------------------------------------------------------------------------

class TestTargetAndExpiry:
    def test_second_target_hit_gives_take_profit(self):
        pos = _make_position(second_target=ENTRY * 1.10)
        _refresh(pos, pnl_pct=11.0)  # price=111 > target=110
        assert pos.action == "TAKE PROFIT"

    def test_below_second_target_no_take_profit(self):
        pos = _make_position(second_target=ENTRY * 1.15)
        _refresh(pos, pnl_pct=6.0)
        assert pos.action != "TAKE PROFIT"

    def test_time_expiry_gives_review(self):
        pos = _make_position(days_remaining=0)
        _refresh(pos, pnl_pct=2.0)
        assert pos.action == "REVIEW"

    def test_one_day_remaining_not_expired(self):
        pos = _make_position(days_remaining=1, hard_stop=80.0)
        _refresh(pos, pnl_pct=2.0)
        assert pos.action != "REVIEW"


# ---------------------------------------------------------------------------
# TestLifecycleSequence — multi-call sequence simulating a full trade
# ---------------------------------------------------------------------------

class TestLifecycleSequence:
    def test_full_winning_trade(self):
        """
        Day 1: +4.5% → sl_at_breakeven fires (hard_stop moves to entry)
        Day 2: +6.5% → trailing_stop_active fires
        Day 3: +9.0% → pyramid fires
        Day 4: price drops, trailing stop above price → EXIT
        """
        pos = _make_position(hard_stop=95.0)

        # Day 1: breakeven
        _refresh(pos, pnl_pct=4.5)
        assert pos.sl_at_breakeven is True
        assert pos.hard_stop_price == ENTRY

        # Day 2: trailing activates
        _refresh(pos, pnl_pct=6.5)
        assert pos.trailing_stop_active is True

        # Day 3: pyramid fires; sl_at_breakeven already True from Day 1 → HOLD
        _refresh(pos, pnl_pct=9.0)
        assert pos.pyramid_triggered is True
        assert pos.action == "HOLD"  # sl_was_at_breakeven=True (set Day 1) → ADD skipped

        # Day 4: trailing stop triggered (stop above current price)
        _refresh(pos, pnl_pct=3.0, trail_stop_override=106.0)
        assert pos.action == "EXIT"
        assert "trailing" in pos.action_reason.lower()

    def test_breakeven_then_reversal_exits(self):
        """SL at breakeven → price drops to entry → EXIT with breakeven label."""
        pos = _make_position(hard_stop=95.0)

        # Trigger breakeven
        _refresh(pos, pnl_pct=4.5)
        assert pos.sl_at_breakeven is True
        assert pos.hard_stop_price == ENTRY  # SL now at 100

        # Price reverses below entry: buffer=1% → exit threshold=99
        _refresh(pos, pnl_pct=-1.5)  # price=98.5 < 99
        assert pos.action == "EXIT"
        assert "breakeven" in pos.action_reason.lower()

    def test_small_loss_then_recovery_stays_open(self):
        """Minor dip then recovery — position stays open throughout."""
        pos = _make_position(hard_stop=80.0)  # far stop

        _refresh(pos, pnl_pct=-1.5)  # within noise, no exit
        assert pos.action != "EXIT"

        _refresh(pos, pnl_pct=2.0)  # recovered
        assert pos.action == "HOLD"


# ---------------------------------------------------------------------------
# TestUpdateTrailingStops — ratchet-up behavior (never lowers stop)
# ---------------------------------------------------------------------------

class TestUpdateTrailingStops:
    def _tracker_with(self, pos):
        from src.trading.position_tracker import PositionTracker
        tracker = PositionTracker.__new__(PositionTracker)
        tracker.positions = [pos]
        tracker.portfolio_name = "test"
        return tracker

    def _run_update(self, tracker, price, atr_val):
        import pandas as pd
        df = make_df([price] * 30)
        mock_fetcher = MagicMock()
        mock_fetcher.fetch_ohlcv.return_value = df

        with (
            patch("src.trading.position_tracker.StockDataFetcher", return_value=mock_fetcher),
            patch("src.trading.position_tracker.yf") as mock_yf,
            patch("src.core.indicators.volatility.calculate_atr",
                  return_value=pd.Series([atr_val] * 30)),
            patch.object(tracker, "_save"),
        ):
            mock_yf.Ticker.return_value.fast_info.last_price = price
            return tracker.update_trailing_stops(atr_multiplier=1.5)

    def test_stop_raises_when_new_stop_higher(self):
        pos = _make_position(hard_stop=90.0)
        pos.trailing_stop_price = 92.0
        pos.trailing_stop_active = True
        tracker = self._tracker_with(pos)

        # new_stop = 110 - 4*1.5 = 104 > old=92 → ratchet up
        results = self._run_update(tracker, price=110.0, atr_val=4.0)

        updated = [r for r in results if r["status"] == "updated"]
        assert len(updated) == 1
        assert updated[0]["new_stop"] > updated[0]["old_stop"]
        assert pos.trailing_stop_price == updated[0]["new_stop"]

    def test_stop_not_lowered_when_new_stop_below_current(self):
        pos = _make_position(hard_stop=90.0)
        pos.trailing_stop_price = 108.0  # already high
        pos.trailing_stop_active = True
        tracker = self._tracker_with(pos)

        # new_stop = 105 - 4*1.5 = 99 < old=108 → no change
        results = self._run_update(tracker, price=105.0, atr_val=4.0)

        unchanged = [r for r in results if r.get("status") == "unchanged"]
        assert len(unchanged) == 1
        assert pos.trailing_stop_price == 108.0


# ---------------------------------------------------------------------------
# TestRecordAverage — averaging-down updates fields correctly
# ---------------------------------------------------------------------------

class TestRecordAverage:
    def _tracker_with_pos(self, entry=100.0, shares=10, peak_return_pct=5.0):
        from src.trading.position_tracker import PositionTracker
        tracker = PositionTracker.__new__(PositionTracker)
        tracker.portfolio_name = "test"
        pos = _make_position(entry=entry)
        pos.shares = shares
        pos.peak_return_pct = peak_return_pct
        pos.position_value = round(entry * shares, 2)
        tracker.positions = [pos]
        return tracker, pos

    def test_peak_return_resets_to_zero(self):
        tracker, _ = self._tracker_with_pos(peak_return_pct=5.0)
        with patch.object(tracker, "_save"):
            result = tracker.record_average("TEST.NS", 95.0, 5)
        assert result.peak_return_pct == 0.0

    def test_new_entry_price_weighted_average(self):
        tracker, _ = self._tracker_with_pos(entry=100.0, shares=10)
        with patch.object(tracker, "_save"):
            result = tracker.record_average("TEST.NS", 90.0, 10)
        expected = (10 * 100.0 + 10 * 90.0) / 20  # = 95.0
        assert result.entry_price == pytest.approx(expected, abs=0.01)

    def test_shares_updated(self):
        tracker, _ = self._tracker_with_pos(shares=10)
        with patch.object(tracker, "_save"):
            result = tracker.record_average("TEST.NS", 95.0, 5)
        assert result.shares == 15

    def test_avg_count_increments(self):
        tracker, _ = self._tracker_with_pos()
        with patch.object(tracker, "_save"):
            result = tracker.record_average("TEST.NS", 95.0, 5)
        assert result.avg_count == 1

    def test_avg_history_appended(self):
        tracker, _ = self._tracker_with_pos()
        with patch.object(tracker, "_save"):
            result = tracker.record_average("TEST.NS", 95.0, 5)
        assert len(result.avg_history) == 1
        assert result.avg_history[0]["price"] == 95.0
        assert result.avg_history[0]["shares"] == 5

    def test_position_value_updated(self):
        tracker, _ = self._tracker_with_pos(entry=100.0, shares=10)
        with patch.object(tracker, "_save"):
            result = tracker.record_average("TEST.NS", 90.0, 10)
        assert result.position_value == pytest.approx(95.0 * 20, abs=0.1)

    def test_returns_none_for_missing_symbol(self):
        tracker, _ = self._tracker_with_pos()
        with patch.object(tracker, "_save"):
            result = tracker.record_average("MISSING.NS", 95.0, 5)
        assert result is None


# ---------------------------------------------------------------------------
# TestRecentlyStopped — SL cooldown detection
# ---------------------------------------------------------------------------

class TestRecentlyStopped:
    def _tracker_with_closed(self, exit_reason, exit_price, hard_stop, days_ago=1):
        from src.trading.position_tracker import PositionTracker
        tracker = PositionTracker.__new__(PositionTracker)
        tracker.portfolio_name = "test"
        pos = _make_position()
        pos.status = "closed"
        pos.exit_date = date.today() - timedelta(days=days_ago)
        pos.exit_price = exit_price
        pos.hard_stop_price = hard_stop
        pos.exit_reason = exit_reason
        pos.final_pnl_pct = (exit_price - ENTRY) / ENTRY * 100
        tracker.positions = [pos]
        return tracker

    def test_detects_sl_by_reason_keyword(self):
        tracker = self._tracker_with_closed("stop_loss", exit_price=96.0, hard_stop=95.0)
        stopped = tracker.get_recently_stopped_symbols(cooldown_days=5)
        assert "TEST" in stopped

    def test_detects_sl_by_price_proximity(self):
        # reason = "manual" but exit at hard stop → SL hit
        tracker = self._tracker_with_closed("manual", exit_price=95.5, hard_stop=95.0)
        stopped = tracker.get_recently_stopped_symbols(cooldown_days=5, stop_tolerance=0.02)
        assert "TEST" in stopped

    def test_no_cooldown_for_profitable_close(self):
        tracker = self._tracker_with_closed("target", exit_price=110.0, hard_stop=95.0)
        stopped = tracker.get_recently_stopped_symbols(cooldown_days=5)
        assert "TEST" not in stopped

    def test_expired_cooldown_not_returned(self):
        tracker = self._tracker_with_closed("stop_loss", exit_price=95.0, hard_stop=95.0, days_ago=6)
        stopped = tracker.get_recently_stopped_symbols(cooldown_days=5)
        assert "TEST" not in stopped

    def test_trailing_stop_keyword_detected(self):
        tracker = self._tracker_with_closed("trailing", exit_price=96.0, hard_stop=95.0)
        stopped = tracker.get_recently_stopped_symbols(cooldown_days=5)
        assert "TEST" in stopped

    def test_empty_when_no_closed_positions(self):
        from src.trading.position_tracker import PositionTracker
        tracker = PositionTracker.__new__(PositionTracker)
        tracker.portfolio_name = "test"
        tracker.positions = [_make_position()]  # open only
        stopped = tracker.get_recently_stopped_symbols(cooldown_days=5)
        assert stopped == set()


# ---------------------------------------------------------------------------
# P1-7: grace disaster stop 3% below SL (3y A/B: 8% never helped, 3% cut worst
# trade −13.4% → −8.9% with HOLDOUT P&L unchanged). Sim uses the same config value.
# ---------------------------------------------------------------------------

class TestGraceBreachLevels:

    @staticmethod
    def _pnl_for(price):
        return (price / ENTRY - 1) * 100

    def test_config_levels(self):
        assert config.SL_GRACE_HARD_BREACH == pytest.approx(0.03)
        assert config.SL_GRACE_SOFT_BREACH < config.SL_GRACE_HARD_BREACH

    def test_4pct_below_stop_in_grace_exits(self):
        pos = _make_position(days_remaining=28)  # held 2 days, stop 95
        _refresh(pos, self._pnl_for(95 * 0.96))
        assert pos.action == "EXIT"

    def test_2pct_below_stop_in_grace_watch(self):
        pos = _make_position(days_remaining=28)
        _refresh(pos, self._pnl_for(95 * 0.98))
        assert pos.action == "WATCH"

    def test_sim_default_follows_config(self):
        from src.analysis.paper_trader import PaperTrader
        assert PaperTrader(mode="swing").grace_disaster_pct == pytest.approx(3.0)


# P3-4: re-entry cooldown OFF by default (3y A/B: 0d ≥ 5d, rule fires 1–2×/3y)
class TestReentryCooldownOff:

    def test_config_default_off(self):
        assert config.SL_REENTRY_COOLDOWN_DAYS == 0

    def test_zero_days_returns_nothing_even_if_stopped_today(self):
        from src.trading.position_tracker import PositionTracker
        pos = _make_position()
        pos.exit_date = date.today()
        pos.exit_price = 94.0
        pos.exit_reason = "stop loss"
        t = PositionTracker.__new__(PositionTracker)
        with patch.object(PositionTracker, "get_closed_positions", return_value=[pos]):
            assert t.get_recently_stopped_symbols(cooldown_days=0) == set()
            assert t.get_recently_stopped_symbols(cooldown_days=5) == {"TEST"}
