# Long-Term Investment Screener — Phase 1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the point-in-time fundamentals archive and the two-stage (quality-gate +
percentile-rank) scoring engine that will power the new long-term investment screener,
per `docs/superpowers/specs/2026-08-04-long-term-investment-screener-design.md`.

**Architecture:** A new data-archive module (`src/data/fundamentals_archive.py`) scrapes
Screener.in's full historical tables (not just the latest column, unlike the existing
`fundamentals_fetcher.py`) and stores dated rows in a new SQLite table, with a
disclosure-date lag so later backtesting never looks ahead. A new stateless scoring
module (`src/core/scoring_investment.py`) consumes pre-fetched dataclasses — never touches
the DB or network itself — and implements Stage 1 (pass/fail quality gate) and Stage 2
(percentile-rank entry-timing confidence).

**Tech Stack:** Python, sqlite3 (raw, no ORM — matches `delivery_history.py`), BeautifulSoup4
+ requests (matches `fundamentals_fetcher.py`), pandas, pytest.

## Global Constraints

- Stateless scoring: `scoring_investment.py` must have zero external calls or side effects
  — inputs in, scores out. All I/O lives in `fundamentals_archive.py`.
- Config-driven: every threshold/weight goes in `config.py`, not hardcoded.
- Fail-open: missing data (thin PE history, no sector PE, no shareholding data) skips that
  specific check rather than failing the whole gate or crashing.
- Disclosure-date lag: quarterly/annual fundamentals are not "known" until
  `period_end + 45 days` (SEBI filing deadline) — every point-in-time read must respect
  this to avoid look-ahead bias in later backtesting.
- Market-cap scope: large-cap + mid-cap only (`classify_market_cap()` in
  `src/data/index_fetcher.py`) — small-caps excluded from backfill.
- Out of scope for this plan: CLI wiring, `investment_screener.py` orchestrator, cron/Telegram,
  averaging-down redesign, deleting old `scoring_long.py` (all Phase 2-4, per the design doc).

---

## File Structure

```
config.py                              — MODIFY: add Investment Mode (Phase 1) section
src/storage/database.py                — no change (fundamentals_archive.py owns its own
                                          table, matching delivery_history.py's convention)
src/data/fundamentals_archive.py       — CREATE: DB schema, scrapers, backfill, point-in-time queries
src/core/scoring_investment.py         — CREATE: stateless Stage 1 + Stage 2 scorers
tests/test_fundamentals_archive.py     — CREATE
tests/test_scoring_investment.py       — CREATE
```

---

### Task 1: Fundamentals history schema + store/query primitives

**Files:**
- Create: `src/data/fundamentals_archive.py`
- Test: `tests/test_fundamentals_archive.py`

**Interfaces:**
- Produces: `_get_conn() -> sqlite3.Connection`, `store_metric(symbol: str, metric: str,
  period_type: str, period_end: date, value: float, disclosed_date: Optional[date] = None) -> None`,
  `get_metric_history(symbol: str, metric: str, period_type: str, as_of_date: Optional[date] = None) -> list[tuple[date, float]]`,
  constant `DISCLOSURE_LAG_DAYS = 45`

- [ ] **Step 1: Write the failing test for schema + store/query round-trip**

```python
# tests/test_fundamentals_archive.py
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
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_fundamentals_archive.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'src.data.fundamentals_archive'`

- [ ] **Step 3: Write minimal implementation**

```python
# src/data/fundamentals_archive.py
"""Point-in-time fundamentals archive — scrapes Screener.in's full historical tables
(not just the latest column) and stores dated rows for later point-in-time backtesting.

Disclosure-date lag: Screener's tables are labeled by period-end, not the date the
figures became public. SEBI mandates filing within 45 days of quarter-end, so every
stored row also carries a conservative `disclosed_date = period_end + 45d`. Any
point-in-time read (`as_of_date`) filters on `disclosed_date`, never `period_end`, so a
backtest can never see a number before it was actually knowable.
"""

import logging
import os
import sqlite3
from datetime import date, timedelta
from typing import Optional

logger = logging.getLogger(__name__)

_DB_PATH = "data/btst.db"

DISCLOSURE_LAG_DAYS = 45


def _get_conn() -> sqlite3.Connection:
    os.makedirs(os.path.dirname(_DB_PATH) or ".", exist_ok=True)
    conn = sqlite3.connect(_DB_PATH)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS fundamentals_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            symbol TEXT NOT NULL,
            metric TEXT NOT NULL,
            period_type TEXT NOT NULL,
            period_end TEXT NOT NULL,
            disclosed_date TEXT NOT NULL,
            value REAL NOT NULL,
            UNIQUE(symbol, metric, period_type, period_end)
        )
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_fundamentals_history_lookup
        ON fundamentals_history(symbol, metric, period_type, disclosed_date)
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS fundamentals_archive_meta (
            symbol TEXT PRIMARY KEY,
            last_backfill_date TEXT NOT NULL
        )
    """)
    conn.commit()
    return conn


def store_metric(
    symbol: str,
    metric: str,
    period_type: str,
    period_end: date,
    value: float,
    disclosed_date: Optional[date] = None,
) -> None:
    """Store one dated fundamentals data point. No-op if (symbol, metric, period_type,
    period_end) already exists — first write wins, matches delivery_history.py's
    INSERT OR IGNORE convention."""
    if disclosed_date is None:
        disclosed_date = period_end + timedelta(days=DISCLOSURE_LAG_DAYS)
    try:
        with _get_conn() as conn:
            conn.execute(
                """INSERT OR IGNORE INTO fundamentals_history
                   (symbol, metric, period_type, period_end, disclosed_date, value)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (symbol.upper(), metric, period_type, period_end.isoformat(),
                 disclosed_date.isoformat(), value),
            )
    except Exception as e:
        logger.debug(f"store_metric failed {symbol}/{metric}/{period_end}: {e}")


def get_metric_history(
    symbol: str,
    metric: str,
    period_type: str,
    as_of_date: Optional[date] = None,
) -> list[tuple[date, float]]:
    """Return [(period_end, value), ...] ordered oldest-to-newest.

    If as_of_date is given, only rows disclosed on or before that date are returned —
    this is the look-ahead-bias guard for backtesting.
    """
    try:
        with _get_conn() as conn:
            if as_of_date is None:
                rows = conn.execute(
                    """SELECT period_end, value FROM fundamentals_history
                       WHERE symbol=? AND metric=? AND period_type=?
                       ORDER BY period_end ASC""",
                    (symbol.upper(), metric, period_type),
                ).fetchall()
            else:
                rows = conn.execute(
                    """SELECT period_end, value FROM fundamentals_history
                       WHERE symbol=? AND metric=? AND period_type=? AND disclosed_date<=?
                       ORDER BY period_end ASC""",
                    (symbol.upper(), metric, period_type, as_of_date.isoformat()),
                ).fetchall()
        return [(date.fromisoformat(r[0]), r[1]) for r in rows]
    except Exception as e:
        logger.debug(f"get_metric_history failed {symbol}/{metric}: {e}")
        return []
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_fundamentals_archive.py -v`
Expected: PASS (4 tests)

- [ ] **Step 5: Commit**

```bash
git add src/data/fundamentals_archive.py tests/test_fundamentals_archive.py
git commit -m "feat: fundamentals_history schema + point-in-time store/query primitives"
```

---

### Task 2: Annual financials scraper (P&L + balance sheet)

**Files:**
- Modify: `src/data/fundamentals_archive.py`
- Test: `tests/test_fundamentals_archive.py`

