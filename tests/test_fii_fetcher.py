"""P0-7: FII history keyed by NSE's own trade date, not the scan date."""

import sqlite3
from datetime import date
from unittest.mock import MagicMock, patch

import pytest

import src.data.fii_fetcher as ff


class _NoCloseConn:
    """Wrap a shared in-memory connection; ignore close() so data survives calls."""
    def __init__(self, conn):
        self._c = conn
    def __getattr__(self, name):
        return getattr(self._c, name)
    def __enter__(self):
        return self._c.__enter__()
    def __exit__(self, *a):
        return self._c.__exit__(*a)
    def close(self):
        pass


@pytest.fixture
def db():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE fii_history (date TEXT PRIMARY KEY, fii_net REAL NOT NULL, dii_net REAL)")
    wrapped = _NoCloseConn(conn)
    with patch("src.storage.database.get_db", return_value=wrapped):
        yield conn


@pytest.fixture(autouse=True)
def reset_cache():
    ff._fii_cache = None
    yield
    ff._fii_cache = None


def _nse_payload(d="06-Nov-2026", fii="7212.22", dii="-7172.53"):
    return [
        {"category": "DII", "date": d, "netValue": dii},
        {"category": "FII/FPI", "date": d, "netValue": fii},
    ]


def _session(payload):
    s = MagicMock()
    r = MagicMock()
    r.json.return_value = payload
    r.raise_for_status.return_value = None
    s.get.return_value = r
    return s


def _rows(db):
    return [tuple(r) for r in db.execute("SELECT date, fii_net, dii_net FROM fii_history ORDER BY date")]


class TestStoreUsesNseDate:
    def test_sunday_scan_stores_friday_row(self, db):
        """Bug: stored date.today() → Sunday row. Must store NSE's trade date."""
        with patch.object(ff, "_get_session", return_value=_session(_nse_payload("06-Nov-2026"))):
            ff.store_fii_today()
        assert _rows(db) == [("2026-11-06", 7212.22, -7172.53)]

    def test_repeat_scans_one_row(self, db):
        with patch.object(ff, "_get_session", return_value=_session(_nse_payload("06-Nov-2026"))):
            ff.store_fii_today()
            ff._fii_cache = None
            ff.store_fii_today()
        assert len(_rows(db)) == 1

    def test_cache_hit_keeps_dii_and_date(self, db):
        """Bug: cache path returned dii_net=None and date=today."""
        with patch.object(ff, "_get_session", return_value=_session(_nse_payload("06-Nov-2026"))):
            first = ff.fetch_latest_fii()
            second = ff.fetch_latest_fii()   # cache hit
        assert second == first
        assert second["dii_net"] == -7172.53
        assert second["date"] == "2026-11-06"

    def test_unparseable_date_not_stored(self, db):
        with patch.object(ff, "_get_session", return_value=_session(_nse_payload("garbage"))):
            assert ff.store_fii_today() is None
        assert _rows(db) == []


class TestSignalWindowByDate:
    def _insert(self, db, rows):
        db.executemany("INSERT INTO fii_history VALUES (?,?,?)", rows)
        db.commit()

    def test_stale_history_neutral(self, db):
        """Newest row > 4 days old → no signal (don't warn on old data)."""
        self._insert(db, [("2026-10-20", -100, 0), ("2026-10-21", -100, 0), ("2026-10-22", -100, 0),
                          ("2026-10-23", -100, 0), ("2026-10-26", -100, 0)])
        with patch.object(ff, "_today", return_value=date(2026, 11, 9)):
            sig = ff.get_fii_signal(5)
        assert sig["penalty"] == 0 and sig["net_5d"] is None

    def test_net_5d_uses_only_recent_window(self, db):
        """Bug: 'last 5 rows' spanned 17 days. Only rows within the window count."""
        self._insert(db, [("2026-10-16", -5000, 0), ("2026-10-23", -5000, 0),
                          ("2026-11-05", 100, 0), ("2026-11-06", 200, 0), ("2026-11-09", 300, 0)])
        with patch.object(ff, "_today", return_value=date(2026, 11, 9)):
            sig = ff.get_fii_signal(5)
        assert sig["net_5d"] == pytest.approx(600)

    def test_selling_streak_recent(self, db):
        self._insert(db, [("2026-11-03", -10, 0), ("2026-11-04", -10, 0), ("2026-11-05", -10, 0),
                          ("2026-11-06", -10, 0), ("2026-11-09", -10, 0)])
        with patch.object(ff, "_today", return_value=date(2026, 11, 9)):
            sig = ff.get_fii_signal(5)
        assert sig["consecutive_selling"] == 5 and sig["penalty"] < 0
