"""Accuracy tracker for BTST signals."""

import json
import uuid
from datetime import date, datetime
from pathlib import Path
from typing import Dict, List, Optional

import yfinance as yf
from rich.console import Console

from src.core.models import BTSTSignal, SignalRecord

console = Console()


class AccuracyTracker:
    """Track accuracy of BTST signals over time."""

    def __init__(self, data_dir: str = "data/accuracy"):
        # data_dir param kept for backward-compat; DB-backed now
        self._signals: List[SignalRecord] = []
        self._load_signals()

    def _load_signals(self) -> None:
        from src.storage.database import get_db
        conn = get_db()
        try:
            rows = conn.execute("SELECT * FROM signal_records").fetchall()
            self._signals = []
            for row in rows:
                d = dict(row)
                if isinstance(d.get("component_scores"), str):
                    d["component_scores"] = json.loads(d["component_scores"])
                d.setdefault("source", "live")
                try:
                    self._signals.append(SignalRecord(**d))
                except Exception:
                    pass
        except Exception as e:
            console.print(f"[yellow]Warning: Could not load signals: {e}[/yellow]")
            self._signals = []
        finally:
            conn.close()

    def _save_signals(self) -> None:
        from src.storage.database import get_db
        conn = get_db()
        try:
            with conn:
                conn.execute("DELETE FROM signal_records")
                for s in self._signals:
                    d = s.model_dump()
                    for k, v in d.items():
                        if isinstance(v, (date, datetime)):
                            d[k] = v.isoformat()
                    conn.execute("""
                        INSERT INTO signal_records (
                            id, symbol, signal_date, entry_price, target_price, stop_loss,
                            holding_days, confidence_score, component_scores,
                            delivery_percent, delivery_available, market_regime, source,
                            status, exit_price, exit_date,
                            actual_return_pct, outcome, resolution_date
                        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """, (
                        d["id"], d["symbol"], d.get("signal_date"),
                        d["entry_price"], d["target_price"], d["stop_loss"],
                        d["holding_days"], d["confidence_score"],
                        json.dumps(d.get("component_scores") or {}),
                        d.get("delivery_percent"), int(d.get("delivery_available") or False),
                        d.get("market_regime"), d.get("source", "live"),
                        d.get("status", "pending"),
                        d.get("exit_price"), d.get("exit_date"),
                        d.get("actual_return_pct"), d.get("outcome"), d.get("resolution_date"),
                    ))
        except Exception as e:
            console.print(f"[red]Error saving signals: {e}[/red]")
        finally:
            conn.close()
    
    def save_signal(self, signal: BTSTSignal) -> SignalRecord:
        """Save a new BTST signal to tracker.
        
        Args:
            signal: BTSTSignal to save
            
        Returns:
            SignalRecord that was created
        """
        regime_dict = signal.market_regime or {}
        regime_name = regime_dict.get("regime", "unknown") if isinstance(regime_dict, dict) else "unknown"

        record = SignalRecord(
            id=str(uuid.uuid4()),
            symbol=signal.symbol,
            signal_date=date.today(),
            entry_price=signal.suggested_entry or signal.current_price,
            target_price=signal.suggested_target or signal.current_price * 1.05,
            stop_loss=signal.suggested_stop_loss or signal.current_price * 0.97,
            holding_days=signal.holding_period_days,
            confidence_score=signal.confidence,
            component_scores={
                "volume": signal.volume_score,
                "momentum": signal.momentum_score,
                "technical": signal.technical_score,
                "pattern": signal.pattern_score
            },
            delivery_percent=signal.delivery_percent,
            delivery_available=signal.delivery_available,
            market_regime=regime_name,
            status="pending"
        )
        
        self._signals.append(record)
        self._save_signals()
        
        return record
    
    def update_outcomes(self) -> None:
        """Fetch current prices and update outcomes for all pending signals."""
        pending_signals = [s for s in self._signals if s.status == "pending"]
        
        if not pending_signals:
            console.print("[dim]No pending signals to update.[/dim]")
            return
        
        console.print(f"[blue]Updating {len(pending_signals)} pending signals...[/blue]")
        
        updated_count = 0
        for signal in pending_signals:
            try:
                # Fetch current price
                ticker = yf.Ticker(f"{signal.symbol}.NS")
                info = ticker.info
                current_price = info.get('currentPrice') or info.get('regularMarketPrice')
                
                if current_price is None:
                    # Try historical data
                    hist = ticker.history(period="1d")
                    if not hist.empty:
                        current_price = hist['Close'].iloc[-1]
                
                if current_price:
                    # Store old status to check if updated
                    old_status = signal.status
                    
                    # Update outcome
                    signal.update_outcome(current_price)
                    
                    if signal.status != old_status:
                        updated_count += 1
                        console.print(f"  [green]{signal.symbol}: {signal.status} ({signal.actual_return_pct:+.2f}%)[/green]")
                
            except Exception as e:
                console.print(f"  [yellow]Could not update {signal.symbol}: {e}[/yellow]")
        
        if updated_count > 0:
            self._save_signals()
            console.print(f"[green]Updated {updated_count} signal(s)[/green]")
        else:
            console.print("[dim]No signals resolved yet.[/dim]")
    
    def get_pending_signals(self) -> List[SignalRecord]:
        """Get all pending (unresolved) signals.
        
        Returns:
            List of pending SignalRecord objects
        """
        return [s for s in self._signals if s.status == "pending"]
    
    def get_resolved_signals(self) -> List[SignalRecord]:
        """Get all resolved signals.
        
        Returns:
            List of resolved SignalRecord objects
        """
        return [s for s in self._signals if s.status != "pending"]
    
    def get_summary(self) -> Dict:
        """Get accuracy summary statistics.
        
        Returns:
            Dictionary with summary statistics
        """
        resolved = self.get_resolved_signals()
        
        if not resolved:
            return {
                "total_signals": len(self._signals),
                "pending_signals": len(self.get_pending_signals()),
                "resolved_signals": 0,
                "wins": 0,
                "losses": 0,
                "breakeven": 0,
                "win_rate": 0.0,
                "avg_return_pct": 0.0,
                "avg_confidence_wins": 0.0,
                "avg_confidence_losses": 0.0,
                "best_signal": None,
                "worst_signal": None,
                "top_3_best": [],
                "top_3_worst": []
            }
        
        wins = [s for s in resolved if s.outcome == "win"]
        losses = [s for s in resolved if s.outcome == "loss"]
        breakeven = [s for s in resolved if s.outcome == "breakeven"]
        
        # Calculate metrics
        win_rate = (len(wins) / len(resolved)) * 100 if resolved else 0.0
        avg_return = sum(s.actual_return_pct or 0 for s in resolved) / len(resolved) if resolved else 0.0
        
        avg_confidence_wins = sum(s.confidence_score for s in wins) / len(wins) if wins else 0.0
        avg_confidence_losses = sum(s.confidence_score for s in losses) / len(losses) if losses else 0.0
        
        # Best and worst signals
        sorted_by_return = sorted(resolved, key=lambda x: x.actual_return_pct or 0, reverse=True)
        best_signal = sorted_by_return[0] if sorted_by_return else None
        worst_signal = sorted_by_return[-1] if sorted_by_return else None
        
        return {
            "total_signals": len(self._signals),
            "pending_signals": len(self.get_pending_signals()),
            "resolved_signals": len(resolved),
            "wins": len(wins),
            "losses": len(losses),
            "breakeven": len(breakeven),
            "win_rate": win_rate,
            "avg_return_pct": avg_return,
            "avg_confidence_wins": avg_confidence_wins,
            "avg_confidence_losses": avg_confidence_losses,
            "best_signal": best_signal,
            "worst_signal": worst_signal,
            "top_3_best": sorted_by_return[:3] if len(sorted_by_return) >= 3 else sorted_by_return,
            "top_3_worst": sorted_by_return[-3:][::-1] if len(sorted_by_return) >= 3 else sorted_by_return[::-1]
        }
    
    def get_breakdown(self, resolved: List["SignalRecord"]) -> Dict:
        """Return win-rate/avg-return breakdowns by tier, regime, and confidence band."""

        def _stats(group):
            if not group:
                return None
            wins = [s for s in group if s.outcome == "win"]
            losses = [s for s in group if s.outcome == "loss"]
            avg_ret = sum(s.actual_return_pct or 0 for s in group) / len(group)
            return {
                "count": len(group),
                "wins": len(wins),
                "losses": len(losses),
                "win_rate": len(wins) / len(group) * 100,
                "avg_return": avg_ret,
            }

        def _tier(days):
            if days <= 5:
                return "short (1-5d)"
            elif days <= 15:
                return "medium (6-15d)"
            else:
                return "long (16-30d)"

        def _band(conf):
            if conf >= 95:
                return "95+"
            elif conf >= 85:
                return "85-94"
            else:
                return "75-84"

        by_tier: Dict[str, list] = {}
        by_regime: Dict[str, list] = {}
        by_band: Dict[str, list] = {}

        for s in resolved:
            t = _tier(s.holding_days)
            by_tier.setdefault(t, []).append(s)

            r = s.market_regime or "unknown"
            by_regime.setdefault(r, []).append(s)

            b = _band(s.confidence_score)
            by_band.setdefault(b, []).append(s)

        return {
            "by_tier": {k: _stats(v) for k, v in sorted(by_tier.items())},
            "by_regime": {k: _stats(v) for k, v in sorted(by_regime.items())},
            "by_band": {k: _stats(v) for k, v in sorted(by_band.items(), reverse=True)},
        }

    def get_current_price(self, symbol: str) -> Optional[float]:
        """Get current price for a symbol.
        
        Args:
            symbol: Stock symbol
            
        Returns:
            Current price or None if error
        """
        try:
            ticker = yf.Ticker(f"{symbol}.NS")
            info = ticker.info
            price = info.get('currentPrice') or info.get('regularMarketPrice')
            
            if price is None:
                hist = ticker.history(period="1d")
                if not hist.empty:
                    price = hist['Close'].iloc[-1]
            
            return price
        except Exception:
            return None
    
    def get_signal_by_id(self, signal_id: str) -> Optional[SignalRecord]:
        """Get a signal by its ID.
        
        Args:
            signal_id: UUID of the signal
            
        Returns:
            SignalRecord or None if not found
        """
        for signal in self._signals:
            if signal.id == signal_id:
                return signal
        return None