**Interfaces:**
- Consumes: nothing new (uses `store_metric` from Task 1)
- Produces: `_extract_table_row(soup, row_label: str) -> Optional[tuple[list[str], list[float]]]`,
  `_parse_period_label(label: str) -> Optional[date]`,
  `_scrape_annual_financials(soup) -> list[dict]` where each dict is
  `{"metric": str, "period_type": "annual", "period_end": date, "value": float}`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_fundamentals_archive.py — append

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
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_fundamentals_archive.py -v -k "annual or extract_table_row or period_label"`
Expected: FAIL with `AttributeError: module 'src.data.fundamentals_archive' has no attribute '_parse_period_label'`

- [ ] **Step 3: Write minimal implementation**

Append to `src/data/fundamentals_archive.py`:

```python
import calendar
import re

_MONTH_ABBR = {m.lower(): i for i, m in enumerate(calendar.month_abbr) if m}


def _parse_period_label(label: str) -> Optional[date]:
    """Parse Screener.in column headers like 'Mar 2024' into a month-end date.
    Returns None for non-period columns ('TTM', blank, etc.)."""
    match = re.match(r"^([A-Za-z]{3})\s+(\d{4})$", label.strip())
    if not match:
        return None
    month_str, year_str = match.groups()
    month = _MONTH_ABBR.get(month_str.lower())
    if month is None:
        return None
    year = int(year_str)
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, last_day)


def _num(text: str) -> Optional[float]:
    cleaned = text.replace(",", "").replace("%", "").replace("₹", "").replace("Cr.", "").strip()
    try:
        return float(cleaned)
    except (ValueError, TypeError):
        return None


def _extract_table_row(soup, row_label: str) -> Optional[tuple[list[str], list[float]]]:
    """Find the first table row whose first cell matches row_label, return
    (period_labels, values) for every column after the label column.

    Mirrors fundamentals_fetcher.py's proven label-matching approach (td.find_parent),
    extended to return the full row instead of just the latest column.
    """
    for td in soup.find_all("td", class_="text"):
        if row_label in td.get_text(strip=True):
            row = td.find_parent("tr")
            table = td.find_parent("table")
            if row is None or table is None:
                continue
            header_row = table.find("tr")
            if header_row is None:
                continue
            periods = [th.get_text(strip=True) for th in header_row.find_all(["th", "td"])][1:]
            cells = row.find_all("td")[1:]
            values = [_num(c.get_text(strip=True)) for c in cells]
            if len(periods) != len(values):
                continue
            return periods, values
    return None


# row label (as it appears on Screener.in) -> our metric name
_ANNUAL_ROW_METRICS = {
    "Sales": "revenue",
    "OPM %": "opm_pct",
    "Net Profit": "net_profit",
    "EPS in Rs": "eps",
    "Equity Capital": "equity_capital",
    "Reserves": "reserves",
    "Borrowings": "borrowings",
}


def _scrape_annual_financials(soup) -> list[dict]:
    """Scrape the annual P&L + balance sheet tables. Returns a flat list of
    {"metric", "period_type": "annual", "period_end", "value"} dicts, one per
    (metric, year) pair. Non-period columns (TTM, blank) are dropped."""
    results: list[dict] = []
    for row_label, metric in _ANNUAL_ROW_METRICS.items():
        found = _extract_table_row(soup, row_label)
        if found is None:
            continue
        periods, values = found
        for period_label, value in zip(periods, values):
            period_end = _parse_period_label(period_label)
            if period_end is None or value is None:
                continue
            results.append({
                "metric": metric,
                "period_type": "annual",
                "period_end": period_end,
                "value": value,
            })
    return results
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_fundamentals_archive.py -v`
Expected: PASS (all tests so far)

- [ ] **Step 5: Commit**

```bash
git add src/data/fundamentals_archive.py tests/test_fundamentals_archive.py
git commit -m "feat: scrape full annual P&L + balance sheet history from Screener.in"
```

---

### Task 3: Quarterly EPS scraper

**Files:**
- Modify: `src/data/fundamentals_archive.py`
- Test: `tests/test_fundamentals_archive.py`

**Interfaces:**
- Consumes: `_extract_table_row`, `_parse_period_label` (Task 2)
- Produces: `_scrape_quarterly_eps(soup) -> list[dict]` (same dict shape as
  `_scrape_annual_financials`, but `period_type="quarterly"`, metric always `"eps"`)

- [ ] **Step 1: Write the failing test**

```python
# tests/test_fundamentals_archive.py — append

_QUARTERLY_TABLE_HTML = """
<html><body>
<table>
  <tr><th></th><th>Jun 2023</th><th>Sep 2023</th><th>Dec 2023</th><th>Mar 2024</th></tr>
  <tr><td class="text">Sales</td><td>110000</td><td>115000</td><td>120000</td><td>125000</td></tr>
  <tr><td class="text">EPS in Rs</td><td>6.1</td><td>6.4</td><td>6.7</td><td>6.9</td></tr>
</table>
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
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_fundamentals_archive.py -v -k quarterly_eps`
Expected: FAIL with `AttributeError: module 'src.data.fundamentals_archive' has no attribute '_scrape_quarterly_eps'`

- [ ] **Step 3: Write minimal implementation**

Append to `src/data/fundamentals_archive.py`:

```python
def _scrape_quarterly_eps(soup) -> list[dict]:
    """Scrape the quarterly results table's EPS row. Used to reconstruct point-in-time
    TTM EPS for PE history computation (Task 8)."""
    found = _extract_table_row(soup, "EPS in Rs")
    if found is None:
        return []
    periods, values = found
    results: list[dict] = []
    for period_label, value in zip(periods, values):
        period_end = _parse_period_label(period_label)
        if period_end is None or value is None:
            continue
        results.append({
            "metric": "eps",
            "period_type": "quarterly",
            "period_end": period_end,
            "value": value,
        })
    return results
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_fundamentals_archive.py -v`
Expected: PASS (all tests so far)

- [ ] **Step 5: Commit**

```bash
git add src/data/fundamentals_archive.py tests/test_fundamentals_archive.py
git commit -m "feat: scrape quarterly EPS history from Screener.in"
```

---

### Task 4: Shareholding pattern scraper

**Files:**
- Modify: `src/data/fundamentals_archive.py`
- Test: `tests/test_fundamentals_archive.py`

**Interfaces:**
- Consumes: `_extract_table_row`, `_parse_period_label` (Task 2)
- Produces: `_scrape_shareholding(soup) -> list[dict]` (metrics: `promoter_pct`, `fii_pct`,
  `dii_pct`, `public_pct`, `period_type="quarterly"`)

- [ ] **Step 1: Write the failing test**

```python
# tests/test_fundamentals_archive.py — append

_SHAREHOLDING_TABLE_HTML = """
<html><body>
<table>
  <tr><th></th><th>Sep 2023</th><th>Dec 2023</th><th>Mar 2024</th></tr>
  <tr><td class="text">Promoters</td><td>55.20</td><td>55.20</td><td>54.80</td></tr>
  <tr><td class="text">FIIs</td><td>18.10</td><td>18.50</td><td>19.00</td></tr>
  <tr><td class="text">DIIs</td><td>12.30</td><td>12.10</td><td>12.40</td></tr>
  <tr><td class="text">Public</td><td>14.40</td><td>14.20</td><td>13.80</td></tr>
</table>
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
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_fundamentals_archive.py -v -k shareholding`
Expected: FAIL with `AttributeError: module 'src.data.fundamentals_archive' has no attribute '_scrape_shareholding'`

- [ ] **Step 3: Write minimal implementation**

Append to `src/data/fundamentals_archive.py`:

```python
_SHAREHOLDING_ROW_METRICS = {
    "Promoters": "promoter_pct",
    "FIIs": "fii_pct",
    "DIIs": "dii_pct",
    "Public": "public_pct",
}


