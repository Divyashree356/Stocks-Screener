"""Delivery % history — SQLite persistence + NSE bhavcopy bootstrap."""

import logging
import os
import sqlite3
import time
from contextlib import contextmanager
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
# 2026-11-28: was 730 — a live scan's refresh pruned everything older than 2y and silently
# starved the 3y sim's TRAIN window of delivery data (171 → 131 trades). 4y covers 3y + 90d warmup.
_DELIVERY_RETENTION_DAYS = 1460

# Calendar days of delivery to fetch BEFORE a sim's start_date, so day-1 trades already
# have a z-score baseline (z-score needs ~60 trading days ≈ 90 calendar days of history).
_DELIVERY_BASELINE_LOOKBACK_DAYS = 90

# Missing bhavcopy only retried when the date is this recent (review fix #2)
_RETRY_RECENT_DAYS = 7

# P4-2: NSE renames. New name → old name. Lookups for the new name also read the old
# name's rows (dates don't overlap), so the 60-day baseline survives the rename.
SYMBOL_ALIASES = {
    "ICICILIFE": "ICICIPRULI",   # 2026-10-23
    "LTM": "LTIM",               # 2026-02-27
    "TMPV": "TATAMOTORS",        # 2025-10-24 (Tata Motors → TM Passenger Vehicles, same listing)
    "ETERNAL": "ZOMATO",         # 2025-04-09
}


def _names(symbol: str) -> tuple:
    """(symbol, old_name) for an IN (?, ?) lookup; old_name = symbol when not renamed."""
    s = symbol.upper().replace(".NS", "").replace(".BO", "")
    return s, SYMBOL_ALIASES.get(s, s)


# Per-process guard: each symbol bootstrapped at most once per run
_bootstrap_attempted: set = set()


_schema_ready: set = set()  # DB paths whose tables already exist (skip CREATE each call)


@contextmanager
def _get_conn():
    """Connection as a context manager: commit on success, rollback on error, ALWAYS close.

    P4-4c: was a bare `sqlite3.connect` used as `with _get_conn() as conn:` — sqlite's own
    context manager commits but never closes, so every lookup leaked a connection.
    """
    os.makedirs("data", exist_ok=True)
    conn = sqlite3.connect(_DB_PATH)
    try:
        if _DB_PATH not in _schema_ready:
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
            _schema_ready.add(_DB_PATH)
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# ── P4-1: no holiday "phantom" days ───────────────────────────────────────────

def _skip_date(d: date) -> bool:
    """Weekend or known NSE holiday → no bhavcopy to fetch."""
    from src.market.market_hours import NSE_HOLIDAYS
    return d.weekday() >= 5 or d.isoformat() in NSE_HOLIDAYS


def _now_ist():
    from src.market.market_hours import get_current_ist_time
    return get_current_ist_time()


_BHAVCOPY_READY_HOUR = 18  # NSE publishes the day's sec_bhavdata_full file ~18:00–19:00 IST


def _refresh_end_date(now_ist) -> date:
    """Newest date worth requesting: today after 18:00 on a trading day, else the previous
    trading day (review fix #3 — evening scans need today's delivery, like the sim)."""
    d = now_ist.date()
    if not _skip_date(d) and now_ist.hour >= _BHAVCOPY_READY_HOUR:
        return d
    d -= timedelta(days=1)
    while _skip_date(d):
        d -= timedelta(days=1)
    return d


def _parse_bhavcopy(text: str, check_date: date) -> Optional[list]:
    """[(symbol, delivery_pct)] for EQ rows, or None if the file is unusable.

    Rejects the whole file when its DATE1 column is for another day: NSE used to serve
    the previous day's file on holiday URLs → 38 exact-copy "phantom" days in the DB.
    """
    from datetime import datetime
    lines = text.splitlines() if text else []
    if not lines:
        return None
    header = [h.strip() for h in lines[0].split(",")]
    try:
        sym_idx, series_idx, deliv_idx = header.index("SYMBOL"), header.index("SERIES"), header.index("DELIV_PER")
    except ValueError:
        return None
    date_idx = header.index("DATE1") if "DATE1" in header else None
    out = []
    for line in lines[1:]:
        parts = [p.strip() for p in line.split(",")]
        if len(parts) <= max(sym_idx, series_idx, deliv_idx):
            continue
        if date_idx is not None and len(parts) > date_idx:
            try:
                if datetime.strptime(parts[date_idx], "%d-%b-%Y").date() != check_date:
                    logger.debug(f"bhavcopy for {check_date}: file dated {parts[date_idx]} — phantom, skipped")
                    return None
            except ValueError:
                pass
            date_idx = None  # one row is enough to confirm the file's date
        if parts[series_idx] != "EQ":
            continue
        try:
            out.append((parts[sym_idx], float(parts[deliv_idx])))
        except ValueError:
            pass
    return out


