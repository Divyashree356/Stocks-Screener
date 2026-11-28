"""Integration smoke tests for PaperTrader.

Focused on _record_closed and _OpenPosition to catch variable-scope bugs
(e.g. NameError when mode/eff_mode not accessible in _record_closed).
"""

from datetime import date

import pytest

from src.analysis.paper_trader import PaperTrader, _OpenPosition


def _make_pos(**kwargs) -> _OpenPosition:
    defaults = dict(
        trade_id="test-id",
        symbol="TEST.NS",
        signal_date=date(2024, 1, 2),
        entry_price=100.0,
        target_price=110.0,
        stop_loss=95.0,
        holding_days=25,
        exit_date=date(2024, 1, 27),
        confidence_score=75,
        volume_score=10,
        momentum_score=15,
        technical_score=20,
        pattern_score=0,
        market_regime="bull",
        delivery_pct=None,
        position_value=10000.0,
        mode="long",
    )
    defaults.update(kwargs)
    return _OpenPosition(**defaults)


class TestRecordClosed:

    def test_mode_stored_in_trade_dict(self):
        trader = PaperTrader(mode="long")
        pos = _make_pos(mode="long")
        trader._record_closed(pos, date(2024, 1, 27), 105.0, "expired", 5.0)
        assert trader._closed_trades[0]["mode"] == "long"

    def test_mode_stored_for_btst(self):
        trader = PaperTrader(mode="btst")
        pos = _make_pos(mode="btst")
        trader._record_closed(pos, date(2024, 1, 3), 103.0, "hit_target", 3.0)
        assert trader._closed_trades[0]["mode"] == "btst"

    def test_mode_stored_for_swing(self):
        trader = PaperTrader(mode="swing")
        pos = _make_pos(mode="swing")
        trader._record_closed(pos, date(2024, 1, 12), 97.0, "hit_stoploss", -3.0)
        assert trader._closed_trades[0]["mode"] == "swing"

    def test_win_outcome_on_positive_return(self):
        trader = PaperTrader(mode="long")
        pos = _make_pos()
        trader._record_closed(pos, date(2024, 1, 27), 105.0, "expired", 5.0)
        assert trader._closed_trades[0]["outcome"] == "win"

    def test_loss_outcome_on_negative_return(self):
        trader = PaperTrader(mode="long")
        pos = _make_pos()
        trader._record_closed(pos, date(2024, 1, 27), 95.0, "hit_stoploss", -5.0)
        assert trader._closed_trades[0]["outcome"] == "loss"

    def test_all_required_keys_present(self):
        trader = PaperTrader(mode="long")
        pos = _make_pos()
        trader._record_closed(pos, date(2024, 1, 27), 105.0, "expired", 5.0)
        trade = trader._closed_trades[0]
        for key in ("id", "symbol", "mode", "long_patterns", "source", "outcome",
                    "exit_price", "actual_return_pct", "confidence_score", "component_scores"):
            assert key in trade, f"missing key: {key}"

    def test_long_patterns_stored(self):
        trader = PaperTrader(mode="long")
        pos = _make_pos(mode="long", long_patterns="flat_base,vcp")
        trader._record_closed(pos, date(2024, 1, 27), 105.0, "expired", 5.0)
        assert trader._closed_trades[0]["long_patterns"] == "flat_base,vcp"

    def test_long_patterns_empty_for_btst(self):
        trader = PaperTrader(mode="btst")
        pos = _make_pos(mode="btst", long_patterns="")
        trader._record_closed(pos, date(2024, 1, 3), 103.0, "expired", 3.0)
        assert trader._closed_trades[0]["long_patterns"] == ""

    def test_recently_stopped_set_on_stoploss(self):
        trader = PaperTrader(mode="long")
        pos = _make_pos(symbol="INFY.NS")
        exit_day = date(2024, 1, 10)
        trader._record_closed(pos, exit_day, 95.0, "hit_stoploss", -5.0)
        assert "INFY.NS" in trader._recently_stopped
        assert trader._recently_stopped["INFY.NS"] == exit_day