def _scrape_shareholding(soup) -> list[dict]:
    """Scrape the quarterly shareholding pattern table (Promoter/FII/DII/Public %).
    Feeds Stage 2's ownership-flow factor. Promoter pledge is intentionally not
    scraped here — Screener.in exposes it inconsistently (tooltip/footnote, not a
    clean row) and this project's fail-open convention means a best-effort, unreliable
    signal is worse than an honestly-absent one."""
    results: list[dict] = []
    for row_label, metric in _SHAREHOLDING_ROW_METRICS.items():
        found = _extract_table_row(soup, row_label)
        if found is None:
            continue
        periods, values = found
        for period_label, value in zip(periods, values):
            period_end = _parse_period_label(period_label)
            if period_end is None or value is None:
                continue
            results.append({
                "metric": metric,
                "period_type": "quarterly",
                "period_end": period_end,
                "value": value,
            })
    return results
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_fundamentals_archive.py -v`
Expected: PASS (all tests so far)

- [ ] **Step 5: Commit**

```bash
git add src/data/fundamentals_archive.py tests/test_fundamentals_archive.py
git commit -m "feat: scrape quarterly shareholding pattern from Screener.in"
```

---

### Task 5: Dividend payout scraper

**Files:**
- Modify: `src/data/fundamentals_archive.py`
- Test: `tests/test_fundamentals_archive.py`

**Interfaces:**
- Produces: `_scrape_dividend_payout(soup, scrape_date: date) -> Optional[dict]`
  (metric `"dividend_payout_pct"`, `period_type="snapshot"` — Screener only exposes the
  *current* payout ratio, not a history, so this metric self-accumulates a history one
  scrape at a time, same mechanism as the PE history in Task 8)

- [ ] **Step 1: Write the failing test**

```python
# tests/test_fundamentals_archive.py — append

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
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_fundamentals_archive.py -v -k dividend_payout`
Expected: FAIL with `AttributeError: module 'src.data.fundamentals_archive' has no attribute '_scrape_dividend_payout'`

- [ ] **Step 3: Write minimal implementation**

Append to `src/data/fundamentals_archive.py`:

```python
def _scrape_dividend_payout(soup, scrape_date: date) -> Optional[dict]:
    """Scrape the current Dividend Payout % from the ratios block. Screener.in doesn't
    expose payout history directly, so this is stored as a 'snapshot' row dated to the
    scrape itself — repeated daily/backfill scrapes accumulate their own history over
    time, the same mechanism the PE-history computation (Task 8) uses."""
    for li in soup.select("ul.company-ratios li, #top-ratios li"):
        name_el = li.select_one(".name")
        val_el = li.select_one(".value, .number")
        if name_el and val_el and "Dividend Payout" in name_el.get_text(strip=True):
            value = _num(val_el.get_text(strip=True))
            if value is None:
                return None
            return {
                "metric": "dividend_payout_pct",
                "period_type": "snapshot",
                "period_end": scrape_date,
                "value": value,
            }
    return None
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_fundamentals_archive.py -v`
Expected: PASS (all tests so far)

- [ ] **Step 5: Commit**

```bash
git add src/data/fundamentals_archive.py tests/test_fundamentals_archive.py
git commit -m "feat: scrape current dividend payout ratio from Screener.in"
```

---

### Task 6: `backfill_symbol` orchestration

**Files:**
- Modify: `src/data/fundamentals_archive.py`
- Test: `tests/test_fundamentals_archive.py`

**Interfaces:**
- Consumes: `_scrape_annual_financials`, `_scrape_quarterly_eps`, `_scrape_shareholding`,
  `_scrape_dividend_payout`, `store_metric` (Tasks 1-5)
- Produces: `backfill_symbol(symbol: str) -> int` (returns rows stored),
  `_fetch_screener_page(symbol: str) -> Optional["BeautifulSoup"]`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_fundamentals_archive.py — append

def test_backfill_symbol_stores_rows_from_all_scrapers(monkeypatch):
    from bs4 import BeautifulSoup
    combined_html = _ANNUAL_TABLE_HTML + _QUARTERLY_TABLE_HTML + _SHAREHOLDING_TABLE_HTML + _RATIOS_HTML
    fake_soup = BeautifulSoup(combined_html, "html.parser")
    monkeypatch.setattr(fa, "_fetch_screener_page", lambda symbol: fake_soup)

    stored = fa.backfill_symbol("TCS")

    assert stored > 0
    revenue_rows = fa.get_metric_history("TCS", "revenue", "annual")
    assert len(revenue_rows) == 2
    promoter_rows = fa.get_metric_history("TCS", "promoter_pct", "quarterly")
    assert len(promoter_rows) == 3

    with fa._get_conn() as conn:
        meta = conn.execute(
            "SELECT last_backfill_date FROM fundamentals_archive_meta WHERE symbol='TCS'"
        ).fetchone()
    assert meta is not None


def test_backfill_symbol_returns_zero_when_page_fetch_fails(monkeypatch):
    monkeypatch.setattr(fa, "_fetch_screener_page", lambda symbol: None)

    assert fa.backfill_symbol("UNKNOWNSYM") == 0
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_fundamentals_archive.py -v -k backfill_symbol`
Expected: FAIL with `AttributeError: module 'src.data.fundamentals_archive' has no attribute 'backfill_symbol'`

- [ ] **Step 3: Write minimal implementation**

Append to `src/data/fundamentals_archive.py`:

```python
_SCREENER_BASE = "https://www.screener.in/company/{symbol}/"


def _fetch_screener_page(symbol: str):
    """Fetch and parse the Screener.in company page. Returns None on any failure."""
    try:
        import requests
        from bs4 import BeautifulSoup

        url = _SCREENER_BASE.format(symbol=symbol.upper())
        resp = requests.get(url, timeout=10, headers={"User-Agent": "Mozilla/5.0"})
        if resp.status_code != 200:
            logger.debug(f"screener.in returned {resp.status_code} for {symbol}")
            return None
        return BeautifulSoup(resp.text, "html.parser")
    except Exception as e:
        logger.debug(f"_fetch_screener_page failed {symbol}: {e}")
        return None


def backfill_symbol(symbol: str) -> int:
    """Fetch the Screener.in page once and run every scraper against it, storing all
    dated rows. Returns total rows stored (0 on any fetch failure — fail-open)."""
    clean = symbol.replace(".NS", "").replace(".BO", "").upper()
    soup = _fetch_screener_page(clean)
    if soup is None:
        return 0

    all_rows: list[dict] = []
    all_rows.extend(_scrape_annual_financials(soup))
    all_rows.extend(_scrape_quarterly_eps(soup))
    all_rows.extend(_scrape_shareholding(soup))
    dividend_row = _scrape_dividend_payout(soup, scrape_date=date.today())
    if dividend_row is not None:
        all_rows.append(dividend_row)

    for row in all_rows:
        store_metric(clean, row["metric"], row["period_type"], row["period_end"], row["value"])

    try:
        with _get_conn() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO fundamentals_archive_meta (symbol, last_backfill_date) VALUES (?, ?)",
                (clean, date.today().isoformat()),
            )
    except Exception as e:
        logger.debug(f"backfill_symbol meta update failed {clean}: {e}")

    logger.info(f"backfill_symbol {clean}: stored {len(all_rows)} rows")
    return len(all_rows)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_fundamentals_archive.py -v`
Expected: PASS (all tests so far)

- [ ] **Step 5: Commit**

```bash
git add src/data/fundamentals_archive.py tests/test_fundamentals_archive.py
git commit -m "feat: backfill_symbol orchestrates all scrapers against one page fetch"
```

