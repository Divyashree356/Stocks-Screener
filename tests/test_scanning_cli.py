"""Tests for bulk-scan helpers in src/cli/scanning.py."""

from unittest.mock import patch

import pytest

from src.cli.scanning import _scan_fetch_kinds, _delivery_warning


class TestScanFetchKinds:
    """Delivery comes from the bhavcopy DB (last completed day) — valid any time.

    Bug: scan only fetched delivery while the market was open, so evening/weekend
    scans scored every stock with delivery=None (swing volume 0/10, bar 80→72),
    diverging from analyze + sim which always have delivery.
    """

    @pytest.mark.parametrize("mode", ["btst", "swing", "long", "auto"])
    @pytest.mark.parametrize("market_open", [True, False])
    def test_delivery_fetched_regardless_of_market_hours(self, mode, market_open):
        with patch("src.market.market_hours.is_market_open_simple", return_value=market_open):
            kinds = _scan_fetch_kinds(mode)
        assert "delivery" in kinds

    def test_fundamentals_only_for_long_and_auto(self):
        assert "fundamentals" in _scan_fetch_kinds("long")
        assert "fundamentals" in _scan_fetch_kinds("auto")
        assert "fundamentals" not in _scan_fetch_kinds("swing")
        assert "fundamentals" not in _scan_fetch_kinds("btst")

    def test_stock_and_earnings_always(self):
        for mode in ("btst", "swing", "long", "auto"):
            kinds = _scan_fetch_kinds(mode)
            assert "stock" in kinds and "earnings" in kinds


class TestDeliveryWarning:
    def test_none_missing_no_warning(self):
        assert _delivery_warning([], 250) is None

    def test_few_missing_lists_names(self):
        msg = _delivery_warning(["ICICILIFE", "EMBASSY"], 250)
        assert "ICICILIFE" in msg and "EMBASSY" in msg

    def test_many_missing_lists_first_five_plus_count(self):
        missing = [f"S{i}" for i in range(8)]
        msg = _delivery_warning(missing, 250)
        assert "+3 more" in msg

    def test_majority_missing_still_warns(self):
        """Old code hid the warning when ≥half were missing — exactly when it matters."""
        missing = [f"S{i}" for i in range(250)]
        msg = _delivery_warning(missing, 250)
        assert msg is not None
        assert "250/250" in msg


class TestFormingDisplay:
    def _sig(self, sym, conf, forming=False, fconf=None, reasons=None, scored="2026-11-10"):
        from src.core.models.signals import BTSTSignal
        return BTSTSignal(symbol=f"{sym}.NS", signal_type="HOLD", confidence=conf,
                          current_price=100.0, forming=forming, forming_confidence=fconf,
                          scored_bar_date=scored, reasoning=reasons or [], mode="swing")

    def test_no_forming_no_lines(self):
        from src.cli.scanning import _forming_lines
        assert _forming_lines([self._sig("A", 70)]) == []

    def test_forming_listed_sorted_by_live_conf(self):
        from src.cli.scanning import _forming_lines
        lines = _forming_lines([
            self._sig("A", 70, True, 81), self._sig("B", 72, True, 88), self._sig("C", 60),
        ])
        assert "FORMING (2)" in lines[0]
        assert "B" in lines[1] and "A" in lines[2]

    def test_live_warnings_only_warning_lines(self):
        from src.cli.scanning import _live_warning_lines
        lines = _live_warning_lines([self._sig("A", 82, reasons=["RS +2", "⚠ Down 4.0% today (live)"])])
        assert len(lines) == 1 and "Down 4.0%" in lines[0]


# ── P4-4e/f: scan health warnings (skipped stocks, stale data, stale regime) ──

from datetime import date as _date, datetime as _dt


class TestExpectedLastBar:

    def _ist(self, y, m, d, hh, mm):
        from src.market.market_hours import IST
        return IST.localize(_dt(y, m, d, hh, mm)) if hasattr(IST, "localize") else _dt(y, m, d, hh, mm, tzinfo=IST)

    def test_after_close_expects_today(self):
        from src.cli.scanning import _expected_last_bar
        assert _expected_last_bar(self._ist(2026, 11, 27, 18, 0)) == _date(2026, 11, 27)

    def test_morning_expects_previous_trading_day(self):
        from src.cli.scanning import _expected_last_bar
        assert _expected_last_bar(self._ist(2026, 11, 30, 8, 0)) == _date(2026, 11, 27)  # Mon → Fri

    def test_skips_holiday(self):
        from src.cli.scanning import _expected_last_bar
        assert _expected_last_bar(self._ist(2026, 11, 25, 8, 0)) == _date(2026, 11, 23)  # 24th = Gurpurb

    def test_weekend_expects_friday(self):
        from src.cli.scanning import _expected_last_bar
        assert _expected_last_bar(self._ist(2026, 11, 28, 12, 0)) == _date(2026, 11, 27)


