import os
import sqlite3
from datetime import date, timedelta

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
    # explicit overwrite=False must behave identically to omitting it (Finding 2 default)
    fa.store_metric("TCS", "revenue", "annual", date(2024, 3, 31), 111111.0, overwrite=False)

    rows = fa.get_metric_history("TCS", "revenue", "annual")
    assert rows == [(date(2024, 3, 31), 550000.0)]


def test_store_metric_overwrite_true_replaces_existing_row():
    """Finding 2: INSERT OR IGNORE made the archive write-once — a row written wrong by a
    scraper bug could never be corrected. overwrite=True is the repair path."""
    fa.store_metric("TCS", "revenue", "annual", date(2024, 3, 31), 550000.0)
    fa.store_metric("TCS", "revenue", "annual", date(2024, 3, 31), 999999.0, overwrite=True)

    assert fa.get_metric_history("TCS", "revenue", "annual") == [(date(2024, 3, 31), 999999.0)]


def test_store_metric_overwrite_true_also_replaces_disclosed_date():
    fa.store_metric("TCS", "revenue", "annual", date(2024, 3, 31), 550000.0)
    fa.store_metric(
        "TCS", "revenue", "annual", date(2024, 3, 31), 550000.0,
        disclosed_date=date(2024, 4, 10), overwrite=True,
    )

    with fa._get_conn() as conn:
        disclosed = conn.execute(
            "SELECT disclosed_date FROM fundamentals_history WHERE symbol='TCS' AND metric='revenue'"
        ).fetchone()[0]
    assert disclosed == "2024-04-10"

    # and exactly one row survives — REPLACE must not duplicate the unique key
    with fa._get_conn() as conn:
        count = conn.execute(
            "SELECT COUNT(*) FROM fundamentals_history WHERE symbol='TCS' AND metric='revenue'"
        ).fetchone()[0]
    assert count == 1


def test_get_metric_history_respects_as_of_date_disclosure_lag():
    # period_end 2024-06-30 -> disclosed 2024-08-14 (45 days later)
    fa.store_metric("TCS", "eps", "quarterly", date(2024, 6, 30), 12.5)

    before_disclosure = fa.get_metric_history("TCS", "eps", "quarterly", as_of_date=date(2024, 7, 1))
    after_disclosure = fa.get_metric_history("TCS", "eps", "quarterly", as_of_date=date(2024, 8, 15))

    assert before_disclosure == []
    assert after_disclosure == [(date(2024, 6, 30), 12.5)]


# Fixtures mirror the real Screener.in DOM: every table lives inside its own section
# wrapper div (#profit-loss, #balance-sheet, #quarters, #shareholding). This matters
# because _extract_table_row now fails CLOSED when a named section is absent — a fixture
# without the wrapper would exercise a fallback path that no longer exists rather than
# the real scraping path.
_ANNUAL_TABLE_HTML = """
<html><body>
<div id="profit-loss">
<table>
  <tr><th></th><th>Mar 2023</th><th>Mar 2024</th><th>TTM</th></tr>
  <tr><td class="text">Sales</td><td>450000</td><td>500000</td><td>510000</td></tr>
  <tr><td class="text">OPM %</td><td>24</td><td>25</td><td>25</td></tr>
  <tr><td class="text">Net Profit</td><td>90000</td><td>100000</td><td>102000</td></tr>
  <tr><td class="text">EPS in Rs</td><td>24.5</td><td>27.2</td><td>27.9</td></tr>
</table>
</div>
<div id="balance-sheet">
<table>
  <tr><th></th><th>Mar 2023</th><th>Mar 2024</th></tr>
  <tr><td class="text">Equity Capital</td><td>365</td><td>365</td></tr>
  <tr><td class="text">Reserves</td><td>80000</td><td>90000</td></tr>
  <tr><td class="text">Borrowings</td><td>15000</td><td>12000</td></tr>
</table>
</div>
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


# Real Screener.in pages put "Quarterly Results" and "Profit & Loss" (annual) tables on the
# SAME page, sharing identical row labels ("Sales", "Net Profit", etc.). Task 6 fetches one
# full-page soup and reuses it across scrapers, so an unscoped _extract_table_row can silently
# harvest quarterly numbers into the annual archive. This fixture reproduces that DOM shape:
# quarterly section appears BEFORE the annual section, so an unscoped search would grab the
# quarterly row first.
_MIXED_QUARTERLY_AND_ANNUAL_HTML = """
<html><body>
<div id="quarters">
<table>
  <tr><th></th><th>Jun 2024</th><th>Sep 2024</th></tr>
  <tr><td class="text">Sales</td><td>120000</td><td>130000</td></tr>
