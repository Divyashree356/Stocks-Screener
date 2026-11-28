"""Position tracker — manages open positions with daily exit recommendations.

Stores positions in data/btst.db (positions table). Each daily refresh:
1. Fetches current price for every open position
2. Updates trailing stop, P&L, days held
3. Checks exit conditions (hard SL, trailing SL, target, time expiry)
4. Sets action (HOLD / ADD / EXIT) with plain-English reason
"""

import config
import json
import logging
import yfinance as yf
import uuid
from datetime import date, timedelta
from pathlib import Path
from typing import List, Optional

from src.core.models import Position
from src.data import StockDataFetcher
from src.core.indicators import calculate_trailing_stop, calculate_pyramid_signal, detect_reversal_signal

logger = logging.getLogger(__name__)

MAX_HOLDING_DAYS = 30


class PositionTracker:
    """Manage tracked positions with daily refresh and exit logic."""

    def __init__(self, portfolio: str = "paper", positions_file: Path = None):
        # positions_file param kept for backward-compat with PortfolioImporter; ignored (DB-backed)
        self.portfolio_name = portfolio
        self.positions: List[Position] = self._load()

    # ── persistence ──────────────────────────────────────────────

    def _load(self) -> List[Position]:
        from src.storage.database import get_db
        conn = get_db()
        try:
            rows = conn.execute(
                "SELECT * FROM positions WHERE portfolio = ?", (self.portfolio_name,)
            ).fetchall()
            result = []
            for row in rows:
                d = dict(row)
                d.pop("portfolio", None)
                if isinstance(d.get("avg_history"), str):
                    d["avg_history"] = json.loads(d["avg_history"])
                # SQLite stores booleans as int; Pydantic coerces int→bool fine
                try:
                    result.append(Position(**d))
                except Exception as e:
                    logger.warning(f"Could not load position {d.get('id')}: {e}")
            return result
        except Exception as e:
            logger.warning(f"Could not load positions: {e}")
            return []
        finally:
            conn.close()

    def _save(self):
        from src.storage.database import get_db
        conn = get_db()
        try:
            with conn:
                conn.execute(
                    "DELETE FROM positions WHERE portfolio = ?", (self.portfolio_name,)
                )
                for p in self.positions:
                    d = p.model_dump(mode="json")
                    conn.execute("""
                        INSERT INTO positions (
                            id, portfolio, symbol, entry_price, entry_date, shares,
                            position_value, hard_stop_price, first_target_price, second_target_price,
                            confidence_score, market_cap_category, regime_at_entry, sector,
                            current_price, current_pnl_pct, current_pnl_amount,
                            days_held, days_remaining, trailing_stop_price, trailing_stop_active,
                            sl_at_breakeven, pyramid_triggered, pyramid_date,
                            status, exit_price, exit_date, exit_reason, final_pnl_pct,
                            volume_score, momentum_score, technical_score, pattern_score,
                            avg_count, avg_history, action, action_reason, peak_return_pct
                        ) VALUES (
                            ?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?
                        )
                    """, (
                        d["id"], self.portfolio_name, d["symbol"],
                        d["entry_price"], str(d["entry_date"]), d["shares"],
                        d["position_value"], d["hard_stop_price"],
                        d["first_target_price"], d["second_target_price"],
                        d["confidence_score"], d["market_cap_category"],
                        d["regime_at_entry"], d["sector"],
                        d.get("current_price"), d.get("current_pnl_pct"), d.get("current_pnl_amount"),
                        d.get("days_held", 0), d.get("days_remaining", 0),
                        d.get("trailing_stop_price"), int(d.get("trailing_stop_active") or False),
                        int(d.get("sl_at_breakeven") or False), int(d.get("pyramid_triggered") or False),
                        str(d["pyramid_date"]) if d.get("pyramid_date") else None,
                        d.get("status", "open"),
                        d.get("exit_price"), str(d["exit_date"]) if d.get("exit_date") else None,
                        d.get("exit_reason"), d.get("final_pnl_pct"),
                        d.get("volume_score"), d.get("momentum_score"),
                        d.get("technical_score"), d.get("pattern_score"),
                        d.get("avg_count", 0), json.dumps(d.get("avg_history", [])),
                        d.get("action"), d.get("action_reason"),
                        d.get("peak_return_pct", 0.0),
                    ))
        except Exception as e:
            logger.error(f"Could not save positions: {e}")
            raise
        finally:
            conn.close()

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
        entry_date: date = None,
        sector: str = None,
        volume_score: int = None,
        momentum_score: int = None,
        technical_score: int = None,
        pattern_score: int = None,
    ) -> Position:
        """Record a new open position."""
        pos = Position(
            id=str(uuid.uuid4()),
            symbol=symbol if symbol.endswith(".NS") else f"{symbol}.NS",
            entry_price=entry_price,
            entry_date=entry_date or date.today(),
            shares=shares,
            position_value=round(entry_price * shares, 2),
            hard_stop_price=hard_stop_price,
            first_target_price=first_target,
            second_target_price=second_target,
            confidence_score=confidence,
            market_cap_category=market_cap_category,
            regime_at_entry=regime,
            sector=sector,
            current_price=entry_price,
            days_remaining=MAX_HOLDING_DAYS,
            volume_score=volume_score,
            momentum_score=momentum_score,
            technical_score=technical_score,
            pattern_score=pattern_score,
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

        # Fetch OHLCV — use 3mo for imported positions (RSI needs history), 30d for BTST
        period = "3mo" if pos.hard_stop_price == 0 else "30d"
        df = fetcher.fetch_ohlcv([pos.symbol], period=period, interval="1d")
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.droplevel(1)
        if df.empty:
            pos.action = "WATCH"
            pos.action_reason = "Could not fetch data"
            return

        current_price = float(df["Close"].dropna().iloc[-1])
        try:
            live = yf.Ticker(pos.symbol).fast_info.last_price
            if live and live > 0:
                current_price = float(live)
        except Exception:
            pass
        pos.current_price = round(current_price, 2)
        pos.current_pnl_pct = round(((current_price - pos.entry_price) / pos.entry_price) * 100, 2)
        pos.current_pnl_amount = round((current_price - pos.entry_price) * pos.shares, 2)
        # Use day_high for peak — matches simulator which also tracks intraday high
        try:
            day_high = float(df["High"].dropna().iloc[-1])
            day_high_pct = round(((day_high - pos.entry_price) / pos.entry_price) * 100, 2)
            if day_high_pct > pos.peak_return_pct:
                pos.peak_return_pct = day_high_pct
        except Exception:
            if pos.current_pnl_pct > pos.peak_return_pct:
                pos.peak_return_pct = pos.current_pnl_pct
        pos.days_held = (date.today() - pos.entry_date).days
        pos.days_remaining = max(0, MAX_HOLDING_DAYS - pos.days_held)

        # No stop/target set — imported position, use smart action logic
        if pos.hard_stop_price == 0:
            action, reason = self._determine_action_imported(pos, df, current_price)
            pos.action = action
            pos.action_reason = reason
            return

        # Trailing stop calculation
        trail = calculate_trailing_stop(df)
        if trail["trailing_stop_price"] > 0:
            pos.trailing_stop_price = trail["trailing_stop_price"]

        # ATR-based thresholds — stock-specific volatility determines trigger points.
        # Multipliers from plan: breakeven 1.0×, trailing 1.5×, pyramid 2.0×, noise -0.8×.
        # Floors prevent premature triggers on unusually low-ATR days.
        atr_pct = (trail["atr"] / current_price * 100) if trail["atr"] > 0 and current_price > 0 else 0
        if atr_pct > 0:
            trailing_trigger  = max(1.5 * atr_pct, 3.0)
            breakeven_trigger = max(1.0 * atr_pct, 1.5)
            pyramid_trigger   = max(2.0 * atr_pct, 3.0)
            noise_floor       = -0.8 * atr_pct
        else:
            trailing_trigger  = 3.0
            breakeven_trigger = 2.0
            pyramid_trigger   = 4.0
            noise_floor       = -1.5

        # Snapshot before any state changes — used for ADD action detection below.
        # ADD fires the first time pyramid level is reached (sl_was_at_breakeven=False),
        # not on subsequent calls (where sl_at_breakeven is already persisted as True).
        sl_was_at_breakeven = pos.sl_at_breakeven

        # Activate trailing stop once gain >= 1.5×ATR (floor 3%)
        if pos.current_pnl_pct >= trailing_trigger:
            pos.trailing_stop_active = True

        # Move SL to breakeven once gain >= 1.0×ATR (floor 1.5%)
        if pos.current_pnl_pct >= breakeven_trigger and not pos.sl_at_breakeven:
            pos.sl_at_breakeven = True
            pos.hard_stop_price = pos.entry_price  # SL now at entry

        # Pyramid check — once gain >= 2.0×ATR (floor 3%)
        if not pos.pyramid_triggered and pos.current_pnl_pct >= pyramid_trigger:
            pos.pyramid_triggered = True
            pos.pyramid_date = date.today()

        # ── Trailing stop hit (clear signal — price gave back all gains) ──
        if pos.trailing_stop_active and current_price <= pos.trailing_stop_price:
            pos.action = "EXIT"
            pos.action_reason = f"Trailing stop hit ₹{current_price:.2f} — close manually"
            return

        # ── Target 2 hit ──
        if current_price >= pos.second_target_price:
            pos.action = "TAKE PROFIT"
            pos.action_reason = f"Target 2 reached ₹{current_price:.2f} — consider booking profit"
            return

        # ── Time expiry ──
        if pos.days_remaining <= 0:
            pos.action = "REVIEW"
            pos.action_reason = f"30-day window expired — reassess or close manually"
            return

        # ── Price vs stop — buffer-aware ──
        # Hard stop: 0.5% buffer before EXIT fires (small noise below stop = WATCH not EXIT)
        # Breakeven stop: 1.0% buffer — SL moved to entry as protection, not as thesis signal
        buffer_pct = 1.0 if pos.sl_at_breakeven else 0.5
        stop_exit_price = pos.hard_stop_price * (1 - buffer_pct / 100)

        if current_price <= stop_exit_price:
            label = "Breakeven SL" if pos.sl_at_breakeven else "Hard SL"
            if pos.days_held < config.SL_GRACE_DAYS and not pos.sl_at_breakeven:
                breach_depth = (pos.hard_stop_price - current_price) / pos.hard_stop_price
                if breach_depth > config.SL_GRACE_HARD_BREACH:
                    pos.action = "EXIT"
                    pos.action_reason = (
                        f"{label} broken ₹{current_price:.2f} — "
                        f"{breach_depth*100:.1f}% below SL exceeds {config.SL_GRACE_HARD_BREACH*100:.0f}% hard limit, exit despite grace"
                    )
                elif breach_depth > config.SL_GRACE_SOFT_BREACH:
                    pos.action = "WATCH"
                    pos.action_reason = (
                        f"{label} broken ₹{current_price:.2f} — "
                        f"{breach_depth*100:.1f}% below SL, monitoring (day {pos.days_held}/{config.SL_GRACE_DAYS})"
                    )
                else:
                    pos.action = "HOLD"
                    pos.action_reason = (
                        f"{label} broken ₹{current_price:.2f} but within {config.SL_GRACE_DAYS}d grace — "
                        f"{breach_depth*100:.1f}% breach within noise band, allow recovery"
                    )
                return
            pos.action = "EXIT"
            pos.action_reason = f"{label} clearly broken ₹{current_price:.2f} (stop ₹{pos.hard_stop_price:.0f}) — close manually"
            return

        if current_price <= pos.hard_stop_price:
            label = "breakeven" if pos.sl_at_breakeven else "stop zone"
            pos.action = "WATCH"
            pos.action_reason = f"Near {label} ₹{pos.hard_stop_price:.0f} — monitor closely"
            return

        # ── Still open — set daily action ──
        if pos.pyramid_triggered and not sl_was_at_breakeven:
            pos.action = "ADD"
            pos.action_reason = f"Up {pos.current_pnl_pct:+.1f}% — pyramid triggered, SL moved to breakeven automatically"
        elif pos.current_pnl_pct >= pyramid_trigger:
            pos.action = "HOLD"
            pos.action_reason = f"Up {pos.current_pnl_pct:+.1f}% — trailing stop active at ₹{pos.trailing_stop_price:.0f}"
        elif pos.current_pnl_pct >= 0:
            pos.action = "HOLD"
            pos.action_reason = f"Up {pos.current_pnl_pct:+.1f}% — {'SL at breakeven' if pos.sl_at_breakeven else 'SL at ₹' + f'{pos.hard_stop_price:.0f}'}"
        elif pos.current_pnl_pct > noise_floor:
            pos.action = "HOLD"
            pos.action_reason = f"Down {pos.current_pnl_pct:.1f}% — within noise, SL at ₹{pos.hard_stop_price:.0f}"
        elif pos.days_remaining >= 15:
            reversal = detect_reversal_signal(df)
            if reversal["reversal_detected"] and reversal["reversal_type"] == "bullish":
                pos.action = "AVERAGE"
                pos.action_reason = f"Down {pos.current_pnl_pct:.1f}% but bullish reversal signals — consider averaging"
            else:
                pos.action = "WATCH"
                pos.action_reason = f"Down {pos.current_pnl_pct:.1f}% — {pos.days_remaining}d remaining, monitor for reversal"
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

                current_price = float(df["Close"].dropna().iloc[-1])
                try:
                    live = yf.Ticker(pos.symbol).fast_info.last_price
                    if live and live > 0:
                        current_price = float(live)
                except Exception:
                    pass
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

    def get_recently_stopped_symbols(self, cooldown_days: int = 5, stop_tolerance: float = 0.02) -> set:
        """Return symbols stopped out via SL within cooldown_days.

        SL detection: exit_reason contains 'stop'/'sl' OR exit_price within
        stop_tolerance of hard_stop_price (handles free-text reason entries).
        """
        if cooldown_days <= 0:  # P3-4: rule off
            return set()
        cutoff = date.today() - timedelta(days=cooldown_days)
        stopped = set()
        for p in self.get_closed_positions():
            if p.exit_date is None or p.exit_date < cutoff:
                continue
            reason = (p.exit_reason or "").lower()
            reason_is_sl = any(kw in reason for kw in ("stop", "sl", "trailing", "breakeven"))
            price_is_sl = (
                p.exit_price is not None
                and p.hard_stop_price
                and p.exit_price <= p.hard_stop_price * (1 + stop_tolerance)
            )
            if reason_is_sl or price_is_sl:
                stopped.add(p.symbol.replace(".NS", "").replace(".BO", "").upper())
        return stopped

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

    def _determine_action_imported(self, pos: Position, df, current_price: float) -> tuple:
        """Determine smart action for imported positions (no hard stop set)."""
        import pandas as pd
        from src.core.indicators.momentum import calculate_rsi
        from src.core.indicators.signals import detect_reversal_signal, get_dynamic_target
        import config

        pnl_pct = pos.current_pnl_pct

        # ATR-based thresholds — use fixed 10-day window so they stay
        # sensible (4-8%) regardless of how long the position has been held
        risk = get_dynamic_target(
            historical_df=df,
            holding_days=10,
            atr_period=14,
            multiplier_per_day=config.ATR_TARGET_MULTIPLIER,
            max_target_large_cap=config.MAX_TARGET_LARGE_CAP,
            max_target_midsmall_cap=config.MAX_TARGET_MIDSMALL_CAP,
            # Bug 9 fix: Position carries market_cap_category — pass it so
            # imported mid/small-caps use their wider target/SL caps.
            market_cap_category=pos.market_cap_category or "large_cap",
            atr_stop_loss_multiplier=config.ATR_STOP_LOSS_MULTIPLIER,
            max_stop_loss_large_cap=config.MAX_STOP_LOSS_LARGE_CAP,
            max_stop_loss_midsmall_cap=config.MAX_STOP_LOSS_MIDSMALL_CAP,
        )
        if risk is None:
            return "HOLD", "ATR computation invalid — no actionable signal"
        profit_threshold_pct = risk["target_pct"]    # e.g. 4–6% — ATR-based "full move"
        exit_threshold_pct = -risk["stop_loss_pct"]  # e.g. -2.5% to -4% — negative

        # Unconditional thresholds — extreme moves need no RSI/pattern confirmation
        unconditional_profit = 2 * profit_threshold_pct   # e.g. ~10-12%
        unconditional_loss   = 3 * exit_threshold_pct     # e.g. ~-9 to -12% (already negative)

        # ── BOOK PROFIT ──────────────────────────────────────────
        # Unconditional — 2× ATR target exceeded, no confirmation needed
        if pnl_pct >= unconditional_profit:
            return "BOOK PROFIT", f"Up {pnl_pct:+.1f}% — 2× ATR target ({unconditional_profit:.1f}%) exceeded, book now"

        # ATR target reached — book profit unconditionally
        if pnl_pct >= profit_threshold_pct:
            return "BOOK PROFIT", f"Up {pnl_pct:+.1f}% — ATR target ({profit_threshold_pct:.1f}%) reached"

        # ── EXIT (loss) ───────────────────────────────────────────
        # Unconditional — 3× ATR stop breached, no confirmation needed
        if pnl_pct <= unconditional_loss:
            return "EXIT", f"Down {pnl_pct:.1f}% — 3× ATR stop ({abs(unconditional_loss):.1f}%) breached, exit to preserve capital"

        # Conditional — past ATR stop AND (RSI falling + new lows)
        if pnl_pct <= exit_threshold_pct and len(df) >= 10:
            rsi = calculate_rsi(df["Close"], period=14)
            if len(rsi) >= 5 and not pd.isna(rsi.iloc[-1]) and not pd.isna(rsi.iloc[-5]):
                rsi_falling = float(rsi.iloc[-1]) < float(rsi.iloc[-5])
            else:
                rsi_falling = False

            recent_lows = df["Low"].iloc[-5:]
            making_new_lows = float(recent_lows.iloc[-1]) <= float(recent_lows.min()) * 1.001

            if rsi_falling and making_new_lows:
                return "EXIT", f"Down {pnl_pct:.1f}% — ATR stop {exit_threshold_pct:.1f}% breached, RSI falling + new lows"

        # ── AVG (averaging opportunity) ──────────────────────────
        if pnl_pct < 0 and pos.avg_count < 2 and len(df) >= 20:
            signals_met = self._count_avg_signals(df, current_price)
            if signals_met >= 3:
                return "AVG", f"Down {pnl_pct:.1f}% — {signals_met}/5 stabilization signals met"

        # ── WAIT (down but not ready) ─────────────────────────────
        if pnl_pct < 0:
            if pos.avg_count >= 2:
                return "WAIT", f"Down {pnl_pct:.1f}% — already averaged {pos.avg_count}× (max reached)"
            return "WAIT", f"Down {pnl_pct:.1f}% — stabilization signals not strong enough yet"

        # ── HOLD ─────────────────────────────────────────────────
        return "HOLD", f"{pnl_pct:+.1f}% from avg cost"

    def _count_avg_signals(self, df, current_price: float) -> int:
        """Count how many averaging stabilization signals are met."""
        import pandas as pd
        from src.core.indicators.momentum import calculate_rsi
        from src.core.indicators.signals import detect_reversal_signal
        from src.core.indicators.trend import calculate_support_resistance, is_near_support

        count = 0

        # 1. No new lower lows in last 5 candles
        lows = df["Low"].iloc[-5:]
        if float(lows.iloc[-1]) > float(lows.min()) * 1.001:
            count += 1

        # 2. RSI was oversold and turning up
        rsi = calculate_rsi(df["Close"], period=14)
        if len(rsi) >= 3 and not pd.isna(rsi.iloc[-1]) and not pd.isna(rsi.iloc[-3]):
            if float(rsi.iloc[-3]) < 35 and float(rsi.iloc[-1]) > float(rsi.iloc[-3]):
                count += 1

        # 3. Volume shrinking on red days
        avg_vol = float(df["Volume"].iloc[-10:].mean())
        red_days = df[df["Close"] < df["Open"]].iloc[-5:]
        if red_days.empty or float(red_days["Volume"].mean()) < avg_vol * 0.8:
            count += 1

        # 4. Near support
        support, _ = calculate_support_resistance(df, window=20)
        if is_near_support(current_price, support, tolerance=0.02):
            count += 1

        # 5. Bullish pattern
        reversal = detect_reversal_signal(df)
        if reversal["reversal_detected"] and reversal["reversal_type"] == "bullish":
            count += 1

        return count

    def record_average(self, symbol: str, price: float, shares: int) -> Optional[Position]:
        """Record an averaging action — updates entry_price, shares, avg_count, avg_history."""
        pos = self.get_position_by_symbol(symbol)
        if not pos:
            return None

        new_total_shares = pos.shares + shares
        new_avg_price = round(
            (pos.shares * pos.entry_price + shares * price) / new_total_shares, 2
        )

        pos.avg_history.append({
            "date": date.today().isoformat(),
            "price": price,
            "shares": shares,
        })
        pos.avg_count += 1
        pos.entry_price = new_avg_price
        pos.peak_return_pct = 0.0  # reset MFE — new cost basis, new clock
        pos.shares = new_total_shares
        pos.position_value = round(new_avg_price * new_total_shares, 2)

        self._save()
        logger.info(f"Averaged {pos.symbol}: {shares} shares @ ₹{price} → new avg ₹{new_avg_price}, total {new_total_shares} shares")
        return pos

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