# ── P1-1: no look-ahead for entry regime / VIX ────────────────────────────────

import pandas as pd

from src.analysis.paper_trader import NIFTY_TICKER, VIX_TICKER


def _market_frame(days: int = 60) -> pd.DataFrame:
    idx = pd.bdate_range("2024-01-01", periods=days)
    cols = pd.MultiIndex.from_product([[NIFTY_TICKER, VIX_TICKER], ["Close"]])
    df = pd.DataFrame(index=idx, columns=cols, dtype=float)
    df[(NIFTY_TICKER, "Close")] = range(100, 100 + days)
    df[(VIX_TICKER, "Close")] = [10.0 + i for i in range(days)]
    return df


class TestNoLookAhead:

    def test_vix_uses_previous_close_not_today(self):
        df = _market_frame()
        day = df.index[30].date()
        prev_vix = float(df[(VIX_TICKER, "Close")].iloc[29])
        assert PaperTrader(mode="swing")._get_vix(df, day) == prev_vix

    def test_vix_none_when_no_prior_bar(self):
        df = _market_frame()
        assert PaperTrader(mode="swing")._get_vix(df, df.index[0].date()) is None

    def test_entry_regime_excludes_today(self, monkeypatch):
        df = _market_frame()
        day = df.index[55].date()
        seen = {}
        trader = PaperTrader(mode="swing")
        monkeypatch.setattr(trader, "_calc_regime", lambda d: seen.setdefault("last", d.index[-1].date()) and "bull")
        trader._regime(df, day, include_today=False)
        assert seen["last"] == df.index[54].date()

    def test_exit_regime_includes_today(self, monkeypatch):
        df = _market_frame()
        day = df.index[55].date()
        seen = {}
        trader = PaperTrader(mode="swing")
        monkeypatch.setattr(trader, "_calc_regime", lambda d: seen.setdefault("last", d.index[-1].date()) and "bull")
        trader._regime(df, day)
        assert seen["last"] == day


# ── P1-2: sim market cap for all modes (mirror live) ──────────────────────────

from src.analysis import paper_trader as _pt


class TestSimMarketCap:

    def test_mcap_from_shares_times_price(self):
        assert _pt._sim_market_cap({"shares_outstanding": 1e9}, 500.0) == int(5e11)

    def test_mcap_none_without_shares(self):
        assert _pt._sim_market_cap({}, 500.0) is None
        assert _pt._sim_market_cap({"shares_outstanding": None}, 500.0) is None

    def test_target_cap_category_mirrors_live(self):
        # live (screener.py): "large_cap" if (market_cap or 0) >= 2e12 else "mid_cap"
        assert _pt._target_cap_category(3e12) == "large_cap"
        assert _pt._target_cap_category(5e11) == "mid_cap"
        assert _pt._target_cap_category(1e10) == "mid_cap"
        assert _pt._target_cap_category(None) == "mid_cap"

    def test_sim_flow_version_in_cache_key(self, monkeypatch):
        trader = PaperTrader(mode="swing")
        before = trader._scoring_config_hash()
        monkeypatch.setattr(_pt, "_SIM_FLOW_VERSION", _pt._SIM_FLOW_VERSION + 1)
        assert trader._scoring_config_hash() != before


# ── P1-6: entry at day-D open (gap risk), same-day exits, gap-through fills ───

import math


def _ohlc_frame(sym="TEST.NS", rows=None):
    """rows: list of (date, open, high, low, close)."""
    idx = pd.to_datetime([r[0] for r in rows])
    cols = pd.MultiIndex.from_product([[sym], ["Open", "High", "Low", "Close"]])
    return pd.DataFrame([r[1:] for r in rows], index=idx, columns=cols, dtype=float)


