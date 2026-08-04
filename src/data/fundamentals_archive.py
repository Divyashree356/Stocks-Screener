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
