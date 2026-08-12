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


_ANNUAL_TABLE_HTML = """
<html><body>
<table>
  <tr><th></th><th>Mar 2023</th><th>Mar 2024</th><th>TTM</th></tr>
  <tr><td class="text">Sales</td><td>450000</td><td>500000</td><td>510000</td></tr>
  <tr><td class="text">OPM %</td><td>24</td><td>25</td><td>25</td></tr>
  <tr><td class="text">Net Profit</td><td>90000</td><td>100000</td><td>102000</td></tr>
  <tr><td class="text">EPS in Rs</td><td>24.5</td><td>27.2</td><td>27.9</td></tr>
</table>
<table>
  <tr><th></th><th>Mar 2023</th><th>Mar 2024</th></tr>
  <tr><td class="text">Equity Capital</td><td>365</td><td>365</td></tr>
  <tr><td class="text">Reserves</td><td>80000</td><td>90000</td></tr>
  <tr><td class="text">Borrowings</td><td>15000</td><td>12000</td></tr>
</table>
</body></html>
"""


def test_parse_period_label_returns_month_end_date():
    assert fa._parse_period_label("Mar 2024") == date(2024, 3, 31)
    assert fa._parse_period_label("Jun 2024") == date(2024, 6, 30)
    assert fa._parse_period_label("TTM") is None


def test_extract_table_row_finds_full_series():
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(_ANNUAL_TABLE_HTML, "html.parser")

    periods, values = fa._extract_table_row(soup, "Sales")

    assert periods == ["Mar 2023", "Mar 2024", "TTM"]
    assert values == [450000.0, 500000.0, 510000.0]


def test_scrape_annual_financials_returns_all_metrics_excluding_ttm():
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(_ANNUAL_TABLE_HTML, "html.parser")

    rows = fa._scrape_annual_financials(soup)

    by_metric = {}
    for r in rows:
        by_metric.setdefault(r["metric"], []).append((r["period_end"], r["value"]))

    assert by_metric["revenue"] == [(date(2023, 3, 31), 450000.0), (date(2024, 3, 31), 500000.0)]
    assert by_metric["net_profit"] == [(date(2023, 3, 31), 90000.0), (date(2024, 3, 31), 100000.0)]
    assert by_metric["opm_pct"] == [(date(2023, 3, 31), 24.0), (date(2024, 3, 31), 25.0)]
    assert by_metric["eps"] == [(date(2023, 3, 31), 24.5), (date(2024, 3, 31), 27.2)]
    assert by_metric["equity_capital"] == [(date(2023, 3, 31), 365.0), (date(2024, 3, 31), 365.0)]
    assert by_metric["reserves"] == [(date(2023, 3, 31), 80000.0), (date(2024, 3, 31), 90000.0)]
    assert by_metric["borrowings"] == [(date(2023, 3, 31), 15000.0), (date(2024, 3, 31), 12000.0)]
    # "TTM" column must never produce a period_end
    assert all(r["period_end"] != None for r in rows)
    assert len(by_metric["revenue"]) == 2  # TTM column dropped, not 3