---

### Task 7: `backfill_universe` — large+mid cap loop with idempotent daily skip

**Files:**
- Modify: `src/data/fundamentals_archive.py`
- Test: `tests/test_fundamentals_archive.py`

**Interfaces:**
- Consumes: `backfill_symbol` (Task 6), `classify_market_cap` from
  `src.data.index_fetcher.IndexFetcher` (existing, signature:
  `classify_market_cap(self, symbol: str) -> str`, returns `"large_cap"|"mid_cap"|"small_cap"`)
- Produces: `backfill_universe(symbols: list[str], index_fetcher=None, delay_seconds: float = 1.0) -> dict`
  returning `{"symbols_processed": int, "symbols_skipped_small_cap": int,
  "symbols_skipped_already_done_today": int, "total_rows": int, "symbols_failed": list[str]}`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_fundamentals_archive.py — append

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
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_fundamentals_archive.py -v -k backfill_universe`
Expected: FAIL with `AttributeError: module 'src.data.fundamentals_archive' has no attribute 'backfill_universe'`

- [ ] **Step 3: Write minimal implementation**

Append to `src/data/fundamentals_archive.py`:

```python
import time


def _sleep(seconds: float) -> None:
    time.sleep(seconds)


def _already_backfilled_today(symbol: str) -> bool:
    try:
        with _get_conn() as conn:
            row = conn.execute(
                "SELECT last_backfill_date FROM fundamentals_archive_meta WHERE symbol=?",
                (symbol.upper(),),
            ).fetchone()
        return row is not None and row[0] == date.today().isoformat()
    except Exception as e:
        logger.debug(f"_already_backfilled_today failed {symbol}: {e}")
        return False


def backfill_universe(symbols: list[str], index_fetcher=None, delay_seconds: float = 1.0) -> dict:
    """Backfill fundamentals for every large/mid-cap symbol in `symbols`. Small-caps are
    excluded (per design: noisier fundamentals data on Screener.in). Symbols already
    backfilled today are skipped, making repeated (e.g. daily cron) calls idempotent
    and cheap."""
    if index_fetcher is None:
        from src.data.index_fetcher import IndexFetcher
        index_fetcher = IndexFetcher()

    result = {
        "symbols_processed": 0,
        "symbols_skipped_small_cap": 0,
        "symbols_skipped_already_done_today": 0,
        "total_rows": 0,
        "symbols_failed": [],
    }

    for symbol in symbols:
        clean = symbol.replace(".NS", "").replace(".BO", "").upper()
        cap = index_fetcher.classify_market_cap(clean)
        if cap == "small_cap":
            result["symbols_skipped_small_cap"] += 1
            continue
        if _already_backfilled_today(clean):
            result["symbols_skipped_already_done_today"] += 1
            continue

        try:
            rows_stored = backfill_symbol(clean)
            result["total_rows"] += rows_stored
            result["symbols_processed"] += 1
        except Exception as e:
            logger.debug(f"backfill_universe failed {clean}: {e}")
            result["symbols_failed"].append(clean)

        _sleep(delay_seconds)

    logger.info(
        f"backfill_universe: {result['symbols_processed']} processed, "
        f"{result['symbols_skipped_small_cap']} small-cap skipped, "
        f"{result['symbols_skipped_already_done_today']} already done today, "
        f"{result['total_rows']} rows, {len(result['symbols_failed'])} failed"
    )
    return result
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_fundamentals_archive.py -v`
Expected: PASS (all tests so far)

- [ ] **Step 5: Commit**

```bash
git add src/data/fundamentals_archive.py tests/test_fundamentals_archive.py
git commit -m "feat: backfill_universe — large+mid cap loop, idempotent daily skip"
```

---

### Task 8: Point-in-time TTM EPS + PE history computation

**Files:**
- Modify: `src/data/fundamentals_archive.py`
- Test: `tests/test_fundamentals_archive.py`

**Interfaces:**
- Consumes: `get_metric_history` (Task 1), `store_metric` (Task 1)
- Produces: `get_ttm_eps_as_of(symbol: str, as_of_date: date) -> Optional[float]`,
  `compute_pe_history(symbol: str, ohlcv_df: "pd.DataFrame") -> int` (expects a DataFrame
  indexed by date with a `Close` column, matching the shape returned by
  `StockDataFetcher.fetch_ohlcv` in `src/data/stock_fetcher.py`),
  `get_pe_as_of(symbol: str, as_of_date: date) -> Optional[float]`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_fundamentals_archive.py — append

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
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_fundamentals_archive.py -v -k "ttm_eps or pe_history or pe_as_of"`
Expected: FAIL with `AttributeError: module 'src.data.fundamentals_archive' has no attribute 'get_ttm_eps_as_of'`

- [ ] **Step 3: Write minimal implementation**

Append to `src/data/fundamentals_archive.py`:

```python
def get_ttm_eps_as_of(symbol: str, as_of_date: date) -> Optional[float]:
    """Sum the four most recent quarterly EPS values disclosed on or before as_of_date.
    Returns None if fewer than 4 quarters are known as of that date (fail-open — caller
    should skip PE-dependent checks, not treat this as zero)."""
    quarters = get_metric_history(symbol, "eps", "quarterly", as_of_date=as_of_date)
    if len(quarters) < 4:
        return None
    last_four = quarters[-4:]
    return sum(v for _, v in last_four)


def compute_pe_history(symbol: str, ohlcv_df) -> int:
    """For each trading day in ohlcv_df (indexed by date, must have a 'Close' column),
    compute PE = Close / TTM_EPS(as-of that day) and store it as a 'pe'/'daily' metric.
    Days where TTM EPS isn't yet knowable are skipped (fail-open). PE's own disclosed_date
    equals its period_end — the price is public same-day, and the TTM EPS denominator is
    already gated by get_ttm_eps_as_of's disclosure-lag filtering. Returns rows stored."""
    stored = 0
    for ts, row in ohlcv_df.iterrows():
        as_of = ts.date() if hasattr(ts, "date") else ts
        ttm_eps = get_ttm_eps_as_of(symbol, as_of_date=as_of)
        if ttm_eps is None or ttm_eps <= 0:
            continue
        close = row["Close"]
        if close is None or close <= 0:
            continue
        pe = close / ttm_eps
        store_metric(symbol, "pe", "daily", as_of, pe, disclosed_date=as_of)
        stored += 1
    return stored


def get_pe_as_of(symbol: str, as_of_date: date) -> Optional[float]:
    """Latest stored PE value on or before as_of_date."""
    rows = get_metric_history(symbol, "pe", "daily", as_of_date=as_of_date)
    if not rows:
        return None
    return rows[-1][1]
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_fundamentals_archive.py -v`
Expected: PASS (all tests)

- [ ] **Step 5: Commit**

```bash
git add src/data/fundamentals_archive.py tests/test_fundamentals_archive.py
git commit -m "feat: point-in-time TTM EPS + own PE history computation"
```

---

### Task 9: `config.py` — Investment Mode (Phase 1) settings

**Files:**
- Modify: `config.py`

**Interfaces:**
- Produces new module-level constants consumed by Task 10-11:
  `INVESTMENT_DISCLOSURE_LAG_DAYS`, `INVESTMENT_MIN_CAP_CRORE`, `INVESTMENT_QUALITY_MIN_SCORE`,
  `INVESTMENT_SECTOR_PE_TOLERANCE_PCT`, `INVESTMENT_OWN_PE_BAND_MIN_DAYS`,
  `INVESTMENT_OWN_PE_BAND_MAX_PERCENTILE`, `INVESTMENT_TECHNICAL_WEIGHT`,
  `INVESTMENT_OWNERSHIP_WEIGHT`, `INVESTMENT_SECTOR_WEIGHT`, `MIN_CONFIDENCE_INVESTMENT`

