"""P4-4: small data-path fixes."""

from unittest.mock import MagicMock, PropertyMock, patch

import pytest


@pytest.fixture
def tmp_main_db(tmp_path, monkeypatch):
    import src.storage.database as dbm
    monkeypatch.setattr(dbm, "_DEFAULT_DB_PATH", str(tmp_path / "t.db"))
    return dbm


def _ticker(info, shares=None):
    t = MagicMock()
    t.info = info
    if shares is None:
        type(t.fast_info).shares = PropertyMock(side_effect=Exception("rate limit"))
    else:
        t.fast_info.shares = shares
    t.calendar = None
    return t


class TestMetaNotCachedWhenEmpty:
    """P4-4b: an all-None meta (rate-limited yfinance) must not be cached for the day."""

    def _cached(self, dbm):
        conn = dbm.get_db()
        try:
            return [r[0] for r in conn.execute("SELECT symbol FROM stock_meta").fetchall()]
        finally:
            conn.close()

    def test_all_none_not_cached(self, tmp_main_db):
        from src.data.client import StockClient
        with patch("src.data.client.yf.Ticker", return_value=_ticker({})):
            StockClient.__new__(StockClient).fetch_meta_bulk(["AAA.NS"])
        assert self._cached(tmp_main_db) == []

    def test_real_meta_cached(self, tmp_main_db):
        from src.data.client import StockClient
        with patch("src.data.client.yf.Ticker", return_value=_ticker({"sector": "Tech"}, shares=1e9)):
            StockClient.__new__(StockClient).fetch_meta_bulk(["AAA.NS"])
        assert self._cached(tmp_main_db) == ["AAA.NS"]


class TestDeliveryConnections:
    """P4-4c: connections closed after use; latest bulk date read once per scan."""

    @pytest.fixture(autouse=True)
    def _tmp(self, tmp_path, monkeypatch):
        from src.data import delivery_history as dh
        monkeypatch.setattr(dh, "_DB_PATH", str(tmp_path / "d.db"))
        dh._reset_bulk_date_cache()
        yield
        dh._reset_bulk_date_cache()

    def test_connection_closed_after_with(self):
        import sqlite3
        from src.data import delivery_history as dh
        with dh._get_conn() as c:
            c.execute("SELECT 1")
        with pytest.raises(sqlite3.ProgrammingError):
            c.execute("SELECT 1")

    def test_commit_on_success(self):
        from src.data import delivery_history as dh
        with dh._get_conn() as c:
            c.execute("INSERT INTO delivery_bulk_dates (date) VALUES ('2026-11-26')")
        with dh._get_conn() as c:
            assert c.execute("SELECT COUNT(*) FROM delivery_bulk_dates").fetchone()[0] == 1

    def test_bulk_date_cached(self):
        from datetime import date
        from src.data import delivery_history as dh
        with dh._get_conn() as c:
            c.execute("INSERT INTO delivery_bulk_dates (date) VALUES ('2026-11-25')")
        assert dh.get_latest_bulk_date() == date(2026, 11, 25)
        with dh._get_conn() as c:
            c.execute("INSERT INTO delivery_bulk_dates (date) VALUES ('2026-11-26')")
        assert dh.get_latest_bulk_date() == date(2026, 11, 25)  # cached
        dh._reset_bulk_date_cache()
        assert dh.get_latest_bulk_date() == date(2026, 11, 26)


class TestFakeHolidayBars:
    """P4-4d: yfinance returns a flat (O=H=L=C), zero-volume bar on NSE holidays (e.g. 2026-01-15)."""

    def _df(self):
        import pandas as pd
        idx = pd.to_datetime(["2026-01-14", "2026-01-15", "2026-01-16"])
        return pd.DataFrame({
            "Open": [1437.3, 1452.0, 1452.0], "High": [1460.2, 1452.0, 1473.1],
            "Low": [1433.5, 1452.0, 1448.4], "Close": [1452.0, 1452.0, 1451.1],
            "Volume": [8.3e6, 0, 1.7e7]}, index=idx)

    def test_single_frame_drops_fake_bar(self):
        from src.data.stock_fetcher import drop_fake_bars
        out = drop_fake_bars(self._df())
        assert [d.day for d in out.index] == [14, 16]

    def test_index_zero_volume_with_range_kept(self):
        """Indices (^NSEI/^INDIAVIX) always have Volume 0 on yfinance — keep real bars."""
        from src.data.stock_fetcher import drop_fake_bars
        df = self._df()
        df["Volume"] = 0
        assert len(drop_fake_bars(df)) == 2  # only the flat bar goes

    def test_multi_frame_blanks_fake_rows(self):
        import pandas as pd
        from src.data.stock_fetcher import blank_fake_bars
        a = self._df()
        multi = pd.concat({"AAA.NS": a, "BBB.NS": a.assign(Volume=[1, 2, 3])}, axis=1)
        out = blank_fake_bars(multi)
        assert out[("AAA.NS", "Close")].isna().tolist() == [False, True, False]
        assert out[("BBB.NS", "Close")].notna().all()

    def test_sim_run_uses_it(self):
        import inspect
        from src.analysis.paper_trader import PaperTrader
        assert "blank_fake_bars(" in inspect.getsource(PaperTrader.run)


class TestHousekeeping:
    """P4-5: drop unused breadth_history, prune old caches, optional VACUUM."""

    def test_housekeeping(self, tmp_main_db):
        import time
        dbm = tmp_main_db
        conn = dbm.get_db()
        with conn:
            conn.execute("CREATE TABLE IF NOT EXISTS breadth_history (date TEXT PRIMARY KEY, pct_above_sma20 REAL)")
            conn.execute("INSERT INTO cache (key, value, cached_at) VALUES ('old', '1', ?)", (time.time() - 500 * 86400,))
            conn.execute("INSERT INTO cache (key, value, cached_at) VALUES ('new', '1', ?)", (time.time(),))
            conn.execute("INSERT INTO stock_meta (symbol, cache_date) VALUES ('OLD.NS', '2020-01-01')")
            conn.execute("INSERT INTO stock_meta (symbol, cache_date) VALUES ('NEW.NS', date('now'))")
        conn.close()
        out = dbm.run_housekeeping(vacuum=True)
        conn = dbm.get_db()
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        cache_keys = [r[0] for r in conn.execute("SELECT key FROM cache")]
        metas = [r[0] for r in conn.execute("SELECT symbol FROM stock_meta")]
        conn.close()
        assert "breadth_history" not in tables
        assert cache_keys == ["new"] and metas == ["NEW.NS"]
        assert out["cache_deleted"] == 1 and out["stock_meta_deleted"] == 1

    def test_schema_no_longer_creates_breadth_history(self, tmp_main_db):
        conn = tmp_main_db.get_db()
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        conn.close()
        assert "breadth_history" not in tables
