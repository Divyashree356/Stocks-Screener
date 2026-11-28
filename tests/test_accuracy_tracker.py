"""Unit tests for AccuracyTracker.

Covers:
- update_outcomes(): OHLC-based resolution (target hit, SL hit, both same day, expired)
- get_component_correlation(): wins_avg vs losses_avg per component
- get_breakdown(): grouping by tier, regime, confidence band
"""

import uuid
from datetime import date, timedelta
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

from src.core.models.signals import SignalRecord
from src.analysis.accuracy_tracker import AccuracyTracker


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def make_record(
    symbol="TEST",
    signal_date=None,
    entry_price=100.0,
    target_price=105.0,
    stop_loss=97.0,
    holding_days=5,
    confidence_score=80,
    component_scores=None,
    market_regime="bull",
    status="pending",
    outcome=None,
    actual_return_pct=None,
    exit_price=None,
    exit_date=None,
    resolution_date=None,
) -> SignalRecord:
    signal_date = signal_date or date(2024, 1, 2)
    return SignalRecord(
        id=str(uuid.uuid4()),
        symbol=symbol,
        signal_date=signal_date,
        entry_price=entry_price,
        target_price=target_price,
        stop_loss=stop_loss,
        holding_days=holding_days,
        confidence_score=confidence_score,
        component_scores=component_scores or {"volume_spike": 8, "volume_accum": 8, "delivery": 4, "momentum": 15, "technical": 20, "pattern": 8},
        market_regime=market_regime,
        status=status,
        outcome=outcome,
        actual_return_pct=actual_return_pct,
        exit_price=exit_price,
        exit_date=exit_date,
        resolution_date=resolution_date,
    )


def make_ohlc(dates, highs, lows, closes, opens=None) -> pd.DataFrame:
    """Build OHLCV DataFrame with date index."""
    opens = opens or closes
    df = pd.DataFrame({
        "Open": opens,
        "High": highs,
        "Low": lows,
        "Close": closes,
        "Volume": [1_000_000] * len(dates),
    }, index=dates)
    return df


def make_tracker_with_signals(signals: list) -> AccuracyTracker:
    """Return AccuracyTracker with DB bypassed and signals pre-loaded."""
    with patch.object(AccuracyTracker, "_load_signals", return_value=None):
        tracker = AccuracyTracker()
    tracker._signals = signals
    return tracker


# ---------------------------------------------------------------------------
# update_outcomes — OHLC resolution
# ---------------------------------------------------------------------------

