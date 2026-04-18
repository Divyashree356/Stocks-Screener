"""SQLite database manager for backtesting."""

import sqlite3
import uuid
from datetime import date, datetime
from typing import List, Optional

from src.core.models import BacktestRun, BacktestSignal


class DatabaseManager:
    """Manages SQLite database for backtesting results."""
    
    def __init__(self, db_path: str = "data/backtest.db"):
        self.db_path = db_path
    
    def initialize(self) -> None:
        """Create tables if they don't exist."""
        conn = self.get_connection()
        cursor = conn.cursor()
        
        # Create backtest_runs table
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
        
        # Create backtest_signals table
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
                FOREIGN KEY (run_id) REFERENCES backtest_runs(id)
            )
        """)
        
        # Create indexes
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_signals_run_id 
            ON backtest_signals(run_id)
        """)
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_signals_symbol 
            ON backtest_signals(symbol)
        """)
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_signals_outcome 
            ON backtest_signals(outcome)
        """)
        
        conn.commit()
        conn.close()
    
    def get_connection(self) -> sqlite3.Connection:
        """Get SQLite database connection."""
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn
    
    def save_backtest_run(self, run: BacktestRun) -> str:
        """Save a backtest run and return its ID."""
        conn = self.get_connection()
        cursor = conn.cursor()
        
        cursor.execute("""
            INSERT INTO backtest_runs (
                id, run_date, index_name, period, holding_days, min_confidence,
                total_signals, win_rate, avg_return_pct, avg_loss_pct,
                risk_reward_ratio, best_holding_days, notes
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            run.id,
            run.run_date.isoformat(),
            run.index_name,
            run.period,
            run.holding_days,
            run.min_confidence,
            run.total_signals,
            run.win_rate,
            run.avg_return_pct,
            run.avg_loss_pct,
            run.risk_reward_ratio,
            run.best_holding_days,
            run.notes
        ))
        
        conn.commit()
        conn.close()
        return run.id
    
    def get_backtest_runs(self) -> List[BacktestRun]:
        """Get all backtest runs ordered by date (most recent first)."""
        conn = self.get_connection()
        cursor = conn.cursor()
        
        cursor.execute("""
            SELECT * FROM backtest_runs 
            ORDER BY run_date DESC
        """)
        
        rows = cursor.fetchall()
        conn.close()
        
        return [self._row_to_backtest_run(row) for row in rows]
    
    def get_latest_backtest_run(self) -> Optional[BacktestRun]:
        """Get the most recent backtest run."""
        conn = self.get_connection()
        cursor = conn.cursor()
        
        cursor.execute("""
            SELECT * FROM backtest_runs 
            ORDER BY run_date DESC 
            LIMIT 1
        """)
        
        row = cursor.fetchone()
        conn.close()
        
        if row:
            return self._row_to_backtest_run(row)
        return None
    
    def get_backtest_run(self, run_id: str) -> Optional[BacktestRun]:
        """Get a specific backtest run by ID."""
        conn = self.get_connection()
        cursor = conn.cursor()
        
        cursor.execute("""
            SELECT * FROM backtest_runs WHERE id = ?
        """, (run_id,))
        
        row = cursor.fetchone()
        conn.close()
        
        if row:
            return self._row_to_backtest_run(row)
        return None
    
    def save_backtest_signals(self, signals: List[BacktestSignal]) -> None:
        """Save multiple backtest signals."""
        if not signals:
            return
        
        conn = self.get_connection()
        cursor = conn.cursor()
        
        for signal in signals:
            cursor.execute("""
                INSERT INTO backtest_signals (
                    id, run_id, symbol, signal_date, holding_days, confidence_score,
                    volume_score, technical_score, momentum_score, pattern_score,
                    market_regime, market_cap_category, entry_price, target_price,
                    stop_loss, exit_price, exit_date, actual_return_pct, outcome,
                    days_to_exit
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                signal.id,
                signal.run_id,
                signal.symbol,
                signal.signal_date.isoformat() if signal.signal_date else None,
                signal.holding_days,
                signal.confidence_score,
                signal.volume_score,
                signal.technical_score,
                signal.momentum_score,
                signal.pattern_score,
                signal.market_regime,
                signal.market_cap_category,
                signal.entry_price,
                signal.target_price,
                signal.stop_loss,
                signal.exit_price,
                signal.exit_date.isoformat() if signal.exit_date else None,
                signal.actual_return_pct,
                signal.outcome,
                signal.days_to_exit
            ))
        
        conn.commit()
        conn.close()
    
    def get_backtest_signals(self, run_id: str) -> List[BacktestSignal]:
        """Get all signals for a specific backtest run."""
        conn = self.get_connection()
        cursor = conn.cursor()
        
        cursor.execute("""
            SELECT * FROM backtest_signals 
            WHERE run_id = ?
            ORDER BY signal_date DESC
        """, (run_id,))
        
        rows = cursor.fetchall()
        conn.close()
        
        return [self._row_to_backtest_signal(row) for row in rows]
    
    def _row_to_backtest_run(self, row: sqlite3.Row) -> BacktestRun:
        """Convert database row to BacktestRun model."""
        return BacktestRun(
            id=row['id'],
            run_date=datetime.fromisoformat(row['run_date']),
            index_name=row['index_name'],
            period=row['period'],
            holding_days=row['holding_days'],
            min_confidence=row['min_confidence'],
            total_signals=row['total_signals'],
            win_rate=row['win_rate'],
            avg_return_pct=row['avg_return_pct'],
            avg_loss_pct=row['avg_loss_pct'] or 0.0,
            risk_reward_ratio=row['risk_reward_ratio'] or 0.0,
            best_holding_days=row['best_holding_days'],
            notes=row['notes']
        )
    
    def _row_to_backtest_signal(self, row: sqlite3.Row) -> BacktestSignal:
        """Convert database row to BacktestSignal model."""
        return BacktestSignal(
            id=row['id'],
            run_id=row['run_id'],
            symbol=row['symbol'],
            signal_date=date.fromisoformat(row['signal_date']) if row['signal_date'] else None,
            holding_days=row['holding_days'],
            confidence_score=row['confidence_score'],
            volume_score=row['volume_score'],
            technical_score=row['technical_score'],
            momentum_score=row['momentum_score'],
            pattern_score=row['pattern_score'],
            market_regime=row['market_regime'],
            market_cap_category=row['market_cap_category'],
            entry_price=row['entry_price'],
            target_price=row['target_price'],
            stop_loss=row['stop_loss'],
            exit_price=row['exit_price'],
            exit_date=date.fromisoformat(row['exit_date']) if row['exit_date'] else None,
            actual_return_pct=row['actual_return_pct'],
            outcome=row['outcome'],
            days_to_exit=row['days_to_exit']
        )