</table>
</div>
<div id="profit-loss">
<table>
  <tr><th></th><th>Mar 2023</th><th>Mar 2024</th></tr>
  <tr><td class="text">Sales</td><td>450000</td><td>500000</td></tr>
</table>
</div>
</body></html>
"""


def test_extract_table_row_scoped_to_section_ignores_other_sections():
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(_MIXED_QUARTERLY_AND_ANNUAL_HTML, "html.parser")

    periods, values = fa._extract_table_row(soup, "Sales", section_id="profit-loss")

    # Must return ONLY the annual periods/values from the profit-loss section — not the
    # quarterly ones from the (earlier, in DOM order) quarters section.
    assert periods == ["Mar 2023", "Mar 2024"]
    assert values == [450000.0, 500000.0]


def test_extract_table_row_fails_closed_when_named_section_is_absent():
    """Finding 3: section-scoping must fail CLOSED. Previously _scoped_soup fell back to
    the whole page when the named section was missing, so a renamed/absent Screener.in
    section id meant quarterly numbers got silently archived as annual ones. A section
    that was asked for but isn't there = row genuinely unavailable -> None."""
    from bs4 import BeautifulSoup
    # only a #quarters section exists; #profit-loss is absent
    html = """
    <html><body>
    <div id="quarters">
    <table>
      <tr><th></th><th>Jun 2024</th><th>Sep 2024</th></tr>
      <tr><td class="text">Sales</td><td>120000</td><td>130000</td></tr>
    </table>
    </div>
    </body></html>
    """
    soup = BeautifulSoup(html, "html.parser")

    assert fa._scoped_soup(soup, "profit-loss") is None
    # must NOT fall back to the quarterly row that IS present elsewhere on the page
    assert fa._extract_table_row(soup, "Sales", section_id="profit-loss") is None


def test_extract_table_row_with_no_section_id_argument_searches_whole_soup():
    """The section_id-not-given path is semantically different from "section given but
    missing" and is intentionally preserved: callers that don't scope at all still get a
    whole-soup search (first match in DOM order — the quarterly row here)."""
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(_MIXED_QUARTERLY_AND_ANNUAL_HTML, "html.parser")

    periods, values = fa._extract_table_row(soup, "Sales")

    assert periods == ["Jun 2024", "Sep 2024"]
    assert values == [120000.0, 130000.0]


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


_QUARTERLY_TABLE_HTML = """
<html><body>
<div id="quarters">
<table>
  <tr><th></th><th>Jun 2023</th><th>Sep 2023</th><th>Dec 2023</th><th>Mar 2024</th></tr>
  <tr><td class="text">Sales</td><td>110000</td><td>115000</td><td>120000</td><td>125000</td></tr>
  <tr><td class="text">EPS in Rs</td><td>6.1</td><td>6.4</td><td>6.7</td><td>6.9</td></tr>
</table>
</div>
</body></html>
"""


