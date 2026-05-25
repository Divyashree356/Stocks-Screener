"""Integration smoke tests for PaperTrader.

Focused on _record_closed and _OpenPosition to catch variable-scope bugs
(e.g. NameError when mode/eff_mode not accessible in _record_closed).
"""

from datetime import date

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