No test for this task — it's pure config constants; Task 10-11's tests exercise them via
explicit parameters (matching how `LONG_MIN_CONFIDENCE_LARGE_CAP` etc. are consumed
elsewhere), and the existing `test_config.py`-style weight-sum check pattern is added
inline below.

- [ ] **Step 1: Add the config section**

Append to `config.py` (after the existing `LONG_*` section, before any trailing code):

```python
# ── Investment Mode (Phase 1: fundamentals archive + 2-stage scorer) ──────────────
# 6mo+ long-term investment screener — replaces 20-30d long mode (see
# docs/superpowers/specs/2026-08-04-long-term-investment-screener-design.md).
# Not yet wired to screener.py/CLI — Phase 2. Defaults below are initial values,
# to be tuned via investment_backtester.py once it exists, same workflow as every
# other threshold in this file.

INVESTMENT_DISCLOSURE_LAG_DAYS = int(os.getenv("INVESTMENT_DISCLOSURE_LAG_DAYS", "45"))

# Stage 1 quality gate
INVESTMENT_QUALITY_MIN_SCORE = int(os.getenv("INVESTMENT_QUALITY_MIN_SCORE", "3"))  # out of 5 (see scoring_investment.py)
INVESTMENT_SECTOR_PE_TOLERANCE_PCT = float(os.getenv("INVESTMENT_SECTOR_PE_TOLERANCE_PCT", "20.0"))  # PE within +20% of sector avg = acceptable
INVESTMENT_OWN_PE_BAND_MIN_DAYS = int(os.getenv("INVESTMENT_OWN_PE_BAND_MIN_DAYS", "126"))  # ~6mo trading days before own-PE-band check activates (fail-open below this)
INVESTMENT_OWN_PE_BAND_MAX_PERCENTILE = float(os.getenv("INVESTMENT_OWN_PE_BAND_MAX_PERCENTILE", "70.0"))  # current PE must be <= this percentile of its own trailing history

# Stage 2 entry-timing weights (must sum to 100)
INVESTMENT_TECHNICAL_WEIGHT = int(os.getenv("INVESTMENT_TECHNICAL_WEIGHT", "40"))
INVESTMENT_OWNERSHIP_WEIGHT = int(os.getenv("INVESTMENT_OWNERSHIP_WEIGHT", "35"))
INVESTMENT_SECTOR_WEIGHT    = int(os.getenv("INVESTMENT_SECTOR_WEIGHT",    "25"))

if INVESTMENT_TECHNICAL_WEIGHT + INVESTMENT_OWNERSHIP_WEIGHT + INVESTMENT_SECTOR_WEIGHT != 100:
    raise ValueError("Investment Stage 2 weights must sum to 100")

MIN_CONFIDENCE_INVESTMENT = int(os.getenv("MIN_CONFIDENCE_INVESTMENT", "65"))
```

- [ ] **Step 2: Verify config imports cleanly**

Run: `python -c "import config; print(config.MIN_CONFIDENCE_INVESTMENT)"`
Expected: prints `65`, no `ValueError`

- [ ] **Step 3: Commit**

```bash
git add config.py
git commit -m "feat: add Investment Mode (Phase 1) config section"
```

---

### Task 10: Stage 1 — quality gate (`scoring_investment.py`)

**Files:**
- Create: `src/core/scoring_investment.py`
- Test: `tests/test_scoring_investment.py`

**Interfaces:**
- Consumes: config constants from Task 9 (`INVESTMENT_QUALITY_MIN_SCORE`,
  `INVESTMENT_SECTOR_PE_TOLERANCE_PCT`, `INVESTMENT_OWN_PE_BAND_MIN_DAYS`,
  `INVESTMENT_OWN_PE_BAND_MAX_PERCENTILE`)
- Produces:
  - `@dataclass AnnualFinancials(period_end: date, revenue: Optional[float], net_profit: Optional[float], opm_pct: Optional[float], borrowings: Optional[float], equity_capital: Optional[float], reserves: Optional[float])`
  - `@dataclass QualityInputs(annual_history: list[AnnualFinancials], current_pe: Optional[float], sector_pe_avg: Optional[float], own_pe_history: Optional[list[float]])`
  - `@dataclass QualityGateResult(passed: bool, quality_trend_score: int, reasons: list[str])`
  - `compute_quality_trend_score(annual_history: list[AnnualFinancials]) -> tuple[int, list[str]]`
  - `passes_valuation_check(current_pe: Optional[float], sector_pe_avg: Optional[float], own_pe_history: Optional[list[float]]) -> tuple[bool, str]`
  - `evaluate_quality_gate(inputs: QualityInputs) -> QualityGateResult`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_scoring_investment.py
from datetime import date

import config as cfg
from src.core.scoring_investment import (
    AnnualFinancials,
    QualityInputs,
    compute_quality_trend_score,
    passes_valuation_check,
    evaluate_quality_gate,
)


def _improving_history():
    return [
        AnnualFinancials(date(2022, 3, 31), revenue=400000, net_profit=80000, opm_pct=22.0,
                          borrowings=18000, equity_capital=365, reserves=70000),
        AnnualFinancials(date(2023, 3, 31), revenue=450000, net_profit=90000, opm_pct=24.0,
                          borrowings=15000, equity_capital=365, reserves=80000),
        AnnualFinancials(date(2024, 3, 31), revenue=500000, net_profit=100000, opm_pct=25.0,
                          borrowings=12000, equity_capital=365, reserves=90000),
    ]


def _deteriorating_history():
    return [
        AnnualFinancials(date(2023, 3, 31), revenue=500000, net_profit=100000, opm_pct=25.0,
                          borrowings=12000, equity_capital=365, reserves=90000),
        AnnualFinancials(date(2024, 3, 31), revenue=480000, net_profit=85000, opm_pct=22.0,
                          borrowings=20000, equity_capital=400, reserves=88000),
    ]


def test_compute_quality_trend_score_all_five_checks_pass():
    score, reasons = compute_quality_trend_score(_improving_history())

    assert score == 5
    assert len(reasons) == 5


def test_compute_quality_trend_score_penalises_deterioration():
    score, reasons = compute_quality_trend_score(_deteriorating_history())

    # revenue down, profit down, margin down, leverage worse, equity diluted -> 0/5
    assert score == 0


def test_compute_quality_trend_score_requires_at_least_two_years():
    score, reasons = compute_quality_trend_score(_improving_history()[:1])

    assert score == 0
    assert "insufficient_history" in reasons


def test_passes_valuation_check_sector_relative_within_tolerance():
    ok, reason = passes_valuation_check(current_pe=28.0, sector_pe_avg=25.0, own_pe_history=None)
    assert ok is True  # 28 is within 20% of 25 (25 * 1.2 = 30)


def test_passes_valuation_check_sector_relative_fails_when_too_expensive():
    ok, reason = passes_valuation_check(current_pe=40.0, sector_pe_avg=25.0, own_pe_history=None)
    assert ok is False
    assert "sector" in reason


def test_passes_valuation_check_fails_open_with_no_sector_or_history():
    ok, reason = passes_valuation_check(current_pe=40.0, sector_pe_avg=None, own_pe_history=None)
    assert ok is True
    assert "no valuation data" in reason


def test_passes_valuation_check_fails_open_when_own_history_too_thin():
    thin_history = [20.0] * (cfg.INVESTMENT_OWN_PE_BAND_MIN_DAYS - 1)
    ok, reason = passes_valuation_check(current_pe=100.0, sector_pe_avg=None, own_pe_history=thin_history)
    assert ok is True  # sector_pe_avg is None AND own history too thin -> fail open