class TestEntryFill:

    def test_buys_at_open(self):
        assert _pt._entry_fill(102.0, 100.0, 95.0, 110.0) == (102.0, "open")

    def test_open_at_or_below_stop_skipped(self):
        assert _pt._entry_fill(95.0, 100.0, 95.0, 110.0) == (None, "gap:below_stop")
        assert _pt._entry_fill(90.0, 100.0, 95.0, 110.0) == (None, "gap:below_stop")

    def test_open_at_or_above_target_skipped(self):
        assert _pt._entry_fill(111.0, 100.0, 95.0, 110.0) == (None, "gap:above_target")

    def test_missing_open_falls_back_to_close(self):
        assert _pt._entry_fill(float("nan"), 100.0, 95.0, 110.0) == (100.0, "open_missing")
        assert _pt._entry_fill(None, 100.0, 95.0, 110.0) == (100.0, "open_missing")
        assert _pt._entry_fill(0.0, 100.0, 95.0, 110.0) == (100.0, "open_missing")


class TestGapExitFills:

    def test_gap_down_through_stop_fills_at_open(self):
        assert _pt._stop_exit_price(90.0, 95.0) == 90.0

    def test_normal_stop_fills_at_stop(self):
        assert _pt._stop_exit_price(99.0, 95.0) == 95.0

    def test_gap_up_through_target_fills_at_open(self):
        assert _pt._target_exit_price(115.0, 110.0) == 115.0
        assert _pt._target_exit_price(105.0, 110.0) == 110.0

    def test_missing_open_uses_level(self):
        assert _pt._stop_exit_price(float("nan"), 95.0) == 95.0
        assert _pt._target_exit_price(None, 110.0) == 110.0

    def test_close_expired_gap_down_sells_at_open(self):
        pos = _make_pos(signal_date=date(2024, 1, 2), sl_grace_days=0, mode="swing")
        df = _ohlc_frame(rows=[("2024-01-10", 90.0, 91.0, 88.0, 89.0)])
        t = PaperTrader(mode="swing")
        left = t._close_expired([pos], df, date(2024, 1, 10))
        assert left == [] and t._closed_trades[0]["exit_price"] == 90.0
        assert t._closed_trades[0]["status"] == "hit_stoploss"

    def test_close_expired_gap_up_sells_at_open(self):
        pos = _make_pos(signal_date=date(2024, 1, 2), sl_grace_days=0, mode="swing")
        df = _ohlc_frame(rows=[("2024-01-10", 115.0, 116.0, 114.0, 115.5)])
        t = PaperTrader(mode="swing")
        t._close_expired([pos], df, date(2024, 1, 10))
        assert t._closed_trades[0]["exit_price"] == 115.0
        assert t._closed_trades[0]["status"] == "hit_target"


class TestNearStopAtOpen:

    def test_within_one_atr_is_near(self):
        assert _pt._near_stop(100.0, 98.0, atr=3.0) is True

    def test_beyond_one_atr_not_near(self):
        assert _pt._near_stop(100.0, 95.0, atr=3.0) is False

    def test_atr_missing_uses_one_pct(self):
        assert _pt._near_stop(100.0, 99.5, atr=None) is True
        assert _pt._near_stop(100.0, 97.0, atr=float("nan")) is False

    def test_flag_recorded_on_closed_trade(self):
        t = PaperTrader(mode="swing")
        pos = _make_pos(near_stop_open=True, entry_fill="open")
        t._record_closed(pos, date(2024, 1, 10), 105.0, "hit_target", 5.0)
        assert t._closed_trades[0]["near_stop_open"] is True
        assert t._closed_trades[0]["entry_fill"] == "open"

    def test_gap_stats_split(self):
        t = PaperTrader(mode="swing")
        t._capital = 100000
        t._record_closed(_make_pos(near_stop_open=True), date(2024, 1, 10), 95.0, "hit_stoploss", -5.0)
        t._record_closed(_make_pos(near_stop_open=False), date(2024, 1, 10), 110.0, "hit_target", 10.0)
        t._record_closed(_make_pos(near_stop_open=False), date(2024, 1, 10), 95.0, "hit_stoploss", -5.0)
        g = t._build_result().gap_stats
        assert g["near_stop"]["trades"] == 1 and g["near_stop"]["wins"] == 0
        assert g["normal"]["trades"] == 2 and g["normal"]["wins"] == 1