class TestUpdateOutcomes:

    def _run(self, sig: SignalRecord, ohlc: pd.DataFrame) -> SignalRecord:
        """Helper: run update_outcomes with mocked yfinance and DB, return updated signal."""
        tracker = make_tracker_with_signals([sig])

        mock_ticker = MagicMock()
        mock_ticker.history.return_value = ohlc

        with patch("src.analysis.accuracy_tracker.yf.Ticker", return_value=mock_ticker), \
             patch.object(tracker, "_save_signals"):
            tracker.update_outcomes()

        return sig

    def test_target_hit_on_day2(self):
        sig = make_record(
            signal_date=date(2024, 1, 2),
            entry_price=100.0,
            target_price=105.0,
            stop_loss=97.0,
            holding_days=5,
        )
        dates = [date(2024, 1, 2) + timedelta(days=i) for i in range(5)]
        ohlc = make_ohlc(
            dates=dates,
            highs= [101, 106, 104, 103, 102],  # day2 High=106 >= target 105
            lows=  [99,  100, 99,  98,  97 ],
            closes=[100, 105, 103, 101, 100],
        )
        result = self._run(sig, ohlc)

        assert result.status == "hit_target"
        assert result.outcome == "win"
        assert result.exit_price == 105.0
        assert result.exit_date == dates[1]
        assert result.actual_return_pct == pytest.approx(5.0)

    def test_stoploss_hit_on_day3(self):
        sig = make_record(
            signal_date=date(2024, 1, 2),
            entry_price=100.0,
            target_price=105.0,
            stop_loss=97.0,
            holding_days=5,
        )
        dates = [date(2024, 1, 2) + timedelta(days=i) for i in range(5)]
        ohlc = make_ohlc(
            dates=dates,
            highs= [101, 103, 102, 100, 99],
            lows=  [99,  99,  96,  95,  94],   # day3 Low=96 <= SL 97
            closes=[100, 101, 98,  96,  95],
        )
        result = self._run(sig, ohlc)

        assert result.status == "hit_stoploss"
        assert result.outcome == "loss"
        assert result.exit_price == 97.0
        assert result.exit_date == dates[2]
        assert result.actual_return_pct == pytest.approx(-3.0)

    def test_both_hit_same_day_takes_stoploss(self):
        """When both target and SL hit on same candle, take SL (conservative)."""
        sig = make_record(
            signal_date=date(2024, 1, 2),
            entry_price=100.0,
            target_price=105.0,
            stop_loss=97.0,
            holding_days=5,
        )
        dates = [date(2024, 1, 2) + timedelta(days=i) for i in range(3)]
        ohlc = make_ohlc(
            dates=dates,
            highs= [101, 106, 104],   # day2: High=106 >= target, Low=96 <= SL → both
            lows=  [99,  96,  98 ],
            closes=[100, 100, 102],
        )
        result = self._run(sig, ohlc)

        assert result.status == "hit_stoploss"
        assert result.outcome == "loss"
        assert result.exit_price == 97.0

    def test_expired_at_last_close_when_neither_hit(self):
        """Holding window ends without target/SL — exit at last day's close."""
        sig = make_record(
            signal_date=date(2024, 1, 2),
            entry_price=100.0,
            target_price=108.0,
            stop_loss=95.0,
            holding_days=3,
        )
        dates = [date(2024, 1, 2) + timedelta(days=i) for i in range(4)]  # signal day + 3 trading days
        ohlc = make_ohlc(
            dates=dates,
            highs= [101, 102, 103, 104],
            lows=  [99,  99,  99,  99 ],
            closes=[100, 101, 102, 103],
        )
        result = self._run(sig, ohlc)

        assert result.status == "expired"
        assert result.exit_price == pytest.approx(103.0)   # last day close
        assert result.exit_date == dates[-1]
        assert result.outcome == "win"   # 103/100 = +3% > 0.5% threshold

    def test_expired_loss_when_price_down(self):
        sig = make_record(
            signal_date=date(2024, 1, 2),
            entry_price=100.0,
            target_price=108.0,
            stop_loss=93.0,
            holding_days=3,
        )
        dates = [date(2024, 1, 2) + timedelta(days=i) for i in range(4)]  # signal day + 3 trading days
        ohlc = make_ohlc(
            dates=dates,
            highs= [101, 101, 100, 99],
            lows=  [99,  98,  97,  96],
            closes=[100, 100, 98,  97],
        )
        result = self._run(sig, ohlc)

        assert result.status == "expired"
        assert result.outcome == "loss"
        assert result.actual_return_pct == pytest.approx(-3.0)

    def test_no_pending_signals_is_noop(self):
        resolved = make_record(status="hit_target", outcome="win", actual_return_pct=5.0,
                               exit_price=105.0, exit_date=date(2024, 1, 5),
                               resolution_date=date(2024, 1, 5))
        tracker = make_tracker_with_signals([resolved])
        with patch("src.analysis.accuracy_tracker.yf.Ticker") as mock_yf, \
             patch.object(tracker, "_save_signals") as mock_save:
            tracker.update_outcomes()
            mock_yf.assert_not_called()
            mock_save.assert_not_called()

    def test_empty_ohlc_leaves_signal_pending(self):
        sig = make_record(signal_date=date(2024, 1, 2), holding_days=5)
        tracker = make_tracker_with_signals([sig])

        mock_ticker = MagicMock()
        mock_ticker.history.return_value = pd.DataFrame()

        with patch("src.analysis.accuracy_tracker.yf.Ticker", return_value=mock_ticker), \
             patch.object(tracker, "_save_signals"):
            tracker.update_outcomes()

        assert sig.status == "pending"


# ---------------------------------------------------------------------------
# P4-3: trading days, no fake "resolved", upsert instead of delete-all
# ---------------------------------------------------------------------------

