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
import time
from datetime import date, timedelta
from typing import Optional

import pandas as pd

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
    overwrite: bool = False,
) -> None:
    """Store one dated fundamentals data point. By default a no-op if (symbol, metric,
    period_type, period_end) already exists — first write wins, matches
    delivery_history.py's INSERT OR IGNORE convention.

    overwrite=True switches to INSERT OR REPLACE, the repair path: a corrected re-scrape
    can then actually fix a row a scraper bug wrote wrong, instead of the archive being
    permanently write-once and only editable by hand in SQLite.
    """
    if disclosed_date is None:
        disclosed_date = period_end + timedelta(days=DISCLOSURE_LAG_DAYS)
    conflict_clause = "REPLACE" if overwrite else "IGNORE"
    try:
        with _get_conn() as conn:
            conn.execute(
                f"""INSERT OR {conflict_clause} INTO fundamentals_history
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


def _scoped_soup(soup, section_id: str):
    """Return the soup scoped to a Screener.in page section, or None when that section
    isn't present.

    Deliberately fails CLOSED. Falling back to the whole page would mean that if a
    Screener.in section id ever changes or goes missing, the caller silently harvests
    rows from the WRONG table (the quarterly-results table reuses the exact same row
    labels as the annual P&L one) and archives them under the wrong period_type. Same
    philosophy as _scrape_shareholding's docstring: a best-effort, wrong signal is worse
    than an honestly-absent one."""
    return soup.find(id=section_id)


def _extract_table_row(
    soup, row_label: str, section_id: Optional[str] = None
) -> Optional[tuple[list[str], list[float]]]:
    """Find the first table row whose first cell matches row_label, return
    (period_labels, values) for every column after the label column.

    Mirrors fundamentals_fetcher.py's proven label-matching approach (td.find_parent),
    extended to return the full row instead of just the latest column.

    Screener.in's real page puts "Quarterly Results" and annual "Profit & Loss" /
    "Balance Sheet" tables on the same page with identical row labels (e.g. "Sales").
    When section_id is given, the search is scoped to that DOM section so callers
    sharing one full-page soup across scrapers don't cross-contaminate periods from
    the wrong table — and if that section is absent, this returns None (the row is
    genuinely unavailable) rather than searching elsewhere and returning the wrong
    table's numbers. Left as None (the parameter-not-given path, semantically distinct
    from "section given but missing"), behaviour is a whole-soup search.
    """
    if section_id is None:
        search_root = soup
    else:
        search_root = _scoped_soup(soup, section_id)
        if search_root is None:
            return None
    for td in search_root.find_all("td", class_="text"):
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
# Split by DOM section: Screener.in's real page has "Profit & Loss" and "Balance Sheet"
# as two separate sections, each with its own row labels. Scoping the search per-section
# prevents cross-contamination with the "Quarterly Results" table, which reuses the exact
# same row labels (e.g. "Sales", "Net Profit").
_PROFIT_LOSS_ROW_METRICS = {
    "Sales": "revenue",
    "OPM %": "opm_pct",
    "Net Profit": "net_profit",
    "EPS in Rs": "eps",
}
_PROFIT_LOSS_SECTION_ID = "profit-loss"

_BALANCE_SHEET_ROW_METRICS = {
    "Equity Capital": "equity_capital",
    "Reserves": "reserves",
    "Borrowings": "borrowings",
}
_BALANCE_SHEET_SECTION_ID = "balance-sheet"


def _scrape_annual_financials(soup) -> list[dict]:
    """Scrape the annual P&L + balance sheet tables. Returns a flat list of
    {"metric", "period_type": "annual", "period_end", "value"} dicts, one per
    (metric, year) pair. Non-period columns (TTM, blank) are dropped.

    Each row is looked up scoped to its own DOM section (profit-loss / balance-sheet)
    so an identically-labeled row in the quarterly-results table can't be picked up
    instead (see _extract_table_row's section_id param)."""
    results: list[dict] = []
    for row_metrics, section_id in (
        (_PROFIT_LOSS_ROW_METRICS, _PROFIT_LOSS_SECTION_ID),
        (_BALANCE_SHEET_ROW_METRICS, _BALANCE_SHEET_SECTION_ID),
    ):
        for row_label, metric in row_metrics.items():
            found = _extract_table_row(soup, row_label, section_id=section_id)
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


def _scrape_quarterly_eps(soup) -> list[dict]:
    """Scrape the quarterly results table's EPS row. Used to reconstruct point-in-time
    TTM EPS for PE history computation (Task 8)."""
    found = _extract_table_row(soup, "EPS in Rs", section_id="quarters")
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
        found = _extract_table_row(soup, row_label, section_id="shareholding")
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

    if not all_rows:
        # Page fetched but every scraper came back empty -- almost always a changed
        # Screener.in DOM (section ids renamed, layout change), not "this stock has no
        # data". Don't stamp meta / count as processed: a silently broken scraper must
        # keep retrying daily, not report false success and go quiet for good.
        logger.warning(f"backfill_symbol {clean}: page fetched but 0 rows scraped, not marking backfilled")
        return 0

    for row in all_rows:
        # 'snapshot' rows (e.g. dividend payout %) are scraped live off the page — their
        # period_end IS the scrape date and the value was publicly visible that same day,
        # so no SEBI filing lag applies. Every other period_type keeps store_metric's
        # default conservative period_end + DISCLOSURE_LAG_DAYS.
        disclosed = row["period_end"] if row["period_type"] == "snapshot" else None
        store_metric(
            clean,
            row["metric"],
            row["period_type"],
            row["period_end"],
            row["value"],
            disclosed_date=disclosed,
        )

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
        if pd.isna(close) or close is None or close <= 0:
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


def get_pe_history_as_of(
    symbol: str, as_of_date: date, lookback_days: Optional[int] = None
) -> list:
    """PE values (not dates) known as of as_of_date, oldest-to-newest.

    scoring_investment.passes_valuation_check's own-PE-band check wants the full
    list[float] history; get_pe_as_of only exposes the latest scalar. lookback_days, when
    given, truncates to the most recent N entries (None = everything available).
    """
    rows = get_metric_history(symbol, "pe", "daily", as_of_date=as_of_date)
    values = [v for _, v in rows]
    if lookback_days is not None and lookback_days >= 0:
        values = values[-lookback_days:] if lookback_days > 0 else []
    return values


# Metric names archived per annual period, in AnnualFinancials field order. The archive's
# metric names and the dataclass's field names are deliberately identical.
_ANNUAL_QUALITY_METRICS = (
    "revenue", "net_profit", "opm_pct", "eps", "borrowings", "equity_capital", "reserves",
)


def build_quality_inputs(
    symbol: str, as_of_date: date, sector_pe_avg: Optional[float] = None
) -> "QualityInputs":  # noqa: F821 - imported lazily below
    """Pivot the archive's stored rows into the QualityInputs shape Stage 1 expects.

    This is the one shared adapter between the archive (I/O) and the scorer (pure), so
    Phase 2's orchestrator and any future backtester don't each reimplement the same
    pivot. Every read is as-of-dated, so the result is point-in-time safe by construction.

    sector_pe_avg is a parameter, not something this function derives: a sector average is
    a cross-symbol aggregation that belongs to an orchestrator, not to a per-symbol
    archive reader.

    The dataclass import is local and one-directional by design — the data layer may
    depend on the scoring layer's pure dataclass shapes, but scoring_investment.py must
    never import this module (that would break its statelessness guarantee).
    """
    from src.core.scoring_investment import AnnualFinancials, QualityInputs

    annual_rows: dict = {}
    for metric in _ANNUAL_QUALITY_METRICS:
        for period_end, value in get_metric_history(symbol, metric, "annual", as_of_date=as_of_date):
            annual_rows.setdefault(period_end, {})[metric] = value

    annual_history = [
        AnnualFinancials(
            period_end=period_end,
            revenue=vals.get("revenue"),
            net_profit=vals.get("net_profit"),
            opm_pct=vals.get("opm_pct"),
            eps=vals.get("eps"),
            borrowings=vals.get("borrowings"),
            equity_capital=vals.get("equity_capital"),
            reserves=vals.get("reserves"),
        )
        for period_end, vals in sorted(annual_rows.items())
    ]

    return QualityInputs(
        annual_history=annual_history,
        current_pe=get_pe_as_of(symbol, as_of_date),
        sector_pe_avg=sector_pe_avg,
        own_pe_history=get_pe_history_as_of(symbol, as_of_date),
    )