def test_passes_valuation_check_own_band_rejects_top_percentile():
    history = [float(x) for x in range(1, cfg.INVESTMENT_OWN_PE_BAND_MIN_DAYS + 1)]  # 1..126
    ok, reason = passes_valuation_check(current_pe=126.0, sector_pe_avg=None, own_pe_history=history)
    assert ok is False
    assert "own history" in reason


def test_evaluate_quality_gate_passes_when_score_and_valuation_both_ok():
    inputs = QualityInputs(
        annual_history=_improving_history(),
        current_pe=28.0,
        sector_pe_avg=25.0,
        own_pe_history=None,
    )
    result = evaluate_quality_gate(inputs)

    assert result.passed is True
    assert result.quality_trend_score == 5


def test_evaluate_quality_gate_fails_when_score_below_threshold_even_if_valuation_ok():
    inputs = QualityInputs(
        annual_history=_deteriorating_history(),
        current_pe=20.0,
        sector_pe_avg=25.0,
        own_pe_history=None,
    )
    result = evaluate_quality_gate(inputs)

    assert result.passed is False


def test_evaluate_quality_gate_fails_when_valuation_bad_even_if_quality_high():
    inputs = QualityInputs(
        annual_history=_improving_history(),
        current_pe=100.0,
        sector_pe_avg=25.0,
        own_pe_history=None,
    )
    result = evaluate_quality_gate(inputs)

    assert result.passed is False
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_scoring_investment.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'src.core.scoring_investment'`

- [ ] **Step 3: Write minimal implementation**

```python
# src/core/scoring_investment.py
"""Stateless two-stage scoring for the long-term investment screener.

Stage 1 (this file, quality gate): pass/fail eligibility — a stock must clear a quality
+ valuation bar before it's ever assigned a confidence number. Stage 2 (Task 11): within
the Stage-1-qualified universe, percentile-rank entry timing into a 0-100 confidence.

No external calls, no DB/network access — every input is a pre-fetched dataclass. All
I/O (Screener.in scraping, point-in-time queries) lives in src/data/fundamentals_archive.py.
"""

from dataclasses import dataclass, field
from datetime import date
from typing import Optional

import config as cfg


@dataclass
class AnnualFinancials:
    period_end: date
    revenue: Optional[float]
    net_profit: Optional[float]
    opm_pct: Optional[float]
    borrowings: Optional[float]
    equity_capital: Optional[float]
    reserves: Optional[float]


@dataclass
class QualityInputs:
    annual_history: list  # list[AnnualFinancials], oldest -> newest
    current_pe: Optional[float]
    sector_pe_avg: Optional[float]
    own_pe_history: Optional[list]  # list[float], oldest -> newest, current excluded


@dataclass
class QualityGateResult:
    passed: bool
    quality_trend_score: int
    reasons: list = field(default_factory=list)


def compute_quality_trend_score(annual_history: list) -> tuple:
    """5-point year-over-year quality trend score (latest year vs prior year):
    revenue growth, profit growth, margin improvement, leverage improvement (falling
    borrowings/equity ratio), no share dilution. Deliberately scoped to only the metrics
    Task 2 actually archives — not a claim of full academic-Piotroski fidelity (that
    needs cash-flow-statement + current-ratio inputs this archive doesn't collect)."""
    if len(annual_history) < 2:
        return 0, ["insufficient_history"]

    prior, latest = annual_history[-2], annual_history[-1]
    reasons = []
    score = 0

    if latest.revenue is not None and prior.revenue is not None and latest.revenue > prior.revenue:
        score += 1
        reasons.append("revenue_growth")
    if latest.net_profit is not None and prior.net_profit is not None and latest.net_profit > prior.net_profit:
        score += 1
        reasons.append("profit_growth")
    if latest.opm_pct is not None and prior.opm_pct is not None and latest.opm_pct > prior.opm_pct:
        score += 1
        reasons.append("margin_improving")

    def _leverage(f: AnnualFinancials) -> Optional[float]:
        if f.borrowings is None or f.equity_capital is None or f.reserves is None:
            return None
        net_worth = f.equity_capital + f.reserves
        return (f.borrowings / net_worth) if net_worth > 0 else None

    prior_lev, latest_lev = _leverage(prior), _leverage(latest)
    if prior_lev is not None and latest_lev is not None and latest_lev < prior_lev:
        score += 1
        reasons.append("leverage_improving")

    if latest.equity_capital is not None and prior.equity_capital is not None and latest.equity_capital <= prior.equity_capital * 1.01:
        score += 1
        reasons.append("no_dilution")

    return score, reasons


def passes_valuation_check(
    current_pe: Optional[float],
    sector_pe_avg: Optional[float],
    own_pe_history: Optional[list],
) -> tuple:
    """Fails only when a valuation signal actually says "too expensive" — missing data
    fails open (per project convention). Two independent checks, either can veto:
    sector-relative PE (available immediately) and own-history percentile band
    (activates once >= INVESTMENT_OWN_PE_BAND_MIN_DAYS of accumulated history exists)."""
    if current_pe is None:
        return True, "no current PE — fail open"

    if sector_pe_avg is not None:
        ceiling = sector_pe_avg * (1 + cfg.INVESTMENT_SECTOR_PE_TOLERANCE_PCT / 100)
        if current_pe > ceiling:
            return False, f"PE {current_pe:.1f} exceeds sector ceiling {ceiling:.1f}"

    if own_pe_history is not None and len(own_pe_history) >= cfg.INVESTMENT_OWN_PE_BAND_MIN_DAYS:
        sorted_hist = sorted(own_pe_history)
        rank = sum(1 for v in sorted_hist if v <= current_pe)
        percentile = 100.0 * rank / len(sorted_hist)
        if percentile > cfg.INVESTMENT_OWN_PE_BAND_MAX_PERCENTILE:
            return False, f"PE {current_pe:.1f} is at own history's {percentile:.0f}th percentile (cap {cfg.INVESTMENT_OWN_PE_BAND_MAX_PERCENTILE:.0f}th)"

    if sector_pe_avg is None and (own_pe_history is None or len(own_pe_history) < cfg.INVESTMENT_OWN_PE_BAND_MIN_DAYS):
        return True, "no valuation data available — fail open"

    return True, "within valuation tolerance"


def evaluate_quality_gate(inputs: QualityInputs) -> QualityGateResult:
    """Stage 1 entry point: a stock must pass BOTH the quality-trend score threshold
    AND the valuation check to be eligible for Stage 2 scoring."""
    score, quality_reasons = compute_quality_trend_score(inputs.annual_history)
    valuation_ok, valuation_reason = passes_valuation_check(
        inputs.current_pe, inputs.sector_pe_avg, inputs.own_pe_history
    )

    quality_ok = score >= cfg.INVESTMENT_QUALITY_MIN_SCORE
    reasons = list(quality_reasons) + [valuation_reason]

    return QualityGateResult(
        passed=quality_ok and valuation_ok,
        quality_trend_score=score,
        reasons=reasons,
    )
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_scoring_investment.py -v`
Expected: PASS (all tests)

- [ ] **Step 5: Commit**

```bash
git add src/core/scoring_investment.py tests/test_scoring_investment.py
git commit -m "feat: Stage 1 quality gate — quality-trend score + valuation check"
```

---

### Task 11: Stage 2 — percentile-rank entry-timing scorer

**Files:**
- Modify: `src/core/scoring_investment.py`
- Test: `tests/test_scoring_investment.py`

**Interfaces:**
- Consumes: config constants from Task 9 (`INVESTMENT_TECHNICAL_WEIGHT`,
  `INVESTMENT_OWNERSHIP_WEIGHT`, `INVESTMENT_SECTOR_WEIGHT`)
- Produces:
  - `compute_technical_timing_raw(close: float, sma50: Optional[float], sma200: Optional[float], rsi: Optional[float]) -> float` (0-100 raw, pre-rank)
  - `compute_ownership_flow_raw(promoter_pct_history: list, fii_pct_history: list, dii_pct_history: list) -> float` (0-100 raw, pre-rank)
  - `compute_sector_tailwind_raw(sector_return_pct: float, nifty_return_pct: float) -> float` (0-100 raw, pre-rank)
  - `rank_universe(raw_scores: dict) -> dict` — `raw_scores: dict[str, dict[str, float]]`
    with keys `"technical"`, `"ownership"`, `"sector"` per symbol; returns
    `dict[str, int]` symbol -> 0-100 confidence

- [ ] **Step 1: Write the failing test**

```python
# tests/test_scoring_investment.py — append
from src.core.scoring_investment import (
    compute_technical_timing_raw,
    compute_ownership_flow_raw,
    compute_sector_tailwind_raw,
    rank_universe,
)