class TestOutcomeTradingDays(TestUpdateOutcomes):

    def test_weekend_not_counted(self):
        """Signal Fri, hold 3 → expires Wed (3 trading days), not Mon (3 calendar days)."""
        sig = make_record(signal_date=date(2024, 1, 5), holding_days=3, target_price=110, stop_loss=90)
        dates = [date(2024, 1, 5), date(2024, 1, 8), date(2024, 1, 9), date(2024, 1, 10)]
        res = self._run(sig, make_ohlc(dates, [101, 101, 101, 101], [99, 99, 99, 99], [100, 100, 100, 102]))
        assert res.status == "expired" and res.exit_date == date(2024, 1, 10)

    def test_pending_until_n_trading_days(self):
        sig = make_record(signal_date=date(2024, 1, 5), holding_days=3, target_price=110, stop_loss=90)
        dates = [date(2024, 1, 5), date(2024, 1, 8), date(2024, 1, 9)]
        res = self._run(sig, make_ohlc(dates, [101] * 3, [99] * 3, [100] * 3))
        assert res.status == "pending"

    def test_bars_after_hold_ignored(self):
        """Target hit on day 5 of a 3-day hold must not count."""
        sig = make_record(signal_date=date(2024, 1, 2), holding_days=3, target_price=105, stop_loss=90)
        dates = [date(2024, 1, 2) + timedelta(days=i) for i in range(6)]
        res = self._run(sig, make_ohlc(dates, [101, 101, 101, 101, 106, 106], [99] * 6, [100] * 6))
        assert res.status == "expired" and res.exit_date == dates[3]

    def test_all_nan_window_stays_pending_and_not_counted(self):
        sig = make_record(signal_date=date(2024, 1, 2), holding_days=2)
        dates = [date(2024, 1, 2) + timedelta(days=i) for i in range(4)]
        nan = float("nan")
        ohlc = make_ohlc(dates, [nan] * 4, [nan] * 4, [nan] * 4)
        tracker = make_tracker_with_signals([sig])
        t = MagicMock(); t.history.return_value = ohlc
        with patch("src.analysis.accuracy_tracker.yf.Ticker", return_value=t), \
             patch.object(tracker, "_save_signals") as save:
            tracker.update_outcomes()
        assert sig.status == "pending"
        save.assert_not_called()


class TestSaveSignalsUpsert:

    def test_save_keeps_rows_not_in_memory(self, tmp_path, monkeypatch):
        """A failed/partial load must not wipe live history on the next save."""
        import src.storage.database as dbm
        monkeypatch.setattr(dbm, "_DEFAULT_DB_PATH", str(tmp_path / "t.db"))
        a, b = make_record(symbol="AAA"), make_record(symbol="BBB")
        make_tracker_with_signals([a, b])._save_signals()
        b.status = "hit_target"
        make_tracker_with_signals([b])._save_signals()   # only B in memory
        conn = dbm.get_db()
        rows = dict(conn.execute("SELECT symbol, status FROM signal_records").fetchall())
        conn.close()
        assert rows == {"AAA": "pending", "BBB": "hit_target"}


# ---------------------------------------------------------------------------
# get_component_correlation
# ---------------------------------------------------------------------------

class TestGetComponentCorrelation:

    def _tracker(self):
        with patch.object(AccuracyTracker, "_load_signals", return_value=None):
            t = AccuracyTracker()
        t._signals = []
        return t

    def _resolved(self, outcome, volume, momentum, technical, pattern):
        status = "hit_target" if outcome == "win" else "hit_stoploss"
        ret = 5.0 if outcome == "win" else -3.0
        # volume split into sub-components: spike=40%, accum=40%, delivery=20%
        spike = int(volume * 0.4)
        accum = int(volume * 0.4)
        delivery = volume - spike - accum
        return make_record(
            status=status,
            outcome=outcome,
            actual_return_pct=ret,
            exit_price=105.0 if outcome == "win" else 97.0,
            exit_date=date(2024, 1, 5),
            resolution_date=date(2024, 1, 5),
            component_scores={"volume_spike": spike, "volume_accum": accum,
                              "delivery": delivery, "momentum": momentum,
                              "technical": technical, "pattern": pattern},
        )

    def test_winners_score_higher_on_volume(self):
        t = self._tracker()
        resolved = [
            self._resolved("win",  volume=30, momentum=15, technical=20, pattern=10),
            self._resolved("win",  volume=28, momentum=14, technical=19, pattern=9),
            self._resolved("loss", volume=10, momentum=15, technical=20, pattern=10),
            self._resolved("loss", volume=12, momentum=14, technical=19, pattern=9),
        ]
        corr = t.get_component_correlation(resolved)

        assert corr["volume"]["wins_avg"] > corr["volume"]["losses_avg"]
        assert "↑" in corr["volume"]["signal"]

    def test_neutral_signal_when_diff_within_1(self):
        t = self._tracker()
        resolved = [
            self._resolved("win",  volume=20, momentum=15, technical=20, pattern=10),
            self._resolved("loss", volume=20, momentum=15, technical=20, pattern=10),
        ]
        corr = t.get_component_correlation(resolved)
        assert "→" in corr["volume"]["signal"]

    def test_empty_wins_group(self):
        t = self._tracker()
        resolved = [
            self._resolved("loss", volume=10, momentum=10, technical=10, pattern=5),
        ]
        corr = t.get_component_correlation(resolved)
        # wins_avg defaults to 0 when no wins
        assert corr["volume"]["wins_avg"] == 0.0

    def test_returns_all_four_components(self):
        t = self._tracker()
        resolved = [self._resolved("win", 20, 15, 20, 10)]
        corr = t.get_component_correlation(resolved)
        assert set(corr.keys()) == {"volume", "momentum", "technical", "pattern"}
        assert "detail" in corr["volume"]


