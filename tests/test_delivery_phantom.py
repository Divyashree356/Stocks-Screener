"""P4-1: no holiday "phantom" delivery days (copies of the previous day's bhavcopy)."""

from datetime import date

import pytest

from src.data import delivery_history as dh

def _ist(y, m, d, hh, mm):
    from datetime import datetime
    from src.market.market_hours import IST
    return IST.localize(datetime(y, m, d, hh, mm))


HEADER = "SYMBOL, SERIES, DATE1, PREV_CLOSE, CLOSE_PRICE, DELIV_QTY, DELIV_PER"


def _csv(day_txt, rows=(("AAA", "EQ", "55.1"), ("BBB", "EQ", "40.0"), ("CCC", "BE", "10"))):
    return "\n".join([HEADER] + [f"{s}, {ser}, {day_txt}, 1, 1, 1, {p}" for s, ser, p in rows])


@pytest.fixture
def tmp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(dh, "_DB_PATH", str(tmp_path / "t.db"))


class TestParseBhavcopy:

    def test_rows_when_date_matches(self):
        assert dh._parse_bhavcopy(_csv("24-Dec-2025"), date(2025, 12, 24)) == [("AAA", 55.1), ("BBB", 40.0)]

    def test_none_when_file_is_for_another_day(self):
        """Holiday URL served the previous day's file → reject whole file."""
        assert dh._parse_bhavcopy(_csv("24-Dec-2025"), date(2025, 12, 25)) is None

    def test_no_date_column_still_parses(self):
        text = "SYMBOL, SERIES, DELIV_PER\nAAA, EQ, 50"
        assert dh._parse_bhavcopy(text, date(2025, 12, 24)) == [("AAA", 50.0)]

    def test_bad_header_none(self):
        assert dh._parse_bhavcopy("FOO, BAR\n1, 2", date(2025, 12, 24)) is None

    def test_empty_none(self):
        assert dh._parse_bhavcopy("", date(2025, 12, 24)) is None


class TestSkipKnownHoliday:

    def test_known_holiday_skipped(self):
        assert dh._skip_date(date(2026, 12, 25)) is True   # Christmas (NSE_HOLIDAYS)
        assert dh._skip_date(date(2026, 11, 28)) is True   # Saturday
        assert dh._skip_date(date(2026, 11, 27)) is False  # Friday trading day


class TestPurgePhantomDays:

    def _seed(self, rows):
        with dh._get_conn() as conn:
            conn.executemany("INSERT INTO delivery_history (symbol, date, delivery_pct) VALUES (?, ?, ?)", rows)
            conn.executemany("INSERT INTO delivery_bulk_dates (date) VALUES (?)",
                             [(d,) for d in sorted({r[1] for r in rows})])

    def test_finds_and_deletes_exact_copy_day(self, tmp_db):
        self._seed([
            ("AAA", "2025-12-24", 55.1), ("BBB", "2025-12-24", 40.0),
            ("AAA", "2025-12-25", 55.1), ("BBB", "2025-12-25", 40.0),   # copy
            ("AAA", "2025-12-26", 60.0), ("BBB", "2025-12-26", 40.0),   # real (1 of 2 same)
        ])
        assert dh.find_phantom_delivery_days() == ["2025-12-25"]
        assert dh.purge_phantom_delivery_days(dry_run=True) == ["2025-12-25"]
        with dh._get_conn() as conn:
            assert conn.execute("SELECT COUNT(*) FROM delivery_history WHERE date='2025-12-25'").fetchone()[0] == 2
        dh.purge_phantom_delivery_days(dry_run=False)
        with dh._get_conn() as conn:
            assert conn.execute("SELECT COUNT(*) FROM delivery_history WHERE date='2025-12-25'").fetchone()[0] == 0
            assert conn.execute("SELECT COUNT(*) FROM delivery_bulk_dates WHERE date='2025-12-25'").fetchone()[0] == 0
            assert conn.execute("SELECT COUNT(*) FROM delivery_history").fetchone()[0] == 4


# ── P4-2: renamed symbols read their old name's delivery history ─────────────

class TestSymbolAliases:

    def _seed(self):
        rows = [("TATAMOTORS", f"2025-10-{d:02d}", 40.0 + d) for d in range(1, 24)]
        rows += [("TMPV", f"2025-10-{d:02d}", 50.0 + d) for d in range(24, 31)]
        with dh._get_conn() as conn:
            conn.executemany("INSERT INTO delivery_history (symbol, date, delivery_pct) VALUES (?, ?, ?)", rows)

    def test_alias_map(self):
        assert dh.SYMBOL_ALIASES["TMPV"] == "TATAMOTORS"
        assert dh.SYMBOL_ALIASES["ETERNAL"] == "ZOMATO"
        assert dh.SYMBOL_ALIASES["ICICILIFE"] == "ICICIPRULI"
        assert dh.SYMBOL_ALIASES["LTM"] == "LTIM"

    def test_new_name_reads_old_rows(self, tmp_db):
        self._seed()
        assert dh.get_historical_delivery("TMPV", date(2025, 10, 5)) == 45.0
        assert dh.get_historical_delivery("tmpv", date(2025, 10, 25)) == 75.0

    def test_zscore_baseline_spans_rename(self, tmp_db):
        self._seed()
        # 29 rows before 10-30 (22 old + 6 new + ...) → enough history; without alias only 6 → None
        assert dh.get_delivery_zscore_as_of("TMPV", date(2025, 10, 30), min_days=10) is not None
        assert dh.get_delivery_zscore_as_of("TATAMOTORS", date(2025, 10, 23), min_days=10) is not None

    def test_unrelated_symbol_unchanged(self, tmp_db):
        self._seed()
        assert dh.get_historical_delivery("RELIANCE", date(2025, 10, 5)) is None


