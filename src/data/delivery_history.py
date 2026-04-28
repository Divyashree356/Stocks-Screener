"""Delivery % history — SQLite persistence + NSE bhavcopy bootstrap."""

import logging
import os
import sqlite3
from datetime import date, timedelta
from typing import Optional

logger = logging.getLogger(__name__)

_DB_PATH = "data/btst.db"

# Per-process guard: each symbol bootstrapped at most once per run
_bootstrap_attempted: set = set()


def _get_conn() -> sqlite3.Connection:
    os.makedirs("data", exist_ok=True)
    conn = sqlite3.connect(_DB_PATH)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS delivery_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            symbol TEXT NOT NULL,
            date TEXT NOT NULL,
            delivery_pct REAL NOT NULL,
            UNIQUE(symbol, date)
        )
    """)
    conn.commit()
    return conn


def record_delivery(symbol: str, delivery_pct: float) -> None:
    """Store today's delivery % (no-op if already recorded today)."""
    today = date.today().isoformat()
    try:
        with _get_conn() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO delivery_history (symbol, date, delivery_pct) VALUES (?, ?, ?)",
                (symbol.upper(), today, delivery_pct),
            )
    except Exception as e:
        logger.debug(f"record_delivery failed {symbol}: {e}")


def get_delivery_zscore(symbol: str, min_days: int = None) -> Optional[float]:
    """Z-score of latest delivery % vs per-stock rolling baseline (last 60 days).

    Returns None when fewer than min_days rows stored (not enough baseline yet).
    """
    import config as cfg
    if min_days is None:
        min_days = cfg.DELIVERY_MIN_HISTORY

    try:
        with _get_conn() as conn:
            rows = conn.execute(
                "SELECT delivery_pct FROM delivery_history WHERE symbol = ? ORDER BY date DESC LIMIT 60",
                (symbol.upper(),),
            ).fetchall()

        if len(rows) < min_days:
            return None

        values = [r[0] for r in rows]
        latest = values[0]
        mean = sum(values) / len(values)
        variance = sum((v - mean) ** 2 for v in values) / (len(values) - 1)
        std = variance ** 0.5

        if std == 0:
            return 0.0

        return round((latest - mean) / std, 2)

    except Exception as e:
        logger.debug(f"get_delivery_zscore failed {symbol}: {e}")
        return None


def bootstrap_delivery_history(symbol: str, days: int = 30) -> int:
    """Fetch last N trading days of delivery % from NSE bhavcopy CSVs.

    NSE publishes full bhavcopy with DELIV_PER column daily. Stores rows into
    delivery_history table. Returns count of rows stored.

    Silently returns 0 on any fetch failure (z-score fallback to fixed thresholds).
    """
    import requests

    clean = symbol.upper()
    stored = 0
    logger.info(f"Bootstrapping delivery history for {clean} (fetching up to {days} trading days from NSE bhavcopy)...")

    try:
        session = requests.Session()
        session.headers.update({
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.5",
            "Referer": "https://www.nseindia.com",
        })
        # Prime NSE session cookie (needed to avoid 403)
        try:
            session.get("https://www.nseindia.com", timeout=10)
        except Exception:
            pass  # proceed anyway — cookie prime is best-effort

        today = date.today()
        checked = 0
        offset = 1

        while stored < days and offset < days + 60:  # extra buffer for holidays
            check_date = today - timedelta(days=offset)
            offset += 1

            if check_date.weekday() >= 5:  # skip Sat/Sun
                continue
            checked += 1

            date_str = check_date.strftime("%d%m%Y")
            url = f"https://archives.nseindia.com/products/content/sec_bhavdata_full_{date_str}.csv"

            try:
                resp = session.get(url, timeout=15)
                if resp.status_code != 200:
                    continue

                lines = resp.text.splitlines()
                if not lines:
                    continue

                # Parse header to find column indices by name (resilient to NSE format changes)
                header = [h.strip() for h in lines[0].split(",")]
                try:
                    sym_idx    = header.index("SYMBOL")
                    series_idx = header.index("SERIES")
                    deliv_idx  = header.index("DELIV_PER")
                except ValueError:
                    logger.debug(f"bhavcopy {date_str}: unexpected header format: {header[:5]}")
                    continue

                for line in lines[1:]:
                    parts = [p.strip() for p in line.split(",")]
                    if len(parts) <= max(sym_idx, series_idx, deliv_idx):
                        continue
                    if parts[sym_idx] == clean and parts[series_idx] == "EQ":
                        try:
                            pct = float(parts[deliv_idx])
                            with _get_conn() as conn:
                                conn.execute(
                                    "INSERT OR IGNORE INTO delivery_history (symbol, date, delivery_pct) VALUES (?, ?, ?)",
                                    (clean, check_date.isoformat(), pct),
                                )
                            stored += 1
                        except (ValueError, IndexError):
                            pass
                        break  # found symbol in this day's file

            except Exception as exc:
                logger.debug(f"bhavcopy fetch {date_str} failed: {exc}")

    except Exception as e:
        logger.debug(f"bootstrap_delivery_history failed {symbol}: {e}")

    logger.debug(f"bootstrap_delivery_history {symbol}: stored {stored} rows")
    return stored


