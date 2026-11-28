"""P1-5: one breadth rule for live + sim, current Nifty50 names, finished bars only."""

from datetime import date

import numpy as np
import pandas as pd
import pytest

from src.market import breadth as br


def _closes(n=40, up=("A", "B", "C"), down=("D",)):
    idx = pd.bdate_range("2026-09-01", periods=n)
    data = {s: np.linspace(100, 130, n) for s in up}
    data.update({s: np.linspace(130, 100, n) for s in down})
    return pd.DataFrame(data, index=idx)


class TestBreadthPct:

    def test_pct_above_sma20(self):
        assert br.breadth_pct(_closes()) == pytest.approx(75.0)

    def test_none_when_too_short(self):
        assert br.breadth_pct(_closes(n=10)) is None

    def test_series_last_equals_pct(self):
        c = _closes()
        assert br.breadth_series(c).iloc[-1] == pytest.approx(br.breadth_pct(c))

    def test_nan_symbol_ignored(self):
        c = _closes()
        c["E"] = np.nan
        assert br.breadth_pct(c) == pytest.approx(75.0)


class TestPenalty:

    @pytest.mark.parametrize("pct,pen", [(None, 0), (60, 0), (39, 5), (24, 10)])
    def test_penalty_levels(self, pct, pen):
        assert br.breadth_penalty(pct)[0] == pen


class TestNifty50Names:

    def test_uses_index_fetcher(self, monkeypatch):
        monkeypatch.setattr(
            "src.data.index_fetcher.IndexFetcher.get_index_symbols",
            lambda self, name="nifty50": ["TMPV.NS", "BEL.NS"],
        )
        assert br.nifty50_symbols() == ["TMPV.NS", "BEL.NS"]

    def test_index_fetcher_fallback_list_is_current(self):
        from src.data.index_fetcher import NIFTY50_FALLBACK_SYMBOLS as NIFTY50_FALLBACK
        names = {s.replace(".NS", "") for s in NIFTY50_FALLBACK}
        assert len(names) == 50
        assert {"TMPV", "BEL", "ETERNAL", "JIOFIN"} <= names
        assert not ({"TATAMOTORS", "WIPRO", "INDUSINDBK"} & names)


class TestLiveFinishedBar:

    def test_forming_bar_dropped(self, monkeypatch):
        c = _closes()
        c.iloc[-1] = 1.0  # today's live bar crashes every stock
        monkeypatch.setattr("src.core.screener._has_forming_bar", lambda d, now_ist=None: True)
        assert br._finished(c).index[-1] == c.index[-2]


class TestSimBreadthByDay:

    def test_day_uses_previous_close_and_no_db(self, monkeypatch):
        from src.analysis.paper_trader import PaperTrader
        c = _closes()
        cols = pd.MultiIndex.from_product([list(c.columns), ["Close"]])
        all_data = pd.DataFrame(c.values, index=c.index, columns=cols)
        t = PaperTrader(mode="swing")
        t._breadth_syms = list(c.columns)
        monkeypatch.setattr("src.storage.database.get_db", lambda: (_ for _ in ()).throw(AssertionError("no DB")))
        day = c.index[30].date()
        t._precompute_breadth(all_data, [day])
        expected = br.breadth_series(c[c.index.date < day]).iloc[-1]
        assert t._breadth_by_day[day] == pytest.approx(expected)


class TestZeroValidDate:

    def test_date_with_no_valid_symbol_dropped_not_crash(self):
        """3y sim crash: a date where no symbol has a full SMA (object-dtype int/0)."""
        c = _closes(n=40)
        c["E"] = np.r_[np.full(20, np.nan), np.linspace(100, 120, 20)]
        c.iloc[25, :4] = np.nan  # date 25: only E has a close but its SMA isn't full yet
        s = br.breadth_series(c)
        assert c.index[25] not in s.index
        assert s.iloc[-1] == pytest.approx(80.0)