def test_scrape_quarterly_eps_returns_one_row_per_quarter():
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(_QUARTERLY_TABLE_HTML, "html.parser")

    rows = fa._scrape_quarterly_eps(soup)

    assert rows == [
        {"metric": "eps", "period_type": "quarterly", "period_end": date(2023, 6, 30), "value": 6.1},
        {"metric": "eps", "period_type": "quarterly", "period_end": date(2023, 9, 30), "value": 6.4},
        {"metric": "eps", "period_type": "quarterly", "period_end": date(2023, 12, 31), "value": 6.7},
        {"metric": "eps", "period_type": "quarterly", "period_end": date(2024, 3, 31), "value": 6.9},
    ]


_SHAREHOLDING_TABLE_HTML = """
<html><body>
<div id="shareholding">
<table>
  <tr><th></th><th>Sep 2023</th><th>Dec 2023</th><th>Mar 2024</th></tr>
  <tr><td class="text">Promoters</td><td>55.20</td><td>55.20</td><td>54.80</td></tr>
  <tr><td class="text">FIIs</td><td>18.10</td><td>18.50</td><td>19.00</td></tr>
  <tr><td class="text">DIIs</td><td>12.30</td><td>12.10</td><td>12.40</td></tr>
  <tr><td class="text">Public</td><td>14.40</td><td>14.20</td><td>13.80</td></tr>
</table>
</div>
</body></html>
"""


def test_scrape_shareholding_returns_all_four_categories():
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(_SHAREHOLDING_TABLE_HTML, "html.parser")

    rows = fa._scrape_shareholding(soup)
    by_metric = {}
    for r in rows:
        by_metric.setdefault(r["metric"], []).append((r["period_end"], r["value"]))

    assert by_metric["promoter_pct"] == [
        (date(2023, 9, 30), 55.2), (date(2023, 12, 31), 55.2), (date(2024, 3, 31), 54.8)
    ]
    assert by_metric["fii_pct"][-1] == (date(2024, 3, 31), 19.0)
    assert by_metric["dii_pct"][-1] == (date(2024, 3, 31), 12.4)
    assert by_metric["public_pct"][-1] == (date(2024, 3, 31), 13.8)
    assert all(r["period_type"] == "quarterly" for r in rows)


_RATIOS_HTML = """
<html><body>
<ul class="company-ratios">
  <li><span class="name">Stock P/E</span><span class="value">28.5</span></li>
  <li><span class="name">Dividend Yield</span><span class="value">1.2%</span></li>
  <li><span class="name">Dividend Payout %</span><span class="value">35.4%</span></li>
</ul>
</body></html>
"""


def test_scrape_dividend_payout_reads_ratios_block():
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(_RATIOS_HTML, "html.parser")

    row = fa._scrape_dividend_payout(soup, scrape_date=date(2026, 8, 4))

    assert row == {
        "metric": "dividend_payout_pct",
        "period_type": "snapshot",
        "period_end": date(2026, 8, 4),
        "value": 35.4,
    }


def test_scrape_dividend_payout_returns_none_when_missing():
    from bs4 import BeautifulSoup
    soup = BeautifulSoup("<html><body><ul class='company-ratios'></ul></body></html>", "html.parser")

    assert fa._scrape_dividend_payout(soup, scrape_date=date(2026, 8, 4)) is None


def test_backfill_symbol_stores_rows_from_all_scrapers(monkeypatch):
    from bs4 import BeautifulSoup
    combined_html = _ANNUAL_TABLE_HTML + _QUARTERLY_TABLE_HTML + _SHAREHOLDING_TABLE_HTML + _RATIOS_HTML
    fake_soup = BeautifulSoup(combined_html, "html.parser")
    monkeypatch.setattr(fa, "_fetch_screener_page", lambda symbol: fake_soup)

    stored = fa.backfill_symbol("TCS")

    assert stored > 0
    # Now that every fixture carries its real section wrapper div (Finding 3), this
    # genuinely proves "one unscoped full-page soup is safe because each scraper
    # self-scopes" — the annual scrape must return the #profit-loss numbers, never the
    # identically-labelled #quarters "Sales" row.
    revenue_rows = fa.get_metric_history("TCS", "revenue", "annual")
    assert revenue_rows == [(date(2023, 3, 31), 450000.0), (date(2024, 3, 31), 500000.0)]
    # annual EPS from #profit-loss, quarterly EPS from #quarters — separate period_types
    assert fa.get_metric_history("TCS", "eps", "annual") == [
        (date(2023, 3, 31), 24.5), (date(2024, 3, 31), 27.2)
    ]
    assert len(fa.get_metric_history("TCS", "eps", "quarterly")) == 4
    promoter_rows = fa.get_metric_history("TCS", "promoter_pct", "quarterly")
    assert len(promoter_rows) == 3

    with fa._get_conn() as conn:
        meta = conn.execute(
            "SELECT last_backfill_date FROM fundamentals_archive_meta WHERE symbol='TCS'"
        ).fetchone()
    assert meta is not None


