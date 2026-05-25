"""SQLite database manager — single btst.db for all storage."""

import sqlite3
import uuid
from datetime import date, datetime
from pathlib import Path
from typing import List, Optional

from src.core.models import BacktestRun, BacktestSignal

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

        # ── Backtest tables ───────────────────────────────────────
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS backtest_runs (
                id TEXT PRIMARY KEY,
                run_date TIMESTAMP,
                index_name TEXT,
                period TEXT,
                holding_days TEXT,
                min_confidence INTEGER,
                total_signals INTEGER,
                win_rate REAL,
                avg_return_pct REAL,
                avg_loss_pct REAL,
                risk_reward_ratio REAL,
                best_holding_days INTEGER,
                notes TEXT
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS backtest_signals (
                id TEXT PRIMARY KEY,
                run_id TEXT,
                symbol TEXT,
                signal_date DATE,
                holding_days INTEGER,
                confidence_score INTEGER,
                volume_score INTEGER,
                technical_score INTEGER,
                momentum_score INTEGER,
                pattern_score INTEGER,
                market_regime TEXT,
                market_cap_category TEXT,
                entry_price REAL,
                target_price REAL,
                stop_loss REAL,
                exit_price REAL,
                exit_date DATE,
                actual_return_pct REAL,
                outcome TEXT,
                days_to_exit INTEGER,
                adx_at_signal REAL,
                atr_pct_at_signal REAL,
                FOREIGN KEY (run_id) REFERENCES backtest_runs(id)
            )
        """)
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_bt_signals_run_id ON backtest_signals(run_id)
        """)
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_bt_signals_symbol ON backtest_signals(symbol)
        """)
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_bt_signals_outcome ON backtest_signals(outcome)
        """)
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_bt_runs_run_date ON backtest_runs(run_date)
        """)

        # Migrate backtest_runs: add benchmark columns if missing (existing DBs)
        for col in ["nifty_return_pct", "alpha_pct", "sharpe_ratio"]:
            try:
                cursor.execute(f"ALTER TABLE backtest_runs ADD COLUMN {col} REAL")
            except Exception:
                pass  # column already exists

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

        # ── Market breadth history (pct of Nifty50 above SMA20 per day) ──
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS breadth_history (
                date TEXT PRIMARY KEY,
                pct_above_sma20 REAL NOT NULL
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

        # Migrate existing backtest_signals table — add columns if absent
        existing = {row[1] for row in cursor.execute("PRAGMA table_info(backtest_signals)").fetchall()}
        if "adx_at_signal" not in existing:
            cursor.execute("ALTER TABLE backtest_signals ADD COLUMN adx_at_signal REAL")
        if "atr_pct_at_signal" not in existing:
            cursor.execute("ALTER TABLE backtest_signals ADD COLUMN atr_pct_at_signal REAL")

        conn.commit()
        conn.close()
        _initialized_paths.add(self.db_path)

    def get_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=30)
        conn.row_factory = sqlite3.Row
        return conn

    # ── Backtest CRUD ─────────────────────────────────────────────

    def save_backtest_run(self, run: BacktestRun) -> str:
        conn = self.get_connection()
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO backtest_runs (
                id, run_date, index_name, period, holding_days, min_confidence,
                total_signals, win_rate, avg_return_pct, avg_loss_pct,
                risk_reward_ratio, best_holding_days, notes,
                nifty_return_pct, alpha_pct, sharpe_ratio
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            run.id, run.run_date.isoformat(), run.index_name, run.period,
            run.holding_days, run.min_confidence, run.total_signals,
            run.win_rate, run.avg_return_pct, run.avg_loss_pct,
            run.risk_reward_ratio, run.best_holding_days, run.notes,
            run.nifty_return_pct, run.alpha_pct, run.sharpe_ratio,
        ))
        conn.commit()
        conn.close()
        return run.id

    def get_backtest_runs(self) -> List[BacktestRun]:
        conn = self.get_connection()
        rows = conn.execute("SELECT * FROM backtest_runs ORDER BY run_date DESC").fetchall()
        conn.close()
        return [self._row_to_backtest_run(r) for r in rows]

    def get_latest_backtest_run(self) -> Optional[BacktestRun]:
        conn = self.get_connection()
        row = conn.execute("SELECT * FROM backtest_runs ORDER BY run_date DESC LIMIT 1").fetchone()
        conn.close()
        return self._row_to_backtest_run(row) if row else None

    def get_backtest_run(self, run_id: str) -> Optional[BacktestRun]:
        conn = self.get_connection()
        row = conn.execute("SELECT * FROM backtest_runs WHERE id = ?", (run_id,)).fetchone()
        conn.close()
        return self._row_to_backtest_run(row) if row else None

    def save_backtest_signals(self, signals: List[BacktestSignal]) -> None:
        if not signals:
            return
        conn = self.get_connection()
        cursor = conn.cursor()
        cursor.executemany("""
            INSERT INTO backtest_signals (
                id, run_id, symbol, signal_date, holding_days, confidence_score,
                volume_score, technical_score, momentum_score, pattern_score,
                market_regime, market_cap_category, entry_price, target_price,
                stop_loss, exit_price, exit_date, actual_return_pct, outcome, days_to_exit,
                adx_at_signal, atr_pct_at_signal
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, [
            (
                signal.id, signal.run_id, signal.symbol,
                signal.signal_date.isoformat() if signal.signal_date else None,
                signal.holding_days, signal.confidence_score,
                signal.volume_score, signal.technical_score,
                signal.momentum_score, signal.pattern_score,
                signal.market_regime, signal.market_cap_category,
                signal.entry_price, signal.target_price, signal.stop_loss,
                signal.exit_price,
                signal.exit_date.isoformat() if signal.exit_date else None,
                signal.actual_return_pct, signal.outcome, signal.days_to_exit,
                signal.adx_at_signal, signal.atr_pct_at_signal,
            )
            for signal in signals
        ])
        conn.commit()
        conn.close()

    def get_backtest_signals(self, run_id: str) -> List[BacktestSignal]:
        conn = self.get_connection()
        rows = conn.execute(
            "SELECT * FROM backtest_signals WHERE run_id = ? ORDER BY signal_date DESC",
            (run_id,),
        ).fetchall()
        conn.close()
        return [self._row_to_backtest_signal(r) for r in rows]

    def _row_to_backtest_run(self, row: sqlite3.Row) -> BacktestRun:
        keys = row.keys()
        return BacktestRun(
            id=row["id"],
            run_date=datetime.fromisoformat(row["run_date"]),
            index_name=row["index_name"],
            period=row["period"],
            holding_days=row["holding_days"],
            min_confidence=row["min_confidence"],
            total_signals=row["total_signals"],
            win_rate=row["win_rate"],
            avg_return_pct=row["avg_return_pct"],
            avg_loss_pct=row["avg_loss_pct"],
            risk_reward_ratio=row["risk_reward_ratio"] or 0.0,
            best_holding_days=row["best_holding_days"],
            notes=row["notes"],
            nifty_return_pct=row["nifty_return_pct"] if "nifty_return_pct" in keys else None,
            alpha_pct=row["alpha_pct"] if "alpha_pct" in keys else None,
            sharpe_ratio=row["sharpe_ratio"] if "sharpe_ratio" in keys else None,
        )

    def _row_to_backtest_signal(self, row: sqlite3.Row) -> BacktestSignal:
        return BacktestSignal(
            id=row["id"],
            run_id=row["run_id"],
            symbol=row["symbol"],
            signal_date=date.fromisoformat(row["signal_date"]) if row["signal_date"] else None,
            holding_days=row["holding_days"],
            confidence_score=row["confidence_score"],
            volume_score=row["volume_score"],
            technical_score=row["technical_score"],
            momentum_score=row["momentum_score"],
            pattern_score=row["pattern_score"],
            market_regime=row["market_regime"],
            market_cap_category=row["market_cap_category"],
            entry_price=row["entry_price"],
            target_price=row["target_price"],
            stop_loss=row["stop_loss"],
            exit_price=row["exit_price"],
            exit_date=date.fromisoformat(row["exit_date"]) if row["exit_date"] else None,
            actual_return_pct=row["actual_return_pct"],
            outcome=row["outcome"],
            days_to_exit=row["days_to_exit"],
            adx_at_signal=row["adx_at_signal"] if "adx_at_signal" in row.keys() else None,
            atr_pct_at_signal=row["atr_pct_at_signal"] if "atr_pct_at_signal" in row.keys() else None,
        )