def get_delivery_zscore_as_of(symbol: str, as_of_date: date, min_days: int = None) -> Optional[float]:
    """Z-score of delivery % on as_of_date vs the 60 days BEFORE it (historical baseline).

    Used by paper trader — avoids look-ahead bias by only using data available on that date.
    """
    import config as cfg
    if min_days is None:
        min_days = cfg.DELIVERY_MIN_HISTORY

    try:
        with _get_conn() as conn:
            rows = conn.execute(
                "SELECT delivery_pct FROM delivery_history WHERE symbol = ? AND date < ? ORDER BY date DESC LIMIT 60",
                (symbol.upper(), as_of_date.isoformat()),
            ).fetchall()
            # Also get the value ON that exact date
            today_row = conn.execute(
                "SELECT delivery_pct FROM delivery_history WHERE symbol = ? AND date = ?",
                (symbol.upper(), as_of_date.isoformat()),
            ).fetchone()

        if today_row is None:
            return None
        if len(rows) < min_days:
            return None

        latest = float(today_row[0])
        values = [r[0] for r in rows]
        mean = sum(values) / len(values)
        variance = sum((v - mean) ** 2 for v in values) / (len(values) - 1) if len(values) > 1 else 0
        std = variance ** 0.5

        if std == 0:
            return 0.0
        return round((latest - mean) / std, 2)

    except Exception as e:
        logger.debug(f"get_delivery_zscore_as_of failed {symbol} {as_of_date}: {e}")
        return None


def get_historical_delivery(symbol: str, trade_date: date) -> Optional[float]:
    """Return delivery % for a specific symbol + date from stored history. Returns None if not found."""
    try:
        with _get_conn() as conn:
            row = conn.execute(
                "SELECT delivery_pct FROM delivery_history WHERE symbol = ? AND date = ?",
                (symbol.upper(), trade_date.isoformat()),
            ).fetchone()
        return float(row[0]) if row else None
    except Exception as e:
        logger.debug(f"get_historical_delivery failed {symbol} {trade_date}: {e}")
        return None


def bootstrap_bulk(symbols: list, start_date: date) -> int:
    """Download bhavcopy CSVs once per trading day and store delivery % for all requested symbols.

    Much faster than per-symbol bootstrap: one HTTP request per day covers all symbols.
    Returns total rows stored across all symbols.
    """
    import requests

    clean_symbols = {s.upper().replace(".NS", "").replace(".BO", "") for s in symbols}
    stored = 0

    try:
        session = requests.Session()
        session.headers.update({
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
            "Referer": "https://www.nseindia.com",
        })
        try:
            session.get("https://www.nseindia.com", timeout=10)
        except Exception:
            pass

        today = date.today()
        check_date = start_date

        while check_date < today:
            if check_date.weekday() >= 5:
                check_date += timedelta(days=1)
                continue

            date_str = check_date.strftime("%d%m%Y")
            url = f"https://archives.nseindia.com/products/content/sec_bhavdata_full_{date_str}.csv"

            try:
                resp = session.get(url, timeout=15)
                if resp.status_code != 200:
                    check_date += timedelta(days=1)
                    continue

                lines = resp.text.splitlines()
                if not lines:
                    check_date += timedelta(days=1)
                    continue

                header = [h.strip() for h in lines[0].split(",")]
                try:
                    sym_idx    = header.index("SYMBOL")
                    series_idx = header.index("SERIES")
                    deliv_idx  = header.index("DELIV_PER")
                except ValueError:
                    check_date += timedelta(days=1)
                    continue

                day_stored = 0
                with _get_conn() as conn:
                    for line in lines[1:]:
                        parts = [p.strip() for p in line.split(",")]
                        if len(parts) <= max(sym_idx, series_idx, deliv_idx):
                            continue
                        sym = parts[sym_idx]
                        if sym not in clean_symbols or parts[series_idx] != "EQ":
                            continue
                        try:
                            pct = float(parts[deliv_idx])
                            conn.execute(
                                "INSERT OR IGNORE INTO delivery_history (symbol, date, delivery_pct) VALUES (?, ?, ?)",
                                (sym, check_date.isoformat(), pct),
                            )
                            day_stored += 1
                        except (ValueError, IndexError):
                            pass

                stored += day_stored
                logger.debug(f"bootstrap_bulk {date_str}: stored {day_stored} rows")

            except Exception as exc:
                logger.debug(f"bootstrap_bulk fetch {date_str} failed: {exc}")

            check_date += timedelta(days=1)

    except Exception as e:
        logger.debug(f"bootstrap_bulk failed: {e}")

    logger.info(f"bootstrap_bulk: total {stored} rows stored for {len(clean_symbols)} symbols")
    return stored