class TestScanHealthLines:

    def test_all_good_no_lines(self):
        from src.cli.scanning import _scan_health_lines
        assert _scan_health_lines([], 100, _date(2026, 11, 27), _date(2026, 11, 27), {"is_stale": False}) == []

    def test_any_skipped_warns(self):
        from src.cli.scanning import _scan_health_lines
        lines = _scan_health_lines(["ABC.NS"], 100, _date(2026, 11, 27), _date(2026, 11, 27), {})
        assert len(lines) == 1 and "1/100" in lines[0] and "ABC" in lines[0]

    def test_stale_prices_warn(self):
        from src.cli.scanning import _scan_health_lines
        lines = _scan_health_lines([], 100, _date(2026, 11, 25), _date(2026, 11, 27), {})
        assert any("stale" in l.lower() and "2026-11-25" in l for l in lines)

    def test_stale_regime_warns(self):
        from src.cli.scanning import _scan_health_lines
        lines = _scan_health_lines([], 100, _date(2026, 11, 27), _date(2026, 11, 27),
                                   {"is_stale": True, "stale_seconds": 1800})
        assert any("regime" in l.lower() and "30 min" in l for l in lines)


# ── Review fix #3: live delivery dated like the scored bar (= sim) ─────────────

class TestLiveDeliveryDate:

    def _screener(self, monkeypatch, target, rows, latest):
        from src.core.screener import BTSTScreener
        s = BTSTScreener(mode="swing")
        monkeypatch.setattr(s, "_delivery_target_date", lambda: target)
        monkeypatch.setattr("src.data.delivery_history.get_historical_delivery",
                            lambda sym, d: rows.get(d))
        monkeypatch.setattr("src.data.delivery_history.get_latest_bulk_date", lambda: latest)
        s.delivery_fetcher.get_delivery_percent = lambda sym: None
        return s

    def test_uses_scored_bar_date(self, monkeypatch):
        s = self._screener(monkeypatch, _date(2026, 11, 27),
                           {_date(2026, 11, 27): 55.0, _date(2026, 11, 26): 40.0}, _date(2026, 11, 27))
        assert s._get_delivery("ABC.NS") == 55.0
        assert s.delivery_lag_date is None

    def test_falls_back_and_flags_lag(self, monkeypatch):
        s = self._screener(monkeypatch, _date(2026, 11, 27), {_date(2026, 11, 26): 40.0}, _date(2026, 11, 26))
        assert s._get_delivery("ABC.NS") == 40.0
        assert s.delivery_lag_date == _date(2026, 11, 26)
        assert s._delivery_dates["ABC"] == _date(2026, 11, 26)

    def test_lag_line(self):
        from src.cli.scanning import _delivery_lag_line
        assert _delivery_lag_line(None) is None
        line = _delivery_lag_line(_date(2026, 11, 26))
        assert "2026-11-26" in line and "re-scan" in line.lower()


# ── Review fix #4: live sizing never inflated by a live price near/below the stop ──

class TestSizingStopPct:

    def test_normal_gap(self):
        from src.cli.scanning import _sizing_stop_pct
        assert _sizing_stop_pct(100.0, 95.0, atr=2.0) == pytest.approx(5.0)

    def test_near_stop_uses_one_atr(self):
        """Live price 0.3 above stop must not look like 0.3% risk → max size."""
        from src.cli.scanning import _sizing_stop_pct
        assert _sizing_stop_pct(100.0, 99.7, atr=3.0) == pytest.approx(3.0)

    def test_at_or_below_stop_skips_sizing(self):
        from src.cli.scanning import _sizing_stop_pct
        assert _sizing_stop_pct(95.0, 95.0, atr=2.0) is None
        assert _sizing_stop_pct(94.0, 95.0, atr=2.0) is None

    def test_floor_half_pct_without_atr(self):
        from src.cli.scanning import _sizing_stop_pct
        assert _sizing_stop_pct(100.0, 99.9, atr=None) == pytest.approx(0.5)

    def test_missing_inputs_default(self):
        from src.cli.scanning import _sizing_stop_pct
        assert _sizing_stop_pct(None, 95.0, atr=2.0) == pytest.approx(1.5)