def test_backfill_symbol_snapshot_rows_are_immediately_queryable(monkeypatch):
    """Finding 1: a 'snapshot' row's period_end IS the scrape date — the value was
    publicly visible that same day (scraped live off the ratios block, no SEBI filing
    lag applies), so it must be readable as-of the scrape date itself rather than being
    artificially delayed DISCLOSURE_LAG_DAYS like a period-labelled filing."""
    from bs4 import BeautifulSoup
    combined_html = _ANNUAL_TABLE_HTML + _RATIOS_HTML
    fake_soup = BeautifulSoup(combined_html, "html.parser")
    monkeypatch.setattr(fa, "_fetch_screener_page", lambda symbol: fake_soup)

    fa.backfill_symbol("TCS")

    scrape_date = date.today()
    snapshot_rows = fa.get_metric_history(
        "TCS", "dividend_payout_pct", "snapshot", as_of_date=scrape_date
    )
    assert snapshot_rows == [(scrape_date, 35.4)]

    with fa._get_conn() as conn:
        disclosed = conn.execute(
            "SELECT disclosed_date FROM fundamentals_history "
            "WHERE symbol='TCS' AND metric='dividend_payout_pct'"
        ).fetchone()[0]
    assert disclosed == scrape_date.isoformat()  # no 45d lag applied


def test_backfill_symbol_non_snapshot_rows_still_carry_disclosure_lag(monkeypatch):
    """Finding 1 guard: only 'snapshot' rows skip the lag — annual/quarterly rows must
    keep the conservative period_end + 45d disclosed_date."""
    from bs4 import BeautifulSoup
    combined_html = _ANNUAL_TABLE_HTML + _QUARTERLY_TABLE_HTML + _RATIOS_HTML
    fake_soup = BeautifulSoup(combined_html, "html.parser")
    monkeypatch.setattr(fa, "_fetch_screener_page", lambda symbol: fake_soup)

    fa.backfill_symbol("TCS")

    # Mar-2024 annual revenue -> disclosed 2024-05-15, still invisible on 2024-04-01
    # (the Mar-2023 row, disclosed 2023-05-15, is legitimately visible by then)
    assert fa.get_metric_history("TCS", "revenue", "annual", as_of_date=date(2024, 4, 1)) == [
        (date(2023, 3, 31), 450000.0),
    ]
    assert fa.get_metric_history("TCS", "revenue", "annual", as_of_date=date(2024, 5, 15)) == [
        (date(2023, 3, 31), 450000.0),
        (date(2024, 3, 31), 500000.0),
    ]

    with fa._get_conn() as conn:
        disclosed = conn.execute(
            "SELECT disclosed_date FROM fundamentals_history "
            "WHERE symbol='TCS' AND metric='revenue' AND period_end='2024-03-31'"
        ).fetchone()[0]
    assert disclosed == (date(2024, 3, 31) + timedelta(days=fa.DISCLOSURE_LAG_DAYS)).isoformat()


def test_backfill_symbol_returns_zero_when_page_fetch_fails(monkeypatch):
    monkeypatch.setattr(fa, "_fetch_screener_page", lambda symbol: None)

    assert fa.backfill_symbol("UNKNOWNSYM") == 0


