"""Accuracy tracker for BTST signals."""

import json
import uuid
from datetime import date, datetime
from pathlib import Path
from typing import Dict, List, Optional

import pandas as pd
import yfinance as yf
from rich.console import Console

import config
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
            rows = conn.execute("SELECT * FROM signal_records WHERE source='live' OR source IS NULL").fetchall()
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
                conn.execute("DELETE FROM signal_records WHERE source='live' OR source IS NULL")
                seen = set()
                deduped = []
                for s in self._signals:
                    key = (s.symbol, str(s.signal_date), s.holding_days, s.mode or "")
                    if key not in seen:
                        seen.add(key)
                        deduped.append(s)
                for s in deduped:
                    d = s.model_dump()
                    for k, v in d.items():
                        if isinstance(v, (date, datetime)):
                            d[k] = v.isoformat()
                    conn.execute("""
                        INSERT OR REPLACE INTO signal_records (
                            id, symbol, signal_date, entry_price, target_price, stop_loss,
                            holding_days, confidence_score, component_scores,
                            delivery_percent, delivery_available, market_regime, source, mode,
                            status, exit_price, exit_date,
                            actual_return_pct, outcome, resolution_date, fundamentals_score,
                            scoring_version
                        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """, (
                        d["id"], d["symbol"], d.get("signal_date"),
                        d["entry_price"], d["target_price"], d["stop_loss"],
                        d["holding_days"], d["confidence_score"],
                        json.dumps(d.get("component_scores") or {}),
                        d.get("delivery_percent"), int(d.get("delivery_available") or False),
                        d.get("market_regime"), d.get("source", "live"), d.get("mode"),
                        d.get("status", "pending"),
                        d.get("exit_price"), d.get("exit_date"),
                        d.get("actual_return_pct"), d.get("outcome"), d.get("resolution_date"),
                        d.get("fundamentals_score"),
                        d.get("scoring_version"),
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
                "volume": signal.volume_score,           # aggregate (for correlation + backward compat)
                "volume_spike": signal.volume_spike_score,
                "volume_accum": signal.volume_accum_score,
                "delivery": signal.delivery_score,
                "momentum": signal.momentum_score,
                "technical": signal.technical_score,
                "pattern": signal.pattern_score,
                "adx": round(signal.adx, 1) if signal.adx is not None else None,
            },
            delivery_percent=signal.delivery_percent,
            delivery_available=signal.delivery_available,
            market_regime=regime_name,
            mode=signal.mode,
            scoring_version=config.SCORING_VERSION,
            fundamentals_score=signal.fundamentals_score,
            status="pending"
        )
        
        self._signals.append(record)
        self._save_signals()
        
        return record
    
    def update_outcomes(self) -> None:
        """Resolve pending signals using historical OHLC — day-by-day target/SL scan."""
        from collections import defaultdict
        from datetime import timedelta

        pending_signals = [s for s in self._signals if s.status == "pending"]

        if not pending_signals:
            console.print("[dim]No pending signals to update.[/dim]")
            return

        console.print(f"[blue]Resolving {len(pending_signals)} pending signals via historical OHLC...[/blue]")

        # Group by symbol — one OHLC fetch per symbol
        by_symbol: dict = defaultdict(list)
        for sig in pending_signals:
            by_symbol[sig.symbol].append(sig)

        updated_count = 0
        for i, (symbol, signals) in enumerate(by_symbol.items(), 1):
            console.print(f"[dim]({i}/{len(by_symbol)}) {symbol}...[/dim]", end="\r")
            if i > 1:
                import time
                time.sleep(0.3)
            try:
                earliest = min(s.signal_date for s in signals)
                latest_exit = max(s.signal_date + timedelta(days=s.holding_days) for s in signals)
                latest_exit = min(latest_exit, date.today())

                ticker = yf.Ticker(symbol)
                hist = ticker.history(start=earliest, end=latest_exit + timedelta(days=1))
                if hist.empty:
                    continue

                # Normalize index to plain date
                hist.index = [d.date() if hasattr(d, "date") else d for d in hist.index]

                for sig in signals:
                    exit_limit = sig.signal_date + timedelta(days=sig.holding_days)
                    # Drop rows with NaN OHLC (yfinance data glitches / partial bars) —
                    # a NaN High/Low/Close silently loses every comparison, which used to
                    # let a NaN Close slip through as a fake "expired" exit price.
                    window = {
                        d: row for d, row in hist.iterrows()
                        if sig.signal_date <= d <= min(exit_limit, date.today())
                        and pd.notna(row["High"]) and pd.notna(row["Low"]) and pd.notna(row["Close"])
                    }

                    resolved = False
                    for day in sorted(window):
                        row = window[day]
                        both_hit = row["High"] >= sig.target_price and row["Low"] <= sig.stop_loss
                        if both_hit:
                            # Ambiguous same-day — conservative: SL
                            sig.update_outcome(sig.stop_loss, day, "hit_stoploss")
                            resolved = True
                            break
                        if row["High"] >= sig.target_price:
                            sig.update_outcome(sig.target_price, day, "hit_target")
                            resolved = True
                            break
                        if row["Low"] <= sig.stop_loss:
                            sig.update_outcome(sig.stop_loss, day, "hit_stoploss")
                            resolved = True
                            break

                    if not resolved and date.today() >= exit_limit:
                        # Holding period over — exit at close on last day with valid data.
                        # If every row in-window was NaN, leave pending rather than fabricate
                        # an exit — better to retry next run than record a fake outcome.
                        if window:
                            last_day = max(window)
                            last_close = float(window[last_day]["Close"])
                            sig.update_outcome(last_close, last_day, "expired")
                            resolved = True
                        else:
                            console.print(f"  [yellow]{symbol}: no valid OHLC in window — leaving pending[/yellow]")
                        resolved = True

                    if resolved:
                        updated_count += 1
                        color = "green" if sig.outcome == "win" else "red" if sig.outcome == "loss" else "dim"
                        console.print(f"  [{color}]{symbol}: {sig.status} ({sig.actual_return_pct:+.2f}%)[/{color}]")

            except Exception as e:
                console.print(f"  [yellow]Could not update {symbol}: {e}[/yellow]")

        console.print()  # clear \r line
        if updated_count > 0:
            self._save_signals()
            console.print(f"[green]Resolved {updated_count} signal(s)[/green]")
        else:
            console.print("[dim]No signals resolved yet (all still within holding window).[/dim]")
    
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

        def _infer_mode(s) -> str:
            if s.mode:
                return s.mode
            if s.holding_days <= 5:
                return "btst"
            elif s.holding_days <= 15:
                return "swing"
            return "long"

        by_tier: Dict[str, list] = {}
        by_regime: Dict[str, list] = {}
        by_band: Dict[str, list] = {}
        by_mode: Dict[str, list] = {}

        for s in resolved:
            t = _tier(s.holding_days)
            by_tier.setdefault(t, []).append(s)

            r = s.market_regime or "unknown"
            by_regime.setdefault(r, []).append(s)

            b = _band(s.confidence_score)
            by_band.setdefault(b, []).append(s)

            m = _infer_mode(s)
            by_mode.setdefault(m, []).append(s)

        return {
            "by_tier": {k: _stats(v) for k, v in sorted(by_tier.items())},
            "by_regime": {k: _stats(v) for k, v in sorted(by_regime.items())},
            "by_band": {k: _stats(v) for k, v in sorted(by_band.items(), reverse=True)},
            "by_mode": {k: _stats(v) for k, v in sorted(by_mode.items())},
        }

    def get_component_correlation(self, resolved: List["SignalRecord"]) -> Dict:
        """Return wins_avg vs losses_avg per component across resolved signals."""
        wins = [s for s in resolved if s.outcome == "win"]
        losses = [s for s in resolved if s.outcome == "loss"]

        components = ["momentum", "technical", "pattern"]

        def _avg(group, key, skip_zero: bool = False):
            vals = [s.component_scores.get(key) for s in group if s.component_scores]
            vals = [v for v in vals if v is not None and (not skip_zero or v != 0)]
            return round(sum(vals) / len(vals), 2) if vals else 0.0

        def _avg_vol(group):
            # New schema: use "volume" total; old schema: sum sub-components
            result = []
            for s in group:
                if not s.component_scores:
                    continue
                cs = s.component_scores
                if "volume" in cs and cs["volume"] is not None:
                    result.append(cs["volume"])
                else:
                    # old schema — sum sub-components
                    result.append(
                        cs.get("volume_spike", 0) + cs.get("volume_accum", 0) + cs.get("delivery", 0)
                    )
            return round(sum(result) / len(result), 2) if result else 0.0

        # Volume — aggregate row with sub-component detail
        vol_w = _avg_vol(wins)
        vol_l = _avg_vol(losses)
        vol_diff = vol_w - vol_l
        vol_signal = "↑ winners score higher" if vol_diff > 1 else ("↓ losses score higher" if vol_diff < -1 else "→ neutral")
        result = {
            "volume": {
                "wins_avg": vol_w,
                "losses_avg": vol_l,
                "signal": vol_signal,
                "detail": {
                    "spike_w":    _avg(wins,   "volume_spike"),
                    "spike_l":    _avg(losses, "volume_spike"),
                    "accum_w":    _avg(wins,   "volume_accum"),
                    "accum_l":    _avg(losses, "volume_accum"),
                    "delivery_w": _avg(wins,   "delivery"),
                    "delivery_l": _avg(losses, "delivery"),
                },
            }
        }

        for comp in components:
            w_avg = _avg(wins, comp)
            l_avg = _avg(losses, comp)
            diff = w_avg - l_avg
            if diff > 1:
                signal = "↑ winners score higher"
            elif diff < -1:
                signal = "↓ losses score higher"
            else:
                signal = "→ neutral"
            result[comp] = {"wins_avg": w_avg, "losses_avg": l_avg, "signal": signal}

        def _avg_fund(group):
            vals = [s.fundamentals_score for s in group if s.fundamentals_score is not None]
            return sum(vals) / len(vals) if vals else None

        fund_w = _avg_fund(wins)
        fund_l = _avg_fund(losses)
        if fund_w is not None and fund_l is not None:
            diff = fund_w - fund_l
            if diff > 0.3:
                sig = "↑ winners score higher"
            elif diff < -0.3:
                sig = "↓ losses score higher"
            else:
                sig = "→ neutral"
            result["fundamentals"] = {"wins_avg": fund_w, "losses_avg": fund_l, "signal": sig}

        # ADX — higher ADX in winners = trend quality matters
        adx_w = _avg(wins, "adx", skip_zero=True)
        adx_l = _avg(losses, "adx", skip_zero=True)
        if adx_w or adx_l:
            diff = adx_w - adx_l
            sig = "↑ winners trend stronger" if diff > 2 else ("↓ losses trend stronger" if diff < -2 else "→ neutral")
            result["adx"] = {"wins_avg": adx_w, "losses_avg": adx_l, "signal": sig}

        return result

    def log_outcome(
        self,
        symbol: str,
        entry_price: float,
        exit_price: float,
        exit_date: "date",
        signal_date: Optional["date"] = None,
    ) -> "SignalRecord | str":
        """Manually log actual trade outcome against a pending signal.

        Finds the most recent pending signal for symbol (optionally filtered by
        signal_date), overrides entry with actual fill, records exit.
        Returns updated SignalRecord or an error string if not found.
        """
        sym = symbol if symbol.endswith(".NS") else f"{symbol}.NS"
        candidates = [s for s in self._signals if s.symbol == sym and s.status == "pending"]

        if signal_date:
            candidates = [s for s in candidates if s.signal_date == signal_date]

        if not candidates:
            suffix = f" on {signal_date}" if signal_date else ""
            return f"No pending signal found for {symbol}{suffix}"

        record = max(candidates, key=lambda s: s.signal_date)

        record.entry_price = entry_price

        if exit_price >= record.target_price:
            status = "hit_target"
        elif exit_price <= record.stop_loss:
            status = "hit_stoploss"
        else:
            status = "expired"

        record.update_outcome(exit_price, exit_date, status)
        self._save_signals()
        return record

    def get_current_price(self, symbol: str) -> Optional[float]:
        """Get current price for a symbol.
        
        Args:
            symbol: Stock symbol
            
        Returns:
            Current price or None if error
        """
        try:
            ticker = yf.Ticker(symbol)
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