def find_phantom_delivery_days(min_rows: int = 2, same_frac: float = 0.99) -> list:
    """Dates whose delivery rows are (≥99%) identical to the previous stored date."""
    with _get_conn() as conn:
        dates = [r[0] for r in conn.execute("SELECT DISTINCT date FROM delivery_history ORDER BY date")]
        bad = []
        for prev, cur in zip(dates, dates[1:]):
            n, same = conn.execute(
                """SELECT COUNT(*), SUM(CASE WHEN b.delivery_pct = a.delivery_pct THEN 1 ELSE 0 END)
                   FROM delivery_history a LEFT JOIN delivery_history b
                     ON b.symbol = a.symbol AND b.date = ?
                   WHERE a.date = ?""", (prev, cur)).fetchone()
            if n >= min_rows and (same or 0) / n >= same_frac:
                bad.append(cur)
    return bad


def purge_phantom_delivery_days(dry_run: bool = True) -> list:
    """Delete phantom days from delivery_history + delivery_bulk_dates. Back up the DB first."""
    bad = find_phantom_delivery_days()
    if bad and not dry_run:
        with _get_conn() as conn:
            conn.executemany("DELETE FROM delivery_history WHERE date = ?", [(d,) for d in bad])
            conn.executemany("DELETE FROM delivery_bulk_dates WHERE date = ?", [(d,) for d in bad])
    return bad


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
                "SELECT delivery_pct FROM delivery_history WHERE symbol IN (?, ?) ORDER BY date DESC LIMIT 60",
                (*_names(symbol),),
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
                "SELECT delivery_pct FROM delivery_history WHERE symbol IN (?, ?) AND date < ? ORDER BY date DESC LIMIT 60",
                (*_names(symbol), as_of_date.isoformat()),
            ).fetchall()
            # Also get the value ON that exact date
            today_row = conn.execute(
                # prefer the current name's row if both names ever have one on the same date
                "SELECT delivery_pct FROM delivery_history WHERE symbol IN (?, ?) AND date = ? "
                "ORDER BY symbol = ? DESC LIMIT 1",
                (*_names(symbol), as_of_date.isoformat(), _names(symbol)[0]),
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


_bulk_date_cache: Optional[tuple] = None  # (fetched_at_monotonic, date | None)
_BULK_DATE_TTL_S = 300


def _reset_bulk_date_cache() -> None:
    global _bulk_date_cache
    _bulk_date_cache = None


def get_latest_bulk_date() -> Optional[date]:
    """Return the newest trading day for which a full bhavcopy was bulk-loaded.

    This is the last COMPLETED trading day's delivery (published EOD). Used as the
    authoritative live delivery source: deterministic, complete, no per-symbol NSE
    hammering. Returns None if no bulk fetch has run yet.
    P4-4c: cached 5 min (was one DB read per stock per scan); refresh/bootstrap reset it.
    """
    global _bulk_date_cache
    if _bulk_date_cache is not None and time.monotonic() - _bulk_date_cache[0] < _BULK_DATE_TTL_S:
        return _bulk_date_cache[1]
    try:
        with _get_conn() as conn:
            row = conn.execute(
                "SELECT MAX(date) FROM delivery_bulk_dates"
            ).fetchone()
        val = date.fromisoformat(row[0]) if row and row[0] else None
        _bulk_date_cache = (time.monotonic(), val)
        return val
    except Exception as e:
        logger.debug(f"get_latest_bulk_date failed: {e}")
        return None


def get_historical_delivery(symbol: str, trade_date: date) -> Optional[float]:
    """Return delivery % for a specific symbol + date from stored history. Returns None if not found."""
    try:
        with _get_conn() as conn:
            row = conn.execute(
                # prefer the current name's row if both names ever have one on the same date
                "SELECT delivery_pct FROM delivery_history WHERE symbol IN (?, ?) AND date = ? "
                "ORDER BY symbol = ? DESC LIMIT 1",
                (*_names(symbol), trade_date.isoformat(), _names(symbol)[0]),
            ).fetchone()
        return float(row[0]) if row else None
    except Exception as e:
        logger.debug(f"get_historical_delivery failed {symbol} {trade_date}: {e}")
        return None


def bulk_refresh_delivery() -> int:
    """Fetch full-market bhavcopy (all EQ stocks) for missing trading days and prune old rows.

    First ever run: backfills 90 trading days (~130 calendar days).
    Subsequent runs: fetches only days since last refresh (typically 1 day).
    Skips (no network) when every trading day up to _refresh_end_date is loaded.
    Prunes rows older than 85 calendar days after successful fetch.
    Returns total rows inserted.
    """
    import requests
    _reset_bulk_date_cache()  # P4-4c: new dates may land

    try:
        with _get_conn() as conn:
            row = conn.execute(
                "SELECT value FROM delivery_meta WHERE key = 'last_refresh'"
            ).fetchone()
        last_refresh = date.fromisoformat(row[0]) if row else None
    except Exception as e:
        logger.debug(f"bulk_refresh_delivery: meta read failed: {e}")
        last_refresh = None

    now = _now_ist()
    today = now.date()
    end = _refresh_end_date(now)

    # First run: go back far enough for 90 trading days (~130 calendar days)
    # Subsequent runs: go back from last_refresh
    if last_refresh is None:
        fetch_from = today - timedelta(days=130)
    else:
        fetch_from = last_refresh

    # Nothing to fetch (every trading day up to `end` already bulk-loaded) → no network.
    # Replaces the old once-per-day skip, which blocked the evening fetch of today's file.
    try:
        with _get_conn() as conn:
            done = {r[0] for r in conn.execute(
                "SELECT date FROM delivery_bulk_dates WHERE date >= ?", (fetch_from.isoformat(),))}
    except Exception:
        done = set()
    d, needed = fetch_from, False
    while d <= end:
        if not _skip_date(d) and d.isoformat() not in done:
            needed = True
            break
        d += timedelta(days=1)
    if not needed:
        logger.debug("bulk_refresh_delivery: up to date, skipping")
        return 0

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

        while check_date <= end:
            if _skip_date(check_date):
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
                    # P4-4a: trading day with no file yet (or NSE hiccup) → retry next scan,
                    # don't advance last_refresh past it (was: day silently lost forever).
                    # Retry only recent days (file may not be published yet / NSE hiccup).
                    # Older 404s = unknown holiday or permanent archive gap → don't block forever.
                    if (today - check_date).days <= _RETRY_RECENT_DAYS:
                        any_incomplete = True
                    logger.debug(f"bulk_refresh {date_str}: HTTP {resp.status_code}")
                    check_date += timedelta(days=1)
                    continue

                rows = _parse_bhavcopy(resp.text, check_date)
                if rows is None:  # empty, bad header, or phantom (file for another day)
                    check_date += timedelta(days=1)
                    continue

                with _get_conn() as conn:
                    conn.executemany(
                        "INSERT OR IGNORE INTO delivery_history (symbol, date, delivery_pct) VALUES (?, ?, ?)",
                        [(sym, date_iso, pct) for sym, pct in rows],
                    )
                    day_stored = len(rows)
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
                if (today - check_date).days <= _RETRY_RECENT_DAYS:
                    any_incomplete = True  # P4-4a: network error on a recent day → retry next scan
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
                "SELECT delivery_pct FROM delivery_history WHERE symbol IN (?, ?) AND date < ? ORDER BY date DESC LIMIT 60",
                (*_names(symbol), as_of_date.isoformat()),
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
                "SELECT delivery_pct FROM delivery_history WHERE symbol IN (?, ?) ORDER BY date DESC LIMIT 60",
                (*_names(symbol),),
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
    _reset_bulk_date_cache()  # P4-4c: new dates may land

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
            if _skip_date(check_date):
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

                rows = _parse_bhavcopy(resp.text, check_date)  # full market EQ; None = phantom/bad
                if rows is None:
                    check_date += timedelta(days=1)
                    continue

                with _get_conn() as conn:
                    conn.executemany(
                        "INSERT OR IGNORE INTO delivery_history (symbol, date, delivery_pct) VALUES (?, ?, ?)",
                        [(sym, date_iso, pct) for sym, pct in rows],
                    )
                    day_stored = len(rows)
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