def test_backfill_symbol_does_not_mark_backfilled_when_page_parses_but_zero_rows_scraped(monkeypatch):
    # Finding 8: a page that fetches fine but yields 0 rows from every scraper (e.g.
    # Screener.in renamed a section id) must NOT stamp fundamentals_archive_meta or be
    # counted as processed -- it needs to keep retrying daily, not silently go quiet.
    from bs4 import BeautifulSoup
    empty_soup = BeautifulSoup("<html><body>no matching sections here</body></html>", "html.parser")
    monkeypatch.setattr(fa, "_fetch_screener_page", lambda symbol: empty_soup)

    assert fa.backfill_symbol("BROKENSCRAPE") == 0

    with fa._get_conn() as conn:
        meta = conn.execute(
            "SELECT last_backfill_date FROM fundamentals_archive_meta WHERE symbol='BROKENSCRAPE'"
        ).fetchone()
    assert meta is None


class _FakeIndexFetcher:
    def __init__(self, caps: dict):
        self._caps = caps

    def classify_market_cap(self, symbol: str) -> str:
        return self._caps.get(symbol.upper(), "small_cap")


def test_backfill_universe_skips_small_caps_and_aggregates(monkeypatch):
    monkeypatch.setattr(fa, "backfill_symbol", lambda s: {"TCS": 20, "INFY": 15}.get(s, 0))
    monkeypatch.setattr(fa, "_sleep", lambda seconds: None)  # no real delay in tests

    fake_fetcher = _FakeIndexFetcher({"TCS": "large_cap", "INFY": "mid_cap", "PENNY": "small_cap"})

    result = fa.backfill_universe(["TCS", "INFY", "PENNY"], index_fetcher=fake_fetcher, delay_seconds=0)

    assert result["symbols_processed"] == 2
    assert result["symbols_skipped_small_cap"] == 1
    assert result["total_rows"] == 35
    assert result["symbols_failed"] == []


def test_backfill_universe_skips_symbols_already_backfilled_today(monkeypatch):
    calls = []

    def fake_backfill(symbol):
        calls.append(symbol)
        return 5

    monkeypatch.setattr(fa, "backfill_symbol", fake_backfill)
    monkeypatch.setattr(fa, "_sleep", lambda seconds: None)

    with fa._get_conn() as conn:
        conn.execute(
            "INSERT INTO fundamentals_archive_meta (symbol, last_backfill_date) VALUES (?, ?)",
            ("TCS", date.today().isoformat()),
        )

    fake_fetcher = _FakeIndexFetcher({"TCS": "large_cap", "INFY": "large_cap"})
    result = fa.backfill_universe(["TCS", "INFY"], index_fetcher=fake_fetcher, delay_seconds=0)

    assert calls == ["INFY"]  # TCS skipped, already done today
    assert result["symbols_skipped_already_done_today"] == 1


import pandas as pd


def test_get_ttm_eps_as_of_sums_last_four_disclosed_quarters():
    # 5 quarters stored; disclosed dates = period_end + 45d
    for period_end, eps in [
        (date(2023, 6, 30), 6.0),
        (date(2023, 9, 30), 6.1),
        (date(2023, 12, 31), 6.2),
        (date(2024, 3, 31), 6.3),
        (date(2024, 6, 30), 6.4),
    ]:
        fa.store_metric("TCS", "eps", "quarterly", period_end, eps)

    # as_of just after Mar-2024 quarter discloses (2024-03-31 + 45d = 2024-05-15),
    # but BEFORE Jun-2024 quarter discloses (2024-06-30 + 45d = 2024-08-14) —
    # TTM should be the four quarters ending Mar 2024, not include Jun 2024.
    ttm = fa.get_ttm_eps_as_of("TCS", as_of_date=date(2024, 6, 1))

    assert ttm == pytest.approx(6.0 + 6.1 + 6.2 + 6.3)