# ---------------------------------------------------------------------------
# get_breakdown
# ---------------------------------------------------------------------------

class TestGetBreakdown:

    def _tracker(self):
        with patch.object(AccuracyTracker, "_load_signals", return_value=None):
            t = AccuracyTracker()
        t._signals = []
        return t

    def _win(self, holding_days=3, regime="bull", confidence=85):
        return make_record(
            status="hit_target", outcome="win", actual_return_pct=5.0,
            exit_price=105.0, exit_date=date(2024, 1, 5),
            resolution_date=date(2024, 1, 5),
            holding_days=holding_days, market_regime=regime,
            confidence_score=confidence,
        )

    def _loss(self, holding_days=3, regime="bull", confidence=85):
        return make_record(
            status="hit_stoploss", outcome="loss", actual_return_pct=-3.0,
            exit_price=97.0, exit_date=date(2024, 1, 5),
            resolution_date=date(2024, 1, 5),
            holding_days=holding_days, market_regime=regime,
            confidence_score=confidence,
        )

    def test_by_tier_grouping(self):
        t = self._tracker()
        resolved = [
            self._win(holding_days=1),    # short
            self._win(holding_days=5),    # short
            self._loss(holding_days=10),  # medium
            self._win(holding_days=25),   # long
        ]
        bd = t.get_breakdown(resolved)
        assert "short (1-5d)" in bd["by_tier"]
        assert "medium (6-15d)" in bd["by_tier"]
        assert "long (16-30d)" in bd["by_tier"]
        assert bd["by_tier"]["short (1-5d)"]["count"] == 2

    def test_by_regime_grouping(self):
        t = self._tracker()
        resolved = [
            self._win(regime="bull"),
            self._loss(regime="bear"),
            self._win(regime="bull"),
        ]
        bd = t.get_breakdown(resolved)
        assert bd["by_regime"]["bull"]["count"] == 2
        assert bd["by_regime"]["bear"]["count"] == 1

    def test_by_confidence_band(self):
        t = self._tracker()
        resolved = [
            self._win(confidence=96),   # 95+
            self._loss(confidence=88),  # 85-94
            self._win(confidence=78),   # 75-84
        ]
        bd = t.get_breakdown(resolved)
        assert "95+" in bd["by_band"]
        assert "85-94" in bd["by_band"]
        assert "75-84" in bd["by_band"]

    def test_win_rate_calculation(self):
        t = self._tracker()
        resolved = [self._win(), self._win(), self._loss()]
        bd = t.get_breakdown(resolved)
        # All short tier (3d hold) — 2 wins, 1 loss
        stats = bd["by_tier"]["short (1-5d)"]
        assert stats["win_rate"] == pytest.approx(66.67, rel=0.01)
        assert stats["wins"] == 2
        assert stats["losses"] == 1

    def test_avg_return_calculation(self):
        t = self._tracker()
        resolved = [self._win(), self._loss()]  # +5.0 and -3.0 → avg = +1.0
        bd = t.get_breakdown(resolved)
        stats = bd["by_tier"]["short (1-5d)"]
        assert stats["avg_return"] == pytest.approx(1.0)

    def test_empty_resolved_produces_empty_breakdowns(self):
        t = self._tracker()
        bd = t.get_breakdown([])
        assert bd["by_tier"] == {}
        assert bd["by_regime"] == {}
        assert bd["by_band"] == {}