def test_compute_technical_timing_raw_rewards_pullback_to_rising_sma50():
    # at/near SMA50, both SMAs rising relative to each other (sma50 > sma200), RSI cooled
    at_support = compute_technical_timing_raw(close=100.0, sma50=99.0, sma200=90.0, rsi=48.0)
    extended = compute_technical_timing_raw(close=130.0, sma50=99.0, sma200=90.0, rsi=78.0)

    assert at_support > extended


def test_compute_technical_timing_raw_fails_open_on_missing_indicators():
    result = compute_technical_timing_raw(close=100.0, sma50=None, sma200=None, rsi=None)
    assert result == 0.0


def test_compute_ownership_flow_raw_rewards_rising_promoter_and_fii():
    rising = compute_ownership_flow_raw(
        promoter_pct_history=[54.0, 54.5, 55.0],
        fii_pct_history=[15.0, 16.0, 17.0],
        dii_pct_history=[10.0, 10.0, 10.0],
    )
    falling = compute_ownership_flow_raw(
        promoter_pct_history=[55.0, 54.5, 54.0],
        fii_pct_history=[17.0, 16.0, 15.0],
        dii_pct_history=[10.0, 10.0, 10.0],
    )

    assert rising > falling


def test_compute_ownership_flow_raw_fails_open_with_thin_history():
    assert compute_ownership_flow_raw([], [], []) == 0.0


def test_compute_sector_tailwind_raw_rewards_sector_beating_nifty():
    strong = compute_sector_tailwind_raw(sector_return_pct=12.0, nifty_return_pct=6.0)
    weak = compute_sector_tailwind_raw(sector_return_pct=2.0, nifty_return_pct=6.0)

    assert strong > weak


def test_rank_universe_converts_raw_scores_to_percentile_and_weights():
    raw_scores = {
        "AAA": {"technical": 90.0, "ownership": 10.0, "sector": 50.0},
        "BBB": {"technical": 50.0, "ownership": 50.0, "sector": 50.0},
        "CCC": {"technical": 10.0, "ownership": 90.0, "sector": 50.0},
    }

    confidences = rank_universe(raw_scores)

    assert set(confidences.keys()) == {"AAA", "BBB", "CCC"}
    assert all(0 <= v <= 100 for v in confidences.values())
    # BBB is exactly the median on every factor -> lands in the middle
    assert confidences["BBB"] < max(confidences["AAA"], confidences["CCC"]) or confidences["BBB"] == confidences["AAA"] == confidences["CCC"]


def test_rank_universe_never_saturates_even_when_all_raw_values_are_bunched():
    # ceiling-effect regression check: even if every stock scores ~95 on raw technical,
    # percentile rank must still spread confidences across the 0-100 range, not clump.
    raw_scores = {
        f"SYM{i}": {"technical": 95.0 + i * 0.01, "ownership": 50.0, "sector": 50.0}
        for i in range(10)
    }

    confidences = rank_universe(raw_scores)

    assert len(set(confidences.values())) > 1  # must discriminate, not all-identical
    assert max(confidences.values()) - min(confidences.values()) > 10


def test_rank_universe_empty_input_returns_empty_dict():
    assert rank_universe({}) == {}
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_scoring_investment.py -v -k "technical_timing or ownership_flow or sector_tailwind or rank_universe"`
Expected: FAIL with `ImportError: cannot import name 'compute_technical_timing_raw'`

- [ ] **Step 3: Write minimal implementation**

Append to `src/core/scoring_investment.py`:

```python
def compute_technical_timing_raw(
    close: float,
    sma50: Optional[float],
    sma200: Optional[float],
    rsi: Optional[float],
) -> float:
    """0-100 raw entry-timing score: rewards a pullback to a rising SMA50 that's still
    above a rising SMA200, with RSI cooled off (not overbought). Fails open (0.0) when
    indicators are missing — caller should treat 0.0 as 'no signal', and rank_universe's
    percentile step means a missing-data 0 never distorts the ranking of stocks that DO
    have data, it just sits at the bottom."""
    if sma50 is None or sma200 is None or close <= 0:
        return 0.0

    score = 0.0

    if sma50 > sma200:  # uptrend structure intact
        score += 40.0

        distance_from_sma50_pct = ((close - sma50) / sma50) * 100
        if -3.0 <= distance_from_sma50_pct <= 2.0:  # at/near support = the entry we want
            score += 40.0
        elif distance_from_sma50_pct > 2.0:  # extended above support = worse entry
            score += max(0.0, 40.0 - distance_from_sma50_pct * 2)

    if rsi is not None:
        if 40.0 <= rsi <= 55.0:  # cooled, not overbought
            score += 20.0
        elif rsi > 70.0:
            score += 0.0
        else:
            score += 10.0

    return max(0.0, min(100.0, score))


def compute_ownership_flow_raw(
    promoter_pct_history: list,
    fii_pct_history: list,
    dii_pct_history: list,
) -> float:
    """0-100 raw score: rewards rising promoter/FII/DII holding trend over the stored
    quarterly history (smart-money accumulation). Fails open (0.0) with < 2 data points
    in any series."""
    def _trend_pts(history: list, weight: float) -> float:
        if len(history) < 2:
            return 0.0
        delta = history[-1] - history[0]
        if delta > 0.5:
            return weight
        elif delta > 0:
            return weight * 0.5
        return 0.0

    score = 0.0
    score += _trend_pts(promoter_pct_history, 40.0)
    score += _trend_pts(fii_pct_history, 35.0)
    score += _trend_pts(dii_pct_history, 25.0)
    return max(0.0, min(100.0, score))


def compute_sector_tailwind_raw(sector_return_pct: float, nifty_return_pct: float) -> float:
    """0-100 raw score: how much the stock's sector is outperforming Nifty over the
    lookback window (multi-month, wider than the 30d used elsewhere in the codebase)."""
    relative_pct = sector_return_pct - nifty_return_pct
    score = 50.0 + relative_pct * 5.0
    return max(0.0, min(100.0, score))


