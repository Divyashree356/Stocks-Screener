"""SQLite database manager — single btst.db for all storage."""

import sqlite3
from pathlib import Path
from typing import List, Optional


_DEFAULT_DB_PATH = "data/btst.db"
_initialized_paths: set = set()


def get_db() -> sqlite3.Connection:
    """Return an initialized btst.db connection (auto-creates tables on first call only)."""
    db = DatabaseManager(_DEFAULT_DB_PATH)
    db.initialize()
    return db.get_connection()


class DatabaseManager:
    """Manages SQLite database."""

    def __init__(self, db_path: str = _DEFAULT_DB_PATH):
        self.db_path = db_path

    def initialize(self) -> None:
        """Create all tables if they don't exist."""
        if self.db_path in _initialized_paths:
            return
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        conn = self.get_connection()
        cursor = conn.cursor()

        # ── Delivery history ──────────────────────────────────────
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS delivery_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                symbol TEXT NOT NULL,
                date TEXT NOT NULL,
                delivery_pct REAL NOT NULL,
                UNIQUE(symbol, date)
            )
        """)

        # ── Positions (replaces positions.json + portfolios/*.json) ──
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS positions (
                id TEXT PRIMARY KEY,
                portfolio TEXT NOT NULL DEFAULT 'paper',
                symbol TEXT NOT NULL,
                entry_price REAL,
                entry_date TEXT,
                shares INTEGER,
                position_value REAL,
                hard_stop_price REAL,
                first_target_price REAL,
                second_target_price REAL,
                confidence_score INTEGER,
                market_cap_category TEXT,
                regime_at_entry TEXT,
                sector TEXT,
                current_price REAL,
                current_pnl_pct REAL,
                current_pnl_amount REAL,
                days_held INTEGER DEFAULT 0,
                days_remaining INTEGER DEFAULT 0,
                trailing_stop_price REAL,
                trailing_stop_active INTEGER DEFAULT 0,
                sl_at_breakeven INTEGER DEFAULT 0,
                pyramid_triggered INTEGER DEFAULT 0,
                pyramid_date TEXT,
                status TEXT DEFAULT 'open',
                exit_price REAL,
                exit_date TEXT,
                exit_reason TEXT,
                final_pnl_pct REAL,
                volume_score INTEGER,
                momentum_score INTEGER,
                technical_score INTEGER,
                pattern_score INTEGER,
                avg_count INTEGER DEFAULT 0,
                avg_history TEXT DEFAULT '[]',
                action TEXT,
                action_reason TEXT,
                peak_return_pct REAL DEFAULT 0.0
            )
        """)
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_positions_portfolio ON positions(portfolio)
        """)
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_positions_symbol ON positions(symbol)
        """)
        # Migration: add peak_return_pct if missing (existing DBs)
        pos_cols = {row[1] for row in cursor.execute("PRAGMA table_info(positions)").fetchall()}
        if "peak_return_pct" not in pos_cols:
            cursor.execute("ALTER TABLE positions ADD COLUMN peak_return_pct REAL DEFAULT 0.0")

        # ── Signal records (replaces accuracy/signals.json) ───────
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS signal_records (
                id TEXT PRIMARY KEY,
                symbol TEXT NOT NULL,
                signal_date TEXT,
                entry_price REAL,
                target_price REAL,
                stop_loss REAL,
                holding_days INTEGER,
                confidence_score INTEGER,
                component_scores TEXT,
                delivery_percent REAL,
                delivery_available INTEGER DEFAULT 0,
                market_regime TEXT,
                source TEXT DEFAULT 'live',
                status TEXT DEFAULT 'pending',
                exit_price REAL,
                exit_date TEXT,
                actual_return_pct REAL,
                outcome TEXT,
                resolution_date TEXT,
                fundamentals_score INTEGER
            )
        """)
        # Migration: add columns if missing (existing DBs)
        existing_cols = {row[1] for row in cursor.execute("PRAGMA table_info(signal_records)").fetchall()}
        if "source" not in existing_cols:
            cursor.execute("ALTER TABLE signal_records ADD COLUMN source TEXT DEFAULT 'live'")
        if "mode" not in existing_cols:
            cursor.execute("ALTER TABLE signal_records ADD COLUMN mode TEXT")
        if "long_patterns" not in existing_cols:
            cursor.execute("ALTER TABLE signal_records ADD COLUMN long_patterns TEXT DEFAULT ''")
        if "fundamentals_score" not in existing_cols:
            cursor.execute("ALTER TABLE signal_records ADD COLUMN fundamentals_score INTEGER")
        if "scoring_version" not in existing_cols:
            cursor.execute("ALTER TABLE signal_records ADD COLUMN scoring_version INTEGER")
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_signals_symbol ON signal_records(symbol)
        """)
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_signals_status ON signal_records(status)
        """)
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_signals_symbol_status ON signal_records(symbol, status)
        """)

        # ── Watchlist (replaces watchlist.json) ───────────────────
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS watchlist (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                list_name TEXT NOT NULL,
                symbol TEXT NOT NULL,
                days INTEGER,
                UNIQUE(list_name, symbol)
            )
        """)

        # ── Profile (replaces profile.json) ──────────────────────
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS profile (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
        """)

        # breadth_history removed (P4-5): sim computes breadth in memory since P1-5.

        # ── FII/DII daily activity (accumulated going forward — no free historical API) ──
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS fii_history (
                date TEXT PRIMARY KEY,
                fii_net REAL NOT NULL,
                dii_net REAL
            )
        """)

        # ── Generic TTL cache (replaces all data/cache/*.json) ────
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS cache (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                cached_at REAL NOT NULL
            )
        """)
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_cache_cached_at ON cache(cached_at)
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS stock_meta (
                symbol TEXT PRIMARY KEY,
                shares_outstanding REAL,
                sector TEXT,
                industry TEXT,
                long_name TEXT,
                earnings_date TEXT,
                cache_date TEXT NOT NULL
            )
        """)
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_stock_meta_cache_date ON stock_meta(cache_date)
        """)

        conn.commit()
        conn.close()
        _initialized_paths.add(self.db_path)

    def get_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=30)
        conn.row_factory = sqlite3.Row
        return conn


_CACHE_MAX_AGE_S = 400 * 86400   # > the 1y stale fallback some caches rely on (index constituents)
_STOCK_META_MAX_AGE_DAYS = 30    # stock_meta is a daily cache; older rows are never read


def run_housekeeping(vacuum: bool = False) -> dict:
    """P4-5: drop dead tables, prune old cache rows, optionally VACUUM (slow on a big DB)."""
    import time as _time
    conn = get_db()
    out = {}
    try:
        with conn:
            conn.execute("DROP TABLE IF EXISTS breadth_history")
            out["cache_deleted"] = conn.execute(
                "DELETE FROM cache WHERE cached_at < ?", (_time.time() - _CACHE_MAX_AGE_S,)).rowcount
            out["stock_meta_deleted"] = conn.execute(
                "DELETE FROM stock_meta WHERE cache_date < date('now', ?)",
                (f"-{_STOCK_META_MAX_AGE_DAYS} days",)).rowcount
        if vacuum:
            conn.execute("VACUUM")
    finally:
        conn.close()
    return out