def test_get_ttm_eps_as_of_returns_none_with_fewer_than_four_quarters():
    fa.store_metric("INFY", "eps", "quarterly", date(2024, 3, 31), 5.0)

    assert fa.get_ttm_eps_as_of("INFY", as_of_date=date(2024, 6, 1)) is None


def test_compute_pe_history_stores_pe_per_trading_day():
    for period_end, eps in [
        (date(2023, 6, 30), 6.0), (date(2023, 9, 30), 6.1),
        (date(2023, 12, 31), 6.2), (date(2024, 3, 31), 6.3),
    ]:
        fa.store_metric("TCS", "eps", "quarterly", period_end, eps)

    idx = pd.date_range("2024-06-01", periods=3, freq="B")
    ohlcv_df = pd.DataFrame({"Close": [3000.0, 3010.0, 3020.0]}, index=idx)

    stored = fa.compute_pe_history("TCS", ohlcv_df)

    assert stored == 3
    pe_rows = fa.get_metric_history("TCS", "pe", "daily")
    assert len(pe_rows) == 3
    expected_ttm = 6.0 + 6.1 + 6.2 + 6.3
    assert pe_rows[0][1] == pytest.approx(3000.0 / expected_ttm)


def test_compute_pe_history_skips_days_with_no_ttm_eps():
    idx = pd.date_range("2024-06-01", periods=2, freq="B")
    ohlcv_df = pd.DataFrame({"Close": [100.0, 101.0]}, index=idx)

    stored = fa.compute_pe_history("NOEPSDATA", ohlcv_df)

    assert stored == 0


def test_get_pe_as_of_returns_latest_stored_value():
    fa.store_metric("TCS", "pe", "daily", date(2024, 6, 3), 27.5, disclosed_date=date(2024, 6, 3))
    fa.store_metric("TCS", "pe", "daily", date(2024, 6, 4), 27.8, disclosed_date=date(2024, 6, 4))

    assert fa.get_pe_as_of("TCS", as_of_date=date(2024, 6, 4)) == pytest.approx(27.8)
    assert fa.get_pe_as_of("TCS", as_of_date=date(2024, 6, 3)) == pytest.approx(27.5)
    assert fa.get_pe_as_of("TCS", as_of_date=date(2024, 6, 2)) is None


def test_get_pe_history_as_of_returns_values_respecting_disclosure_and_lookback():
    """Finding 7: passes_valuation_check needs the full PE history list, but the archive
    only exposed the latest scalar via get_pe_as_of."""
    for day, pe in [
        (date(2024, 6, 3), 27.5),
        (date(2024, 6, 4), 27.8),
        (date(2024, 6, 5), 28.1),
        (date(2024, 6, 6), 28.4),
    ]:
        fa.store_metric("TCS", "pe", "daily", day, pe, disclosed_date=day)

    # oldest -> newest, values only
    assert fa.get_pe_history_as_of("TCS", as_of_date=date(2024, 6, 6)) == [27.5, 27.8, 28.1, 28.4]
    # as_of filtering: nothing disclosed after the cutoff leaks in
    assert fa.get_pe_history_as_of("TCS", as_of_date=date(2024, 6, 4)) == [27.5, 27.8]
    # lookback_days truncates to the most recent N
    assert fa.get_pe_history_as_of("TCS", as_of_date=date(2024, 6, 6), lookback_days=2) == [28.1, 28.4]
    # lookback longer than the available history is harmless
    assert fa.get_pe_history_as_of("TCS", as_of_date=date(2024, 6, 6), lookback_days=99) == [
        27.5, 27.8, 28.1, 28.4
    ]
    # unknown symbol -> empty, fail-open
    assert fa.get_pe_history_as_of("NOSUCHSYM", as_of_date=date(2024, 6, 6)) == []


