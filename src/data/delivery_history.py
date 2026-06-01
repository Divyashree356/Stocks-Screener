"""Delivery % history — SQLite persistence + NSE bhavcopy bootstrap."""

import logging
import os
import sqlite3
from datetime import date, timedelta
from typing import Optional

logger = logging.getLogger(__name__)

_DB_PATH = "data/btst.db"

# A full NSE EQ bhavcopy has ~2400-2470 rows. NSE sometimes serves a partial/early
# file (~100 rows) that returns HTTP 200. Only mark a date "done" when the row count
# looks complete — otherwise leave it unmarked so the next run refetches the full file.
_MIN_BHAVCOPY_EQ_ROWS = 1500

# Retention for delivery history. Live only needs a 60-day baseline, but the simulator
# backtests over long windows and needs deep history. 2 years covers any realistic sim
# period; delivery rows are tiny (~2460/trading day). Was 85 days — too short for sim.
_DELIVERY_RETENTION_DAYS = 730

# Calendar days of delivery to fetch BEFORE a sim's start_date, so day-1 trades already
# have a z-score baseline (z-score needs ~60 trading days ≈ 90 calendar days of history).
_DELIVERY_BASELINE_LOOKBACK_DAYS = 90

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
    conn.execute("""
        CREATE TABLE IF NOT EXISTS delivery_meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS delivery_bulk_dates (
            date TEXT PRIMARY KEY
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
        if sum(1 for v in values if v > 0) < cfg.DELIVERY_MIN_NONZERO_DAYS:
            return None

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
        if sum(1 for v in values if v > 0) < cfg.DELIVERY_MIN_NONZERO_DAYS:
            return None
        mean = sum(values) / len(values)
        variance = sum((v - mean) ** 2 for v in values) / (len(values) - 1) if len(values) > 1 else 0
        std = variance ** 0.5

        if std == 0:
            return 0.0
        return round((latest - mean) / std, 2)

    except Exception as e:
        logger.debug(f"get_delivery_zscore_as_of failed {symbol} {as_of_date}: {e}")
        return None


def get_latest_bulk_date() -> Optional[date]:
    """Return the newest trading day for which a full bhavcopy was bulk-loaded.

    This is the last COMPLETED trading day's delivery (published EOD). Used as the
    authoritative live delivery source: deterministic, complete, no per-symbol NSE
    hammering. Returns None if no bulk fetch has run yet.
    """
    try:
        with _get_conn() as conn:
            row = conn.execute(
                "SELECT MAX(date) FROM delivery_bulk_dates"
            ).fetchone()
        return date.fromisoformat(row[0]) if row and row[0] else None
    except Exception as e:
        logger.debug(f"get_latest_bulk_date failed: {e}")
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


def bulk_refresh_delivery() -> int:
    """Fetch full-market bhavcopy (all EQ stocks) for missing trading days and prune old rows.

    First ever run: backfills 90 trading days (~130 calendar days).
    Subsequent runs: fetches only days since last refresh (typically 1 day).
    Skips entirely if already run today.
    Prunes rows older than 85 calendar days after successful fetch.
    Returns total rows inserted.
    """
    import requests

    try:
        with _get_conn() as conn:
            row = conn.execute(
                "SELECT value FROM delivery_meta WHERE key = 'last_refresh'"
            ).fetchone()
        last_refresh = date.fromisoformat(row[0]) if row else None
    except Exception as e:
        logger.debug(f"bulk_refresh_delivery: meta read failed: {e}")
        last_refresh = None

    today = date.today()
    if last_refresh == today:
        logger.debug("bulk_refresh_delivery: already refreshed today, skipping")
        return 0

    # First run: go back far enough for 90 trading days (~130 calendar days)
    # Subsequent runs: go back from last_refresh
    if last_refresh is None:
        fetch_from = today - timedelta(days=130)
    else:
        fetch_from = last_refresh

    try:
        session = requests.Session()
        session.headers.update({
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.5",
            "Referer": "https://www.nseindia.com",
        })
        try:
            session.get("https://www.nseindia.com", timeout=10)
        except Exception:
            pass

        stored = 0
        any_incomplete = False  # a date returned a partial file → don't advance last_refresh
        check_date = fetch_from

        while check_date < today:
            if check_date.weekday() >= 5:
                check_date += timedelta(days=1)
                continue

            date_iso = check_date.isoformat()

            # Skip only if this date was previously bulk-fetched (full 1800-stock download)
            # Dates partially populated via record_delivery() are NOT in delivery_bulk_dates
            with _get_conn() as conn:
                bulk_done = conn.execute(
                    "SELECT 1 FROM delivery_bulk_dates WHERE date = ?", (date_iso,)
                ).fetchone()
            if bulk_done:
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
                    logger.debug(f"bulk_refresh {date_str}: unexpected header: {header[:5]}")
                    check_date += timedelta(days=1)
                    continue

                day_stored = 0
                with _get_conn() as conn:
                    for line in lines[1:]:
                        parts = [p.strip() for p in line.split(",")]
                        if len(parts) <= max(sym_idx, series_idx, deliv_idx):
                            continue
                        if parts[series_idx] != "EQ":
                            continue
                        try:
                            pct = float(parts[deliv_idx])
                            conn.execute(
                                "INSERT OR IGNORE INTO delivery_history (symbol, date, delivery_pct) VALUES (?, ?, ?)",
                                (parts[sym_idx], date_iso, pct),
                            )
                            day_stored += 1
                        except (ValueError, IndexError):
                            pass
                    # Completeness guard: only mark this date done if the file looked full.
                    # A partial file (HTTP 200 but ~100 rows) stays unmarked → refetched next run.
                    if day_stored >= _MIN_BHAVCOPY_EQ_ROWS:
                        conn.execute(
                            "INSERT OR IGNORE INTO delivery_bulk_dates (date) VALUES (?)", (date_iso,)
                        )
                    else:
                        any_incomplete = True
                        logger.debug(
                            f"bulk_refresh {date_str}: only {day_stored} rows (<{_MIN_BHAVCOPY_EQ_ROWS}) — "
                            f"partial file, not marking done; will refetch"
                        )

                stored += day_stored
                logger.debug(f"bulk_refresh {date_str}: stored {day_stored} rows")

            except Exception as exc:
                logger.debug(f"bulk_refresh fetch {date_str} failed: {exc}")

            check_date += timedelta(days=1)

        # Prune rows older than the retention window (2y — deep enough for sim backtests)
        if stored > 0 or last_refresh is not None:
            cutoff = (today - timedelta(days=_DELIVERY_RETENTION_DAYS)).isoformat()
            with _get_conn() as conn:
                conn.execute("DELETE FROM delivery_history WHERE date < ?", (cutoff,))
                conn.execute("DELETE FROM delivery_bulk_dates WHERE date < ?", (cutoff,))

        # Record last refresh date — but only if every target date came in complete.
        # If a partial file was served, leave last_refresh stale so the next scan retries
        # (instead of the once-per-day skip locking in a partial day until tomorrow).
        if not any_incomplete:
            with _get_conn() as conn:
                conn.execute(
                    "INSERT OR REPLACE INTO delivery_meta (key, value) VALUES ('last_refresh', ?)",
                    (today.isoformat(),),
                )

        logger.info(f"bulk_refresh_delivery: stored {stored} rows, pruned rows before {cutoff if stored > 0 or last_refresh is not None else 'n/a'}")
        return stored

    except Exception as e:
        logger.debug(f"bulk_refresh_delivery failed: {e}")
        return 0


def get_delivery_trend_score_as_of(symbol: str, as_of_date: date, min_signal_coverage: int = 15) -> Optional[int]:
    """Same as get_delivery_trend_score but anchored to as_of_date — no look-ahead bias.

    Used by paper trader: fetches the 60 rows before as_of_date so the score
    reflects only data available on the signal date.
    """
    try:
        with _get_conn() as conn:
            rows = conn.execute(
                "SELECT delivery_pct FROM delivery_history WHERE symbol = ? AND date < ? ORDER BY date DESC LIMIT 60",
                (symbol.upper(), as_of_date.isoformat()),
            ).fetchall()

        if len(rows) < min_signal_coverage:
            return None

        values = [r[0] for r in rows]
        signal_vals = values[:20]
        baseline_vals = values[20:]

        if len(signal_vals) < min_signal_coverage:
            return None
        if len(baseline_vals) < 10:
            return None

        signal_mean = sum(signal_vals) / len(signal_vals)
        baseline_mean = sum(baseline_vals) / len(baseline_vals)

        if baseline_mean == 0:
            return 0

        variance = sum((v - baseline_mean) ** 2 for v in baseline_vals) / (len(baseline_vals) - 1)
        baseline_std = variance ** 0.5

        if baseline_std == 0:
            ratio = signal_mean / baseline_mean
            if ratio >= 1.3:
                return 3
            elif ratio >= 1.15:
                return 2
            elif ratio >= 1.0:
                return 1
            return 0

        z = (signal_mean - baseline_mean) / baseline_std
        if z >= 1.5:
            return 3
        elif z >= 0.8:
            return 2
        elif z >= 0.2:
            return 1
        return 0

    except Exception as e:
        logger.debug(f"get_delivery_trend_score_as_of failed {symbol} {as_of_date}: {e}")
        return None


def get_delivery_trend_score(symbol: str, min_signal_coverage: int = 15) -> Optional[int]:
    """Sustained delivery trend score for long mode (0-3 pts).

    Compares average delivery % over last 20 trading days vs the 21-60 day baseline
    for the same stock. High recent average relative to baseline = institutional accumulation.

    Returns None if insufficient data (fewer than min_signal_coverage days in signal window,
    or fewer than 10 days in baseline window).
    """
    try:
        with _get_conn() as conn:
            rows = conn.execute(
                "SELECT delivery_pct FROM delivery_history WHERE symbol = ? ORDER BY date DESC LIMIT 60",
                (symbol.upper(),),
            ).fetchall()

        if len(rows) < min_signal_coverage:
            return None

        values = [r[0] for r in rows]
        signal_vals = values[:max(20, min_signal_coverage)]
        baseline_vals = values[max(20, min_signal_coverage):]
        if len(baseline_vals) < 10:
            return None

        signal_mean = sum(signal_vals) / len(signal_vals)
        baseline_mean = sum(baseline_vals) / len(baseline_vals)

        if baseline_mean == 0:
            return 0

        variance = sum((v - baseline_mean) ** 2 for v in baseline_vals) / (len(baseline_vals) - 1)
        baseline_std = variance ** 0.5

        if baseline_std == 0:
            # No variation in baseline — use simple ratio
            ratio = signal_mean / baseline_mean
            if ratio >= 1.3:
                return 3
            elif ratio >= 1.15:
                return 2
            elif ratio >= 1.0:
                return 1
            return 0

        z = (signal_mean - baseline_mean) / baseline_std
        if z >= 1.5:
            return 3
        elif z >= 0.8:
            return 2
        elif z >= 0.2:
            return 1
        return 0

    except Exception as e:
        logger.debug(f"get_delivery_trend_score failed {symbol}: {e}")
        return None


def bootstrap_bulk(symbols: list, start_date: date) -> int:
    """Download bhavcopy CSVs once per trading day and store delivery % for the sim window.

    One HTTP request per day covers the whole market. Stores the FULL bhavcopy (all EQ
    symbols), not just `symbols` — so the sim and live share one complete, clean store and
    a date is never marked "done" while sparse (which would make live skip it). `symbols`
    is now only a hint for what the caller cares about; it does not restrict what's stored.

    Fetches from `start_date − _DELIVERY_BASELINE_LOOKBACK_DAYS` so day-1 trades already
    have a z-score baseline. Returns total rows stored.
    """
    import requests

    stored = 0
    fetch_from = start_date - timedelta(days=_DELIVERY_BASELINE_LOOKBACK_DAYS)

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
        check_date = fetch_from

        while check_date < today:
            if check_date.weekday() >= 5:
                check_date += timedelta(days=1)
                continue

            # skip only if this date was previously bulk-fetched — COUNT(*) > 0 is wrong because
            # record_delivery() (live scan) inserts 1-2 rows per stock, making bootstrap skip the
            # full bhavcopy download and leaving that date sparse in the DB
            date_iso = check_date.isoformat()
            with _get_conn() as conn:
                bulk_done = conn.execute(
                    "SELECT 1 FROM delivery_bulk_dates WHERE date = ?", (date_iso,)
                ).fetchone()
            if bulk_done:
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
                        if parts[series_idx] != "EQ":  # store full market, not just `symbols`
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
                    # Completeness guard (same as bulk_refresh): only mark done if full,
                    # so a partial file doesn't lock live out of refetching the date.
                    if day_stored >= _MIN_BHAVCOPY_EQ_ROWS:
                        conn.execute(
                            "INSERT OR IGNORE INTO delivery_bulk_dates (date) VALUES (?)", (date_iso,)
                        )

                stored += day_stored
                logger.debug(f"bootstrap_bulk {date_str}: stored {day_stored} rows")

            except Exception as exc:
                logger.debug(f"bootstrap_bulk fetch {date_str} failed: {exc}")

            check_date += timedelta(days=1)

    except Exception as e:
        logger.debug(f"bootstrap_bulk failed: {e}")

    logger.info(f"bootstrap_bulk: total {stored} rows stored (full-market bhavcopy)")
    return stored