class TestSameDayExit:

    def test_target_hit_on_entry_day_closes(self):
        """Bought at D open; D's high reaches target → closed on D, not D+1."""
        pos = _make_pos(signal_date=date(2024, 1, 10), entry_price=102.0, mode="swing")
        df = _ohlc_frame(rows=[("2024-01-10", 102.0, 111.0, 101.0, 108.0)])
        t = PaperTrader(mode="swing")
        left = t._close_expired([pos], df, date(2024, 1, 10))
        assert left == [] and t._closed_trades[0]["exit_date"] == "2024-01-10"

    def test_close_same_day_removes_closed_from_open_list(self):
        old_pos = _make_pos(trade_id="old", signal_date=date(2024, 1, 2), mode="swing")
        new_pos = _make_pos(trade_id="new", signal_date=date(2024, 1, 10), entry_price=102.0, mode="swing")
        df = _ohlc_frame(rows=[("2024-01-10", 102.0, 111.0, 101.0, 108.0)])
        t = PaperTrader(mode="swing")
        left = t._close_same_day([new_pos], [old_pos, new_pos], df, date(2024, 1, 10), "bull")
        assert left == [old_pos] and t._closed_trades[0]["id"] == "new"

    def test_close_same_day_noop_without_new(self):
        t = PaperTrader(mode="swing")
        p = _make_pos()
        assert t._close_same_day([], [p], None, date(2024, 1, 10), "bull") == [p]


# ── P1-7: disaster stop during grace (mirror live tracker SL_GRACE_HARD_BREACH) ──

class TestGraceDisasterStop:

    def _run(self, row, disaster_pct=8.0, grace=7, signal=date(2024, 1, 8)):
        pos = _make_pos(signal_date=signal, sl_grace_days=grace, mode="swing")  # stop 95
        t = PaperTrader(mode="swing", grace_disaster_pct=disaster_pct)
        left = t._close_expired([pos], _ohlc_frame(rows=[row]), date.fromisoformat(row[0]))
        return t, left, pos

    def test_default_comes_from_config(self):
        import config
        assert PaperTrader(mode="swing").grace_disaster_pct == config.SL_GRACE_HARD_BREACH * 100

    def test_small_dip_in_grace_holds(self):
        t, left, _ = self._run(("2024-01-10", 96.0, 97.0, 93.0, 94.0))  # 93 > 95*0.92=87.4
        assert len(left) == 1 and t._closed_trades == []

    def test_deep_dip_in_grace_sells_at_disaster_level(self):
        t, left, _ = self._run(("2024-01-10", 94.0, 94.5, 86.0, 87.0))
        assert left == []
        tr = t._closed_trades[0]
        assert tr["exit_price"] == pytest.approx(95 * 0.92)
        assert tr["status"] == "hit_stoploss" and tr["grace_disaster"] is True

    def test_gap_below_disaster_sells_at_open(self):
        t, _, _ = self._run(("2024-01-10", 80.0, 82.0, 79.0, 81.0))
        assert t._closed_trades[0]["exit_price"] == 80.0

    def test_disaster_sets_reentry_cooldown(self):
        t, _, _ = self._run(("2024-01-10", 94.0, 94.5, 86.0, 87.0))
        assert "TEST.NS" in t._recently_stopped

    def test_disabled_when_none(self):
        t, left, _ = self._run(("2024-01-10", 94.0, 94.5, 60.0, 61.0), disaster_pct=None)
        assert len(left) == 1

    def test_after_grace_normal_stop_unchanged(self):
        t, _, _ = self._run(("2024-01-20", 96.0, 97.0, 93.0, 94.0), grace=3)
        tr = t._closed_trades[0]
        assert tr["exit_price"] == 95.0 and tr["grace_disaster"] is False