def test_build_quality_inputs_pivots_archive_rows_into_scorer_shape():
    """Finding 7: the shared archive -> scorer adapter, so Phase 2's orchestrator and any
    backtester don't each reimplement the pivot."""
    for period_end, rev, np_, opm, eps, borrow, eq, res in [
        (date(2023, 3, 31), 450000, 90000, 24.0, 24.5, 15000, 365, 80000),
        (date(2024, 3, 31), 500000, 100000, 25.0, 27.2, 12000, 365, 90000),
    ]:
        fa.store_metric("TCS", "revenue", "annual", period_end, rev)
        fa.store_metric("TCS", "net_profit", "annual", period_end, np_)
        fa.store_metric("TCS", "opm_pct", "annual", period_end, opm)
        fa.store_metric("TCS", "eps", "annual", period_end, eps)
        fa.store_metric("TCS", "borrowings", "annual", period_end, borrow)
        fa.store_metric("TCS", "equity_capital", "annual", period_end, eq)
        fa.store_metric("TCS", "reserves", "annual", period_end, res)
    fa.store_metric("TCS", "pe", "daily", date(2024, 5, 31), 22.0, disclosed_date=date(2024, 5, 31))

    inputs = fa.build_quality_inputs("TCS", as_of_date=date(2024, 6, 1), sector_pe_avg=25.0)

    assert [f.period_end for f in inputs.annual_history] == [date(2023, 3, 31), date(2024, 3, 31)]
    latest = inputs.annual_history[-1]
    assert (latest.revenue, latest.net_profit, latest.opm_pct) == (500000.0, 100000.0, 25.0)
    assert (latest.eps, latest.borrowings) == (27.2, 12000.0)
    assert (latest.equity_capital, latest.reserves) == (365.0, 90000.0)
    assert inputs.current_pe == 22.0
    assert inputs.own_pe_history == [22.0]
    assert inputs.sector_pe_avg == 25.0  # caller-supplied; the archive never derives it


def test_build_quality_inputs_is_point_in_time_and_fails_open_when_empty():
    fa.store_metric("TCS", "revenue", "annual", date(2024, 3, 31), 500000.0)

    # Mar-2024 discloses 2024-05-15 — invisible on 2024-04-01
    early = fa.build_quality_inputs("TCS", as_of_date=date(2024, 4, 1))
    assert early.annual_history == []
    assert early.current_pe is None
    assert early.own_pe_history == []
    assert early.sector_pe_avg is None

    later = fa.build_quality_inputs("TCS", as_of_date=date(2024, 5, 15))
    assert [f.period_end for f in later.annual_history] == [date(2024, 3, 31)]
    # metrics that were never archived come through as None, not as fabricated zeros
    assert later.annual_history[0].eps is None
    assert later.annual_history[0].borrowings is None


def test_compute_pe_history_skips_nan_close_values():
    """Regression: guard against NaN Close from yfinance data glitches (same bug class as
    accuracy_tracker.py Gotcha #9). A NaN Close should be skipped, not stored as NaN PE."""
    for period_end, eps in [
        (date(2023, 6, 30), 6.0), (date(2023, 9, 30), 6.1),
        (date(2023, 12, 31), 6.2), (date(2024, 3, 31), 6.3),
    ]:
        fa.store_metric("INFY", "eps", "quarterly", period_end, eps)

    # DataFrame with valid, NaN, and valid Close prices
    idx = pd.date_range("2024-06-01", periods=3, freq="B")
    ohlcv_df = pd.DataFrame({"Close": [3000.0, float('nan'), 3020.0]}, index=idx)

    stored = fa.compute_pe_history("INFY", ohlcv_df)

    # Only 2 rows with valid Close should be stored, NaN row should be skipped
    assert stored == 2
    pe_rows = fa.get_metric_history("INFY", "pe", "daily")
    assert len(pe_rows) == 2
    # Verify the stored PE values correspond to the valid Close prices
    expected_ttm = 6.0 + 6.1 + 6.2 + 6.3
    assert pe_rows[0][1] == pytest.approx(3000.0 / expected_ttm)  # First row
    assert pe_rows[1][1] == pytest.approx(3020.0 / expected_ttm)  # Third row