def rank_universe(raw_scores: dict) -> dict:
    """Convert each factor's raw value into a percentile rank *within this call's
    universe* before combining by weight. This is the ceiling-effect fix: percentile
    rank always spreads 0-100 by construction, regardless of how tightly bunched the
    raw values are (unlike the old long mode's absolute-point scoring, which saturated
    when most stocks scored 95%+ on momentum).

    raw_scores: {symbol: {"technical": float, "ownership": float, "sector": float}}
    Returns: {symbol: int} 0-100 confidence.
    """
    if not raw_scores:
        return {}

    symbols = list(raw_scores.keys())
    factors = ["technical", "ownership", "sector"]
    weights = {
        "technical": cfg.INVESTMENT_TECHNICAL_WEIGHT,
        "ownership": cfg.INVESTMENT_OWNERSHIP_WEIGHT,
        "sector": cfg.INVESTMENT_SECTOR_WEIGHT,
    }

    percentiles: dict = {s: {} for s in symbols}
    n = len(symbols)
    for factor in factors:
        values = sorted((raw_scores[s][factor] for s in symbols))
        for s in symbols:
            v = raw_scores[s][factor]
            rank = sum(1 for x in values if x <= v)
            percentiles[s][factor] = 100.0 * rank / n if n > 0 else 0.0

    confidences: dict = {}
    for s in symbols:
        combined = sum(percentiles[s][f] * weights[f] / 100.0 for f in factors)
        confidences[s] = int(round(max(0.0, min(100.0, combined))))

    return confidences
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_scoring_investment.py -v`
Expected: PASS (all tests)

- [ ] **Step 5: Commit**

```bash
git add src/core/scoring_investment.py tests/test_scoring_investment.py
git commit -m "feat: Stage 2 percentile-rank entry-timing scorer"
```

---

### Task 12: Integration test — archive feeds Stage 1 + Stage 2 end-to-end

**Files:**
- Test: `tests/test_scoring_investment.py`

**Interfaces:**
- Consumes: everything from Tasks 1-11. No new production code — this task proves the
  seam between `fundamentals_archive.py` (I/O) and `scoring_investment.py` (pure)
  actually fits together, since no earlier task exercises them combined.

- [ ] **Step 1: Write the integration test**

```python
# tests/test_scoring_investment.py — append
from datetime import date

from src.data import fundamentals_archive as fa
from src.core.scoring_investment import (
    AnnualFinancials,
    QualityInputs,
    evaluate_quality_gate,
    compute_technical_timing_raw,
    compute_ownership_flow_raw,
    compute_sector_tailwind_raw,
    rank_universe,
)


def test_archive_to_stage1_to_stage2_end_to_end(tmp_path, monkeypatch):
    monkeypatch.setattr(fa, "_DB_PATH", str(tmp_path / "e2e.db"))

    # Seed two years of improving annual financials + shareholding for one "good" stock.
    for period_end, rev, np_, opm, borrow, eq, res in [
        (date(2023, 3, 31), 450000, 90000, 24.0, 15000, 365, 80000),
        (date(2024, 3, 31), 500000, 100000, 25.0, 12000, 365, 90000),
    ]:
        fa.store_metric("GOODCO", "revenue", "annual", period_end, rev)
        fa.store_metric("GOODCO", "net_profit", "annual", period_end, np_)
        fa.store_metric("GOODCO", "opm_pct", "annual", period_end, opm)
        fa.store_metric("GOODCO", "borrowings", "annual", period_end, borrow)
        fa.store_metric("GOODCO", "equity_capital", "annual", period_end, eq)
        fa.store_metric("GOODCO", "reserves", "annual", period_end, res)

    for period_end, promoter, fii, dii in [
        (date(2023, 9, 30), 54.0, 15.0, 10.0),
        (date(2023, 12, 31), 54.5, 16.0, 10.0),
        (date(2024, 3, 31), 55.0, 17.0, 10.0),
    ]:
        fa.store_metric("GOODCO", "promoter_pct", "quarterly", period_end, promoter)
        fa.store_metric("GOODCO", "fii_pct", "quarterly", period_end, fii)
        fa.store_metric("GOODCO", "dii_pct", "quarterly", period_end, dii)

    as_of = date(2024, 6, 1)  # after all disclosure lags have passed

    # --- Stage 1: build QualityInputs from the archive, evaluate the gate ---
    annual_rows = {}
    for metric in ["revenue", "net_profit", "opm_pct", "borrowings", "equity_capital", "reserves"]:
        for period_end, value in fa.get_metric_history("GOODCO", metric, "annual", as_of_date=as_of):
            annual_rows.setdefault(period_end, {})[metric] = value

    annual_history = [
        AnnualFinancials(
            period_end=pe,
            revenue=vals.get("revenue"),
            net_profit=vals.get("net_profit"),
            opm_pct=vals.get("opm_pct"),
            borrowings=vals.get("borrowings"),
            equity_capital=vals.get("equity_capital"),
            reserves=vals.get("reserves"),
        )
        for pe, vals in sorted(annual_rows.items())
    ]

    gate_result = evaluate_quality_gate(QualityInputs(
        annual_history=annual_history,
        current_pe=22.0,
        sector_pe_avg=25.0,
        own_pe_history=None,
    ))

    assert gate_result.passed is True

    # --- Stage 2: only run if Stage 1 passed (mirrors how the real orchestrator will gate) ---
    promoter_hist = [v for _, v in fa.get_metric_history("GOODCO", "promoter_pct", "quarterly", as_of_date=as_of)]
    fii_hist = [v for _, v in fa.get_metric_history("GOODCO", "fii_pct", "quarterly", as_of_date=as_of)]
    dii_hist = [v for _, v in fa.get_metric_history("GOODCO", "dii_pct", "quarterly", as_of_date=as_of)]

    raw_scores = {
        "GOODCO": {
            "technical": compute_technical_timing_raw(close=100.0, sma50=99.0, sma200=90.0, rsi=48.0),
            "ownership": compute_ownership_flow_raw(promoter_hist, fii_hist, dii_hist),
            "sector": compute_sector_tailwind_raw(sector_return_pct=10.0, nifty_return_pct=5.0),
        },
        "PEER": {  # a mediocre comparison stock so rank_universe has something to rank against
            "technical": 30.0,
            "ownership": 10.0,
            "sector": 40.0,
        },
    }

    confidences = rank_universe(raw_scores)

    assert confidences["GOODCO"] > confidences["PEER"]
    assert 0 <= confidences["GOODCO"] <= 100
```

- [ ] **Step 2: Run test to verify it passes**

Run: `pytest tests/test_scoring_investment.py -v -k end_to_end`
Expected: PASS

- [ ] **Step 3: Run the full test suite to confirm no regressions**

Run: `pytest tests/ -v`
Expected: PASS — all existing tests plus the new `test_fundamentals_archive.py` and
`test_scoring_investment.py` files, no failures.

- [ ] **Step 4: Commit**

```bash
git add tests/test_scoring_investment.py
git commit -m "test: integration coverage — archive feeds Stage 1 into Stage 2 end-to-end"
```

---

## Self-Review Notes

- **Spec coverage:** point-in-time archive with disclosure-lag (Task 1, 8), full annual/
  quarterly/shareholding/dividend scraping (Tasks 2-5), backfill mechanism incl. large+mid
  cap scope (Tasks 6-7), own-PE-history computation (Task 8), two-stage gate+percentile-rank
  scoring incl. the ceiling-effect fix (Tasks 10-11) — all covered. CLI/cron/Telegram/
  averaging-down are explicitly Phase 2-4, correctly out of scope here.
- **Type consistency:** `AnnualFinancials`/`QualityInputs`/`QualityGateResult` defined in
  Task 10 are reused unchanged in Task 12's integration test. `rank_universe`'s
  `raw_scores` shape (`dict[str, dict[str, float]]` with keys `technical`/`ownership`/
  `sector`) matches between Task 11's definition and Task 12's usage.
- **No placeholders:** every step has runnable code; the one open design question (price
  stop simplicity) was resolved in the spec doc before this plan was written, and Phase 1
  doesn't touch stop-loss logic at all (that's Phase 2's `investment_screener.py`).
