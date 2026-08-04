import os
import sqlite3
from datetime import date

import pytest

from src.data import fundamentals_archive as fa


@pytest.fixture(autouse=True)
def _isolated_db(tmp_path, monkeypatch):
    db_path = str(tmp_path / "test_fundamentals.db")
    monkeypatch.setattr(fa, "_DB_PATH", db_path)
    yield db_path


def test_store_and_get_metric_history_round_trip():
    fa.store_metric("TCS", "revenue", "annual", date(2023, 3, 31), 500000.0)
    fa.store_metric("TCS", "revenue", "annual", date(2024, 3, 31), 550000.0)

    rows = fa.get_metric_history("TCS", "revenue", "annual")

    assert rows == [
        (date(2023, 3, 31), 500000.0),
        (date(2024, 3, 31), 550000.0),
    ]


def test_store_metric_computes_disclosure_lag_by_default():
    fa.store_metric("TCS", "eps", "quarterly", date(2024, 6, 30), 12.5)

    with fa._get_conn() as conn:
        row = conn.execute(
            "SELECT disclosed_date FROM fundamentals_history WHERE symbol='TCS' AND metric='eps'"
        ).fetchone()

    assert row[0] == (date(2024, 6, 30) + __import__("datetime").timedelta(days=45)).isoformat()


def test_store_metric_is_idempotent():
    fa.store_metric("TCS", "revenue", "annual", date(2024, 3, 31), 550000.0)
    fa.store_metric("TCS", "revenue", "annual", date(2024, 3, 31), 999999.0)  # duplicate key, ignored

    rows = fa.get_metric_history("TCS", "revenue", "annual")
    assert rows == [(date(2024, 3, 31), 550000.0)]


def test_get_metric_history_respects_as_of_date_disclosure_lag():
    # period_end 2024-06-30 -> disclosed 2024-08-14 (45 days later)
    fa.store_metric("TCS", "eps", "quarterly", date(2024, 6, 30), 12.5)

    before_disclosure = fa.get_metric_history("TCS", "eps", "quarterly", as_of_date=date(2024, 7, 1))
    after_disclosure = fa.get_metric_history("TCS", "eps", "quarterly", as_of_date=date(2024, 8, 15))

    assert before_disclosure == []
    assert after_disclosure == [(date(2024, 6, 30), 12.5)]