# ---------------------------------------------------------------------------
# log_outcome
# ---------------------------------------------------------------------------

class TestLogOutcome:

    def _tracker(self, signals):
        with patch.object(AccuracyTracker, "_load_signals", return_value=None):
            t = AccuracyTracker()
        t._signals = signals
        return t

    def test_log_win_at_target(self):
        sig = make_record(symbol="RELIANCE.NS", entry_price=1400.0, target_price=1450.0, stop_loss=1370.0)
        t = self._tracker([sig])
        with patch.object(t, "_save_signals"):
            result = t.log_outcome("RELIANCE", entry_price=1405.0, exit_price=1455.0, exit_date=date(2024, 1, 5))
        assert result.outcome == "win"
        assert result.status == "hit_target"
        assert result.entry_price == 1405.0
        assert result.exit_price == 1455.0
        assert result.actual_return_pct == pytest.approx((1455 - 1405) / 1405 * 100)

    def test_log_loss_at_stoploss(self):
        sig = make_record(symbol="INFY.NS", entry_price=1500.0, target_price=1560.0, stop_loss=1470.0)
        t = self._tracker([sig])
        with patch.object(t, "_save_signals"):
            result = t.log_outcome("INFY", entry_price=1500.0, exit_price=1468.0, exit_date=date(2024, 1, 5))
        assert result.outcome == "loss"
        assert result.status == "hit_stoploss"

    def test_log_expired_between_entry_and_target(self):
        sig = make_record(symbol="TCS.NS", entry_price=3500.0, target_price=3600.0, stop_loss=3450.0)
        t = self._tracker([sig])
        with patch.object(t, "_save_signals"):
            result = t.log_outcome("TCS", entry_price=3500.0, exit_price=3530.0, exit_date=date(2024, 1, 8))
        assert result.status == "expired"
        assert result.outcome == "win"  # +0.86% > 0.5% threshold

    def test_symbol_already_has_ns_suffix(self):
        sig = make_record(symbol="RELIANCE.NS")
        t = self._tracker([sig])
        with patch.object(t, "_save_signals"):
            result = t.log_outcome("RELIANCE.NS", entry_price=100.0, exit_price=106.0, exit_date=date(2024, 1, 5))
        assert not isinstance(result, str)
        assert result.outcome == "win"

    def test_signal_date_filter_picks_correct_signal(self):
        old = make_record(symbol="WIPRO.NS", signal_date=date(2024, 1, 1))
        recent = make_record(symbol="WIPRO.NS", signal_date=date(2024, 1, 5))
        t = self._tracker([old, recent])
        with patch.object(t, "_save_signals"):
            result = t.log_outcome(
                "WIPRO", entry_price=100.0, exit_price=106.0,
                exit_date=date(2024, 1, 8), signal_date=date(2024, 1, 1),
            )
        assert result.signal_date == date(2024, 1, 1)

    def test_no_signal_found_returns_error_string(self):
        t = self._tracker([])
        result = t.log_outcome("UNKNOWN", entry_price=100.0, exit_price=106.0, exit_date=date(2024, 1, 5))
        assert isinstance(result, str)
        assert "UNKNOWN" in result

    def test_resolved_signal_not_matched(self):
        resolved = make_record(symbol="HDFC.NS", status="hit_target", outcome="win",
                               actual_return_pct=5.0, exit_price=105.0,
                               exit_date=date(2024, 1, 5), resolution_date=date(2024, 1, 5))
        t = self._tracker([resolved])
        result = t.log_outcome("HDFC", entry_price=100.0, exit_price=106.0, exit_date=date(2024, 1, 8))
        assert isinstance(result, str)

    def test_picks_most_recent_when_multiple_pending(self):
        old = make_record(symbol="BAJAJ.NS", signal_date=date(2024, 1, 1))
        recent = make_record(symbol="BAJAJ.NS", signal_date=date(2024, 1, 8))
        t = self._tracker([old, recent])
        with patch.object(t, "_save_signals"):
            result = t.log_outcome("BAJAJ", entry_price=100.0, exit_price=106.0, exit_date=date(2024, 1, 10))
        assert result.signal_date == date(2024, 1, 8)
