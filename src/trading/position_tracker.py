"""Position tracker — manages open positions with daily exit recommendations.

Stores positions in data/positions.json. Each daily refresh:
1. Fetches current price for every open position
2. Updates trailing stop, P&L, days held
3. Checks exit conditions (hard SL, trailing SL, target, time expiry)
4. Sets action (HOLD / ADD / EXIT) with plain-English reason
"""

import json
import logging
import uuid
from datetime import date, timedelta
from pathlib import Path
from typing import List, Optional

from src.core.models import Position
from src.data import StockDataFetcher
from src.core.indicators import calculate_trailing_stop, calculate_pyramid_signal, detect_reversal_signal

logger = logging.getLogger(__name__)

POSITIONS_FILE = Path("data/positions.json")
MAX_HOLDING_DAYS = 30


class PositionTracker:
    """Manage tracked positions with daily refresh and exit logic."""

    def __init__(self, positions_file: Path = POSITIONS_FILE):
        self.positions_file = positions_file
        self.positions_file.parent.mkdir(parents=True, exist_ok=True)
        self.positions: List[Position] = self._load()

    # ── persistence ──────────────────────────────────────────────

    def _load(self) -> List[Position]:
        if not self.positions_file.exists():
            return []
        try:
            raw = json.loads(self.positions_file.read_text())
            return [Position(**p) for p in raw]
        except Exception as e:
            logger.warning(f"Could not load positions: {e}")
            return []

    def _save(self):
        data = [p.model_dump(mode="json") for p in self.positions]
        self.positions_file.write_text(json.dumps(data, indent=2, default=str))

    # ── open / close ─────────────────────────────────────────────

    def open_position(
        self,
        symbol: str,
        entry_price: float,
        shares: int,
        hard_stop_price: float,
        first_target: float,
        second_target: float,
        confidence: int = 75,
        market_cap_category: str = "large_cap",
        regime: str = "unknown",
    ) -> Position:
        """Record a new open position."""
        pos = Position(
            id=str(uuid.uuid4()),
            symbol=symbol if symbol.endswith(".NS") else f"{symbol}.NS",
            entry_price=entry_price,
            entry_date=date.today(),
            shares=shares,
            position_value=round(entry_price * shares, 2),
            hard_stop_price=hard_stop_price,
            first_target_price=first_target,
            second_target_price=second_target,
            confidence_score=confidence,
            market_cap_category=market_cap_category,
            regime_at_entry=regime,
            current_price=entry_price,
            days_remaining=MAX_HOLDING_DAYS,
        )
        self.positions.append(pos)
        self._save()
        logger.info(f"Opened position: {pos.symbol} {pos.shares}×₹{pos.entry_price:.2f}")
        return pos

    def close_position(self, position_id: str, exit_price: float, reason: str) -> Optional[Position]:
        """Close an open position."""
        for pos in self.positions:
            if pos.id == position_id and pos.is_open:
                pos.status = "closed"
                pos.exit_price = exit_price
                pos.exit_date = date.today()
                pos.exit_reason = reason
                pos.final_pnl_pct = round(((exit_price - pos.entry_price) / pos.entry_price) * 100, 2)
                pos.action = "EXIT"
                pos.action_reason = f"Closed: {reason} at ₹{exit_price:.2f} ({pos.final_pnl_pct:+.2f}%)"
                self._save()
                return pos
        return None

    # ── daily refresh ────────────────────────────────────────────

    def refresh(self) -> List[Position]:
        """Fetch current prices and update all open positions."""
        open_positions = [p for p in self.positions if p.is_open]
        if not open_positions:
            return []

        fetcher = StockDataFetcher()

        for pos in open_positions:
            try:
                self._refresh_single(pos, fetcher)
            except Exception as e:
                logger.warning(f"Refresh failed for {pos.symbol}: {e}")
                pos.action = "WATCH"
                pos.action_reason = f"Data unavailable — check manually"

        self._save()
        return open_positions

    def _refresh_single(self, pos: Position, fetcher: StockDataFetcher):
        """Update a single position with latest data and set action."""
        import pandas as pd

        # Fetch OHLCV
        df = fetcher.fetch_ohlcv([pos.symbol], period="30d", interval="1d")
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.droplevel(1)
        if df.empty:
            pos.action = "WATCH"
            pos.action_reason = "Could not fetch data"
            return

        current_price = float(df["Close"].iloc[-1])
        pos.current_price = round(current_price, 2)
        pos.current_pnl_pct = round(((current_price - pos.entry_price) / pos.entry_price) * 100, 2)
        pos.current_pnl_amount = round((current_price - pos.entry_price) * pos.shares, 2)
        pos.days_held = (date.today() - pos.entry_date).days
        pos.days_remaining = max(0, MAX_HOLDING_DAYS - pos.days_held)

        # Trailing stop calculation
        trail = calculate_trailing_stop(df)
        if trail["trailing_stop_price"] > 0:
            pos.trailing_stop_price = trail["trailing_stop_price"]

        # Activate trailing stop once gain >= 3%
        if pos.current_pnl_pct >= 3.0:
            pos.trailing_stop_active = True

        # Move SL to breakeven once gain >= 2%
        if pos.current_pnl_pct >= 2.0 and not pos.sl_at_breakeven:
            pos.sl_at_breakeven = True
            pos.hard_stop_price = pos.entry_price  # SL now at entry

        # Pyramid check
        if not pos.pyramid_triggered and pos.current_pnl_pct >= 4.0:
            pos.pyramid_triggered = True
            pos.pyramid_date = date.today()

        # ── Exit conditions (priority order) ──
        # 1. Hard stop loss hit
        if current_price <= pos.hard_stop_price:
            reason = "breakeven stop" if pos.sl_at_breakeven else "hard stop loss"
            self.close_position(pos.id, current_price, reason)
            return

        # 2. Trailing stop hit (if active)
        if pos.trailing_stop_active and current_price <= pos.trailing_stop_price:
            self.close_position(pos.id, current_price, "trailing_stop")
            return

        # 3. Second target hit (+8%)
        if current_price >= pos.second_target_price:
            self.close_position(pos.id, current_price, "second_target")
            return

        # 4. Time expiry (30 days)
        if pos.days_remaining <= 0:
            self.close_position(pos.id, current_price, "time_expiry")
            return

        # ── Still open — set daily action ──
        if pos.pyramid_triggered and not pos.sl_at_breakeven:
            pos.action = "ADD"
            pos.action_reason = f"Up {pos.current_pnl_pct:+.1f}% — pyramid opportunity, move SL to breakeven"
        elif pos.current_pnl_pct >= 4.0:
            pos.action = "HOLD"
            pos.action_reason = f"Up {pos.current_pnl_pct:+.1f}% — trailing stop active at ₹{pos.trailing_stop_price:.0f}"
        elif pos.current_pnl_pct >= 0:
            pos.action = "HOLD"
            pos.action_reason = f"Up {pos.current_pnl_pct:+.1f}% — {'SL at breakeven' if pos.sl_at_breakeven else 'SL at ₹' + f'{pos.hard_stop_price:.0f}'}"
        elif pos.current_pnl_pct > -2.0:
            pos.action = "HOLD"
            pos.action_reason = f"Down {pos.current_pnl_pct:.1f}% — within noise, SL at ₹{pos.hard_stop_price:.0f}"
        elif pos.days_remaining >= 15:
            # Check reversal signals
            reversal = detect_reversal_signal(df)
            if reversal["reversal_detected"] and reversal["reversal_type"] == "bullish":
                pos.action = "AVERAGE"
                pos.action_reason = f"Down {pos.current_pnl_pct:.1f}% but bullish reversal signals — consider averaging"
            else:
                pos.action = "HOLD"
                pos.action_reason = f"Down {pos.current_pnl_pct:.1f}% — {pos.days_remaining}d remaining, holding for recovery"
        else:
            pos.action = "EXIT"
            pos.action_reason = f"Down {pos.current_pnl_pct:.1f}% with only {pos.days_remaining}d left — consider exiting"

    # ── trailing stop update ─────────────────────────────────────

    def update_trailing_stops(self, atr_multiplier: float = 1.5) -> list[dict]:
        """Recalculate ATR-based trailing stops for all open positions.

        Uses a 14-period ATR on the latest 30 days of data.
        New stop = current_price - (ATR × multiplier).
        Only raises the stop (ratchet up) — never lowers it.

        Returns a list of dicts describing what changed per position.
        """
        from src.core.indicators.volatility import calculate_atr
        import pandas as pd

        open_positions = [p for p in self.positions if p.is_open]
        if not open_positions:
            return []

        fetcher = StockDataFetcher()
        results = []

        for pos in open_positions:
            try:
                df = fetcher.fetch_ohlcv([pos.symbol], period="30d", interval="1d")
                if isinstance(df.columns, pd.MultiIndex):
                    df.columns = df.columns.droplevel(1)
                if df.empty or len(df) < 15:
                    results.append({"symbol": pos.symbol, "status": "skipped", "reason": "insufficient data"})
                    continue

                current_price = float(df["Close"].iloc[-1])
                atr_series = calculate_atr(df["High"], df["Low"], df["Close"], period=14)
                atr = float(atr_series.iloc[-1])

                if pd.isna(atr) or atr <= 0:
                    results.append({"symbol": pos.symbol, "status": "skipped", "reason": "ATR unavailable"})
                    continue

                new_stop = round(current_price - atr * atr_multiplier, 2)
                old_stop = pos.trailing_stop_price or pos.hard_stop_price

                pos.current_price = round(current_price, 2)

                if new_stop > old_stop:
                    pos.trailing_stop_price = new_stop
                    pos.trailing_stop_active = True
                    results.append({
                        "symbol": pos.symbol,
                        "status": "updated",
                        "old_stop": old_stop,
                        "new_stop": new_stop,
                        "current_price": current_price,
                        "atr": round(atr, 2),
                    })
                else:
                    results.append({
                        "symbol": pos.symbol,
                        "status": "unchanged",
                        "current_stop": old_stop,
                        "new_stop": new_stop,
                        "current_price": current_price,
                        "atr": round(atr, 2),
                    })

            except Exception as e:
                logger.warning(f"update_trailing_stops failed for {pos.symbol}: {e}")
                results.append({"symbol": pos.symbol, "status": "error", "reason": str(e)})

        self._save()
        return results

    # ── queries ───────────────────────────────────────────────────

    def get_open_positions(self) -> List[Position]:
        return [p for p in self.positions if p.is_open]

    def get_closed_positions(self) -> List[Position]:
        return [p for p in self.positions if not p.is_open]

    def get_position_by_id(self, position_id: str) -> Optional[Position]:
        for p in self.positions:
            if p.id == position_id:
                return p
        return None

    def get_position_by_symbol(self, symbol: str) -> Optional[Position]:
        sym = symbol if symbol.endswith(".NS") else f"{symbol}.NS"
        for p in self.positions:
            if p.symbol == sym and p.is_open:
                return p
        return None

    def get_portfolio_summary(self) -> dict:
        """Return portfolio-level stats."""
        open_pos = self.get_open_positions()
        closed_pos = self.get_closed_positions()

        total_invested = sum(p.position_value for p in open_pos)
        total_current = sum(p.current_price * p.shares for p in open_pos)
        total_pnl = total_current - total_invested

        wins = [p for p in closed_pos if p.final_pnl_pct and p.final_pnl_pct > 0]
        losses = [p for p in closed_pos if p.final_pnl_pct and p.final_pnl_pct < 0]

        return {
            "open_count": len(open_pos),
            "closed_count": len(closed_pos),
            "total_invested": round(total_invested, 2),
            "total_current_value": round(total_current, 2),
            "unrealised_pnl": round(total_pnl, 2),
            "unrealised_pnl_pct": round((total_pnl / total_invested * 100) if total_invested > 0 else 0, 2),
            "closed_wins": len(wins),
            "closed_losses": len(losses),
            "closed_win_rate": round(len(wins) / len(closed_pos) * 100, 1) if closed_pos else 0,
            "avg_win_pct": round(sum(p.final_pnl_pct for p in wins) / len(wins), 2) if wins else 0,
            "avg_loss_pct": round(sum(p.final_pnl_pct for p in losses) / len(losses), 2) if losses else 0,
        }