# ── P3-4: re-entry cooldown reads config (was hardcoded 5) ────────────────────

class TestReentryCooldown:

    def test_blocks_within_config_days(self, monkeypatch):
        import config
        monkeypatch.setattr(config, "SL_REENTRY_COOLDOWN_DAYS", 5)
        t = PaperTrader(mode="swing")
        t._recently_stopped["X.NS"] = date(2024, 1, 10)
        assert t._in_cooldown("X.NS", date(2024, 1, 14)) is True
        assert t._in_cooldown("X.NS", date(2024, 1, 15)) is False

    def test_zero_disables(self, monkeypatch):
        import config
        monkeypatch.setattr(config, "SL_REENTRY_COOLDOWN_DAYS", 0)
        t = PaperTrader(mode="swing")
        t._recently_stopped["X.NS"] = date(2024, 1, 10)
        assert t._in_cooldown("X.NS", date(2024, 1, 11)) is False

    def test_unknown_symbol_not_blocked(self):
        assert PaperTrader(mode="swing")._in_cooldown("Y.NS", date(2024, 1, 11)) is False


# ── P5-10: near-stop entry gate (A/B switch, default off) ─────────────────────

class TestNearStopGate:

    def test_default_off(self):
        import config
        assert config.NEAR_STOP_GATE_ATR == 0

    def test_mult_scales_distance(self):
        assert _pt._near_stop(100.0, 98.0, atr=3.0, mult=0.5) is False  # gap 2 ≥ 1.5
        assert _pt._near_stop(100.0, 99.0, atr=3.0, mult=0.5) is True   # gap 1 < 1.5

    def test_gate_reason(self):
        assert _pt._near_stop_gate(100.0, 98.0, 3.0, gate_atr=1.0) == "swing:reject:near_stop"
        assert _pt._near_stop_gate(100.0, 95.0, 3.0, gate_atr=1.0) is None
        assert _pt._near_stop_gate(100.0, 99.9, 3.0, gate_atr=0) is None  # off


# ── Review fix #1: NaN day rows must not create fake exits/entries ────────────

class TestNaNDayRows:

    def test_nan_row_keeps_position_open(self):
        nan = float("nan")
        pos = _make_pos(signal_date=date(2024, 1, 2), exit_date=date(2024, 1, 5), mode="swing")
        df = _ohlc_frame(rows=[("2024-01-10", nan, nan, nan, nan)])
        t = PaperTrader(mode="swing")
        left = t._close_expired([pos], df, date(2024, 1, 10))
        assert left == [pos] and t._closed_trades == []

    def test_force_close_nan_uses_last_valid_close(self):
        nan = float("nan")
        pos = _make_pos(signal_date=date(2024, 1, 2), mode="swing")
        df = _ohlc_frame(rows=[("2024-01-09", 101.0, 103.0, 100.0, 102.0),
                               ("2024-01-10", nan, nan, nan, nan)])
        t = PaperTrader(mode="swing")
        t._force_close(pos, df, date(2024, 1, 10))
        tr = t._closed_trades[0]
        assert tr["exit_price"] == 102.0 and not math.isnan(tr["actual_return_pct"])

    def test_valid_bar_helper(self):
        import pandas as pd
        assert _pt._valid_bar(None) is False
        assert _pt._valid_bar(pd.Series({"High": float("nan"), "Low": 1.0, "Close": 1.0})) is False
        assert _pt._valid_bar(pd.Series({"High": 2.0, "Low": 1.0, "Close": 1.5})) is True