# ── P4-4a: missing file on a trading day must be retried (not skipped forever) ──

class TestBulkRefreshMissingDay:

    def _run(self, monkeypatch, status):
        from unittest.mock import MagicMock
        monkeypatch.setattr(dh, "_now_ist", lambda: _ist(2026, 11, 27, 12, 0))  # Friday noon
        with dh._get_conn() as conn:
            conn.execute("INSERT INTO delivery_meta (key, value) VALUES ('last_refresh', '2026-11-26')")
        resp = MagicMock(status_code=status, text="")
        sess = MagicMock(); sess.get.return_value = resp
        monkeypatch.setattr("requests.Session", lambda: sess)
        dh.bulk_refresh_delivery()
        with dh._get_conn() as conn:
            return conn.execute("SELECT value FROM delivery_meta WHERE key='last_refresh'").fetchone()[0]

    def test_404_on_trading_day_keeps_last_refresh(self, tmp_db, monkeypatch):
        assert self._run(monkeypatch, 404) == "2026-11-26"

    def test_old_404_does_not_block_forever(self, tmp_db, monkeypatch):
        """Review fix #2: an unknown holiday / permanent archive gap > 7 days old must not
        hold last_refresh back forever (every scan would re-request it)."""
        from unittest.mock import MagicMock
        monkeypatch.setattr(dh, "_now_ist", lambda: _ist(2026, 11, 27, 12, 0))
        with dh._get_conn() as conn:
            conn.execute("INSERT INTO delivery_meta (key, value) VALUES ('last_refresh', '2026-11-02')")
            # recent days already done → only old dates get requested
            conn.executemany("INSERT INTO delivery_bulk_dates (date) VALUES (?)",
                             [(f"2026-11-{d:02d}",) for d in range(20, 27)])
        sess = MagicMock(); sess.get.return_value = MagicMock(status_code=404, text="")
        monkeypatch.setattr("requests.Session", lambda: sess)
        dh.bulk_refresh_delivery()
        with dh._get_conn() as conn:
            assert conn.execute("SELECT value FROM delivery_meta WHERE key='last_refresh'").fetchone()[0] == "2026-11-27"

    def test_network_error_keeps_last_refresh(self, tmp_db, monkeypatch):
        from unittest.mock import MagicMock
        monkeypatch.setattr(dh, "_now_ist", lambda: _ist(2026, 11, 27, 12, 0))
        with dh._get_conn() as conn:
            conn.execute("INSERT INTO delivery_meta (key, value) VALUES ('last_refresh', '2026-11-26')")
        sess = MagicMock()
        sess.get.side_effect = [MagicMock(), ConnectionError("down")]  # homepage ok, file fails
        monkeypatch.setattr("requests.Session", lambda: sess)
        dh.bulk_refresh_delivery()
        with dh._get_conn() as conn:
            assert conn.execute("SELECT value FROM delivery_meta WHERE key='last_refresh'").fetchone()[0] == "2026-11-26"


# ── Retention must cover the longest sim (3y + 90d baseline), or a live scan deletes sim data ──

def test_retention_covers_3y_sim():
    assert dh._DELIVERY_RETENTION_DAYS >= 3 * 365 + dh._DELIVERY_BASELINE_LOOKBACK_DAYS + 30



# ── Review fix #3: evening scans get the same day's delivery as the sim ───────

class TestRefreshEndDate:

    def test_before_6pm_stops_at_previous_trading_day(self):
        assert dh._refresh_end_date(_ist(2026, 11, 27, 16, 0)) == date(2026, 11, 26)

    def test_after_6pm_includes_today(self):
        assert dh._refresh_end_date(_ist(2026, 11, 27, 18, 30)) == date(2026, 11, 27)

    def test_weekend_is_friday(self):
        assert dh._refresh_end_date(_ist(2026, 11, 28, 20, 0)) == date(2026, 11, 27)

    def test_skips_holiday(self):
        assert dh._refresh_end_date(_ist(2026, 11, 25, 10, 0)) == date(2026, 11, 23)  # 24th Gurpurb


class TestRefreshNoNetworkWhenUpToDate:

    def test_all_done_makes_no_http_call(self, tmp_db, monkeypatch):
        from unittest.mock import MagicMock
        monkeypatch.setattr(dh, "_now_ist", lambda: _ist(2026, 11, 27, 20, 0))
        with dh._get_conn() as conn:
            conn.execute("INSERT INTO delivery_meta (key, value) VALUES ('last_refresh', '2026-11-26')")
            conn.executemany("INSERT INTO delivery_bulk_dates (date) VALUES (?)", [("2026-11-26",), ("2026-11-27",)])
        sess = MagicMock()
        monkeypatch.setattr("requests.Session", lambda: sess)
        assert dh.bulk_refresh_delivery() == 0
        sess.get.assert_not_called()

    def test_evening_fetches_today(self, tmp_db, monkeypatch):
        from unittest.mock import MagicMock
        monkeypatch.setattr(dh, "_now_ist", lambda: _ist(2026, 11, 27, 20, 0))
        with dh._get_conn() as conn:
            conn.execute("INSERT INTO delivery_meta (key, value) VALUES ('last_refresh', '2026-11-27')")
            conn.execute("INSERT INTO delivery_bulk_dates (date) VALUES ('2026-11-26')")
        sess = MagicMock(); sess.get.return_value = MagicMock(status_code=404, text="")
        monkeypatch.setattr("requests.Session", lambda: sess)
        dh.bulk_refresh_delivery()
        urls = [c.args[0] for c in sess.get.call_args_list]
        assert any("27112026" in u for u in urls)
