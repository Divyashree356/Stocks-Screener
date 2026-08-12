"""Point-in-time fundamentals archive — scrapes Screener.in's full historical tables
(not just the latest column) and stores dated rows for later point-in-time backtesting.

Disclosure-date lag: Screener's tables are labeled by period-end, not the date the
figures became public. SEBI mandates filing within 45 days of quarter-end, so every
stored row also carries a conservative `disclosed_date = period_end + 45d`. Any
point-in-time read (`as_of_date`) filters on `disclosed_date`, never `period_end`, so a
backtest can never see a number before it was actually knowable.
"""

import calendar
import logging
import os
import re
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
