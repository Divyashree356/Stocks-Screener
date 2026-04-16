"""Backtesting engine for BTST Stock Screener."""

import uuid
from datetime import date, datetime, timedelta
from typing import List, Optional
from statistics import mean

import yfinance as yf
import pandas as pd
from rich.progress import Progress, SpinnerColumn, TextColumn, BarColumn, TaskProgressColumn

from src.core.models import BacktestRun, BacktestSignal
from src.data import IndexFetcher
from src.storage.database import DatabaseManager
from src.core import indicators
from src.core.indicators import calculate_adx, calculate_close_position
import config

# Nifty 50 ticker for regime detection from historical data
NIFTY_TICKER = "^NSEI"


class BacktestRunner:
    """Backtesting engine for historical signal analysis."""
    
    VALID_PERIODS = ["6mo", "1y", "2y", "3y"]
    
    def __init__(
        self,
        index_name: str,
        period: str,
        holding_days: List[int],
        min_confidence: int = config.MIN_CONFIDENCE_THRESHOLD,
        weight_volume: int = None,
        weight_momentum: int = None,
        weight_technical: int = None,
        weight_pattern: int = None,
    ):
        # Validate inputs
        if period not in self.VALID_PERIODS:
            raise ValueError(f"Period must be one of {self.VALID_PERIODS}")

        if any(d < 1 or d > 30 for d in holding_days):
            raise ValueError("Holding days must be between 1 and 30")

        self.index_name = index_name
        self.period = period
        self.holding_days = holding_days
        self.min_confidence = min_confidence

        # Scoring weights — default to config values
        # Note: delivery % is always 0 in backtesting, so volume max = weight // 2
        self.w_volume    = weight_volume    if weight_volume    is not None else config.VOLUME_WEIGHT
        self.w_momentum  = weight_momentum  if weight_momentum  is not None else config.MOMENTUM_WEIGHT
        self.w_technical = weight_technical if weight_technical is not None else config.TECHNICAL_WEIGHT
        self.w_pattern   = weight_pattern   if weight_pattern   is not None else config.PATTERN_WEIGHT

        self.db = DatabaseManager()
        self.all_signals: List[BacktestSignal] = []
        self.all_data: Optional[pd.DataFrame] = None
        self.symbols: List[str] = []
    
    def run(self) -> BacktestRun:
        """Execute backtest and return results."""
        # Log backtest configuration
        import logging
        logger = logging.getLogger(__name__)
        logger.info(f"Running backtest with min_confidence={self.min_confidence}, "
                   f"index={self.index_name}, period={self.period}, "
                   f"holding_days={self.holding_days}")
        
        # Create run record
        run = BacktestRun(
            id=str(uuid.uuid4()),
            run_date=datetime.now(),
            index_name=self.index_name,
            period=self.period,
            holding_days=",".join(map(str, self.holding_days)),
            min_confidence=self.min_confidence,
            notes=(
                "Delivery % score = 0 for all historical signals. "
                "NSE does not provide historical delivery data. "
                "Live scan results will differ."
            )
        )
        
        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            TaskProgressColumn(),
            console=None,
        ) as progress:
            
            # Step 1: Fetch symbols
            task_symbols = progress.add_task("Fetching symbols...", total=None)
            self._fetch_symbols()
            progress.update(task_symbols, completed=True)
            
            # Step 2: Fetch historical data
            task_data = progress.add_task(
                f"Fetching data for {len(self.symbols)} symbols...",
                total=100
            )
            self._fetch_historical_data()
            progress.update(task_data, completed=100)
            
            # Step 3: Get trading days
            trading_days = self._get_trading_days()
            
            # Step 4: Replay each trading day
            task_replay = progress.add_task(
                f"Replaying {len(trading_days)} trading days...",
                total=len(trading_days)
            )
            
            for i, day in enumerate(trading_days):
                self._process_trading_day(day)
                progress.update(task_replay, completed=i + 1)
            
            # Step 5: Resolve outcomes
            task_resolve = progress.add_task(
                f"Resolving {len(self.all_signals)} signal outcomes...",
                total=len(self.all_signals)
            )
            self._resolve_outcomes(progress, task_resolve)
            
            # Step 6: Calculate stats
            task_stats = progress.add_task("Calculating statistics...", total=None)
            run = self._calculate_stats(run)
            progress.update(task_stats, completed=True)
            
            # Step 7: Save to database
            task_save = progress.add_task("Saving results...", total=None)
            self.db.save_backtest_run(run)
            self.db.save_backtest_signals(self.all_signals)
            progress.update(task_save, completed=True)
        
        return run
    
    def _fetch_symbols(self) -> None:
        """Fetch symbols to backtest."""
        if self.index_name == "all":
            # Fetch all symbols across all indices (deduplicated)
            fetcher = IndexFetcher()
            all_symbols = set()
            indices = ["nifty50", "nifty100", "niftynext50", "niftybank", "niftymidcap50", "niftyit"]
            for idx in indices:
                try:
                    symbols = fetcher.get_index_symbols(idx)
                    all_symbols.update(symbols)
                except Exception:
                    pass
            self.symbols = sorted(list(all_symbols))
        else:
            fetcher = IndexFetcher()
            self.symbols = fetcher.get_index_symbols(self.index_name)
    
    def _fetch_historical_data(self) -> None:
        """Fetch full OHLCV history for all symbols."""
        # Calculate extended period for indicators (add 30 days buffer)
        period_days = self._period_to_days(self.period)
        extended_days = period_days + 30
        
        # Map to yfinance period format
        if extended_days <= 90:
            yf_period = "3mo"
        elif extended_days <= 180:
            yf_period = "6mo"
        elif extended_days <= 365:
            yf_period = "1y"
        elif extended_days <= 730:
            yf_period = "2y"
        else:
            yf_period = "3y"
        
        # Include ^NSEI for historical regime detection
        download_symbols = self.symbols.copy()
        if NIFTY_TICKER not in download_symbols:
            download_symbols.append(NIFTY_TICKER)
        
        # Batch download all symbols + Nifty
        self.all_data = yf.download(
            download_symbols,
            period=yf_period,
            interval="1d",
            group_by="ticker",
            auto_adjust=True,
            progress=False
        )
    
    def _get_trading_days(self) -> List[date]:
        """Get all trading days in the backtest period."""
        period_days = self._period_to_days(self.period)
        
        # Get the last N days from the data
        if isinstance(self.all_data.columns, pd.MultiIndex):
            # Multiple symbols - use first symbol's dates
        
            valid_symbol = next(
                (s for s in self.symbols
                if s in self.all_data.columns
                and self.all_data[s] is not None
                and not self.all_data[s].dropna(how='all').empty),
                None
            )
            if valid_symbol is None:
                return []
            dates = self.all_data[valid_symbol].index
        else:
            # Single symbol
            dates = self.all_data.index
        
        # Return last period_days worth of dates
        return [d.date() for d in dates[-period_days:]]
    
    def _process_trading_day(self, day: date) -> None:
        """Process a single trading day and generate signals."""
        import logging
        logger = logging.getLogger(__name__)
        
        # Slice data: only use data UP TO this day (no future leak)
        if isinstance(self.all_data.columns, pd.MultiIndex):
            # Multiple symbols
            slice_data = {}
            for symbol in self.symbols:
                if symbol in self.all_data.columns:
                    sym_data = self.all_data[symbol]
                    if sym_data is None or sym_data.dropna(how='all').empty:
                        logger.warning(f"No data for {symbol}, skipping")
                        continue
                    sliced = sym_data[sym_data.index.date <= day]
                    if len(sliced) >= 30:  # Need 30 candles for indicators
                        slice_data[symbol] = sliced
        else:
            # Single symbol
            sliced = self.all_data[self.all_data.index.date <= day]
            slice_data = {self.symbols[0]: sliced} if len(sliced) >= 30 else {}
        
        if not slice_data:
            return
        
        # Calculate historical regime from Nifty data sliced up to this day
        nifty_regime = "unknown"
        if isinstance(self.all_data.columns, pd.MultiIndex) and NIFTY_TICKER in self.all_data.columns:
            nifty_data = self.all_data[NIFTY_TICKER]
            nifty_slice = nifty_data[nifty_data.index.date <= day].dropna(subset=['Close'])
            nifty_regime = self._calculate_historical_regime(nifty_slice)
        
        # Generate signals for each symbol
        for symbol, data in slice_data.items():
            if symbol == NIFTY_TICKER:
                continue  # Skip Nifty itself — it's only for regime
            if len(data) < 30:
                continue
            
            # Calculate indicators
            df = indicators.calculate_all_indicators(data)
            
            # Get latest values
            latest = df.iloc[-1]
            prev = df.iloc[-2] if len(df) > 1 else latest
            
            # Calculate scores manually (adapted from screener)
            signal = self._generate_signal_from_data(symbol, day, latest, prev, df, nifty_regime)
            
            # Apply regime-based confidence adjustment (same logic as live screener)
            # Filter both bear and unknown regimes (insufficient history)
            effective_threshold = self.min_confidence
            if nifty_regime in ["bear", "unknown"]:
                effective_threshold = self.min_confidence + config.REGIME_BEAR_ADJUSTMENT
                if nifty_regime == "unknown":
                    logger.debug(f"Day {day}: insufficient history for regime — treating as bear")
            elif nifty_regime == "sideways":
                effective_threshold = self.min_confidence + config.REGIME_SIDEWAYS_ADJUSTMENT
            
            if signal and signal.confidence_score >= effective_threshold:
                # Record signal for each holding period
                for hd in self.holding_days:
                    signal_copy = self._copy_signal_for_holding_days(signal, hd)
                    self.all_signals.append(signal_copy)
    
    def _calculate_historical_regime(self, nifty_slice: pd.DataFrame) -> str:
        """
        Calculate market regime from historical Nifty 50 data slice.
        Uses same logic as RegimeDetector but on historical data.
        
        Uses EMA50+ADX when < 200 candles available (early backtest periods),
        EMA50+EMA200+ADX when >= 200 candles (full regime detection).
        """
        if len(nifty_slice) < 50:
            return "unknown"   # Not enough data for any indicator

        close = nifty_slice['Close']
        current = close.iloc[-1]

        # Always calculate EMA50 (needs only 50 candles)
        ema50 = close.ewm(span=50, adjust=False).mean().iloc[-1]

        # ADX from indicators.py
        adx_series = calculate_adx(nifty_slice, period=14)
        adx = adx_series.iloc[-1] if len(adx_series) > 0 else 0

        # Use EMA200 only when enough history available
        if len(nifty_slice) >= 200:
            ema200 = close.ewm(span=200, adjust=False).mean().iloc[-1]
            # Full regime detection with both EMAs
            if current > ema50 and current > ema200 and adx > 25:
                return "bull"
            elif current < ema50 and current < ema200 and adx > 20:
                return "bear"
            else:
                return "sideways"
        else:
            # Fallback: EMA50 + ADX only (early backtest periods)
            if current > ema50 and adx > 25:
                return "bull"
            elif current < ema50 and adx > 20:
                return "bear"
            else:
                return "sideways"
    
    def _generate_signal_from_data(
        self,
        symbol: str,
        signal_date: date,
        latest: pd.Series,
        prev: pd.Series,
        df: pd.DataFrame,
        market_regime: str = "unknown"
    ) -> Optional[BacktestSignal]:
        """Generate signal from historical data."""
        # Calculate component scores — proportional to configured weights.
        # Delivery % is always 0 in backtesting (no historical data), so
        # volume max = w_volume // 2 (spike-only, same as live screener).
        confidence = 0

        def _pct(frac: float, max_pts: int) -> int:
            """Return frac * max_pts, rounded down."""
            return int(frac * max_pts)

        # ── Volume score (spike only; max = w_volume // 2) ──────────────
        vol_max = self.w_volume // 2
        volume_spike = latest.get('Volume_Spike', 1)
        if volume_spike > 3.0:
            volume_score = _pct(1.00, vol_max)
        elif volume_spike > 2.5:
            volume_score = _pct(0.80, vol_max)
        elif volume_spike > 2.0:
            volume_score = _pct(0.60, vol_max)
        elif volume_spike > 1.5:
            volume_score = _pct(0.40, vol_max)
        elif volume_spike > 1.0:
            volume_score = _pct(0.20, vol_max)
        else:
            volume_score = 0
        confidence += volume_score

        # ── Momentum score (max = w_momentum) ───────────────────────────
        price_change = ((latest['Close'] - prev['Close']) / prev['Close'] * 100) if prev['Close'] > 0 else 0
        if 2 <= price_change <= 5:
            momentum_score = _pct(1.00, self.w_momentum)
        elif 1.5 <= price_change < 2:
            momentum_score = _pct(0.80, self.w_momentum)
        elif 1 <= price_change < 1.5:
            momentum_score = _pct(0.60, self.w_momentum)
        elif 0.5 <= price_change < 1:
            momentum_score = _pct(0.40, self.w_momentum)
        elif 0 <= price_change < 0.5:
            momentum_score = _pct(0.20, self.w_momentum)
        else:
            momentum_score = 0
        confidence += momentum_score

        # ── Technical score (RSI 54% + MACD 46% of w_technical) ─────────
        rsi_max  = int(self.w_technical * 0.54)
        macd_max = self.w_technical - rsi_max
        technical_score = 0
        rsi = latest.get('RSI')
        if rsi:
            if 45 <= rsi <= 55:
                technical_score += rsi_max
            elif 40 <= rsi <= 60:
                technical_score += _pct(0.67, rsi_max)
        macd = latest.get('MACD')
        macd_signal_val = latest.get('MACD_Signal')
        if macd and macd_signal_val and macd > macd_signal_val:
            technical_score += macd_max
        technical_score = min(technical_score, self.w_technical)
        confidence += technical_score

        # ── Pattern score (close position 60% + trend 40% of w_pattern) ─
        close_max = int(self.w_pattern * 0.60)
        trend_max = self.w_pattern - close_max
        close_pos = calculate_close_position(df)
        if close_pos >= 0.8:
            close_score = close_max
        elif close_pos >= 0.6:
            close_score = _pct(0.67, close_max)
        elif close_pos >= 0.4:
            close_score = _pct(0.33, close_max)
        else:
            close_score = 0
        trend_score = 0
        sma_20 = latest.get('SMA_20')
        ema_20 = latest.get('EMA_20')
        if sma_20 and latest['Close'] > sma_20:
            trend_score += trend_max // 2
        if ema_20 and latest['Close'] > ema_20:
            trend_score += trend_max - trend_max // 2
        pattern_score = min(close_score + trend_score, self.w_pattern)
        confidence += pattern_score
        
        # Only return if meets minimum confidence
        if confidence < self.min_confidence:
            return None
        
        # Calculate risk metrics
        risk_metrics = indicators.get_dynamic_target(
            historical_df=df,
            holding_days=max(self.holding_days),
            atr_period=config.RSI_PERIOD,
            multiplier_per_day=config.ATR_TARGET_MULTIPLIER,
            max_target_large_cap=config.MAX_TARGET_LARGE_CAP,
            max_target_midsmall_cap=config.MAX_TARGET_MIDSMALL_CAP,
            atr_stop_loss_multiplier=config.ATR_STOP_LOSS_MULTIPLIER,
            max_stop_loss_large_cap=config.MAX_STOP_LOSS_LARGE_CAP,
            max_stop_loss_midsmall_cap=config.MAX_STOP_LOSS_MIDSMALL_CAP,
        )
        
        entry = float(latest['Close'])
        
        # Safely extract target/stop-loss — handle None and NaN
        raw_target = risk_metrics.get('target_price')
        raw_sl = risk_metrics.get('stop_loss_price')
        target = float(raw_target) if raw_target is not None and pd.notna(raw_target) else entry * 1.04
        stop_loss = float(raw_sl) if raw_sl is not None and pd.notna(raw_sl) else entry * 0.98
        
        # Determine market cap category (simplified)
        market_cap = "large_cap"  # Default for backtesting
        
        return BacktestSignal(
            id=str(uuid.uuid4()),
            run_id="",  # Will be set later
            symbol=symbol,
            signal_date=signal_date,
            holding_days=max(self.holding_days),
            confidence_score=min(confidence, 100),
            volume_score=volume_score,
            technical_score=technical_score,
            momentum_score=momentum_score,
            pattern_score=pattern_score,
            market_regime=market_regime,
            market_cap_category=market_cap,
            entry_price=entry,
            target_price=target,
            stop_loss=stop_loss
        )
    
    def _copy_signal_for_holding_days(self, signal: BacktestSignal, hd: int) -> BacktestSignal:
        """Create a copy of signal with specific holding days."""
        return BacktestSignal(
            id=str(uuid.uuid4()),
            run_id=signal.run_id,
            symbol=signal.symbol,
            signal_date=signal.signal_date,
            holding_days=hd,
            confidence_score=signal.confidence_score,
            volume_score=signal.volume_score,
            technical_score=signal.technical_score,
            momentum_score=signal.momentum_score,
            pattern_score=signal.pattern_score,
            market_regime=signal.market_regime,
            market_cap_category=signal.market_cap_category,
            entry_price=signal.entry_price,
            target_price=signal.target_price,
            stop_loss=signal.stop_loss
        )
    
    def _resolve_outcomes(
        self,
        progress: Progress,
        task_id: int
    ) -> None:
        """
        Simulate daily exit decisions for each signal.
        Checks 6 exit conditions in priority order.
        Max hold: 30 days regardless of holding_days param.
        """
        # Get Nifty data for reversal checks
        nifty_data = None
        if isinstance(self.all_data.columns, pd.MultiIndex) and NIFTY_TICKER in self.all_data.columns:
            nifty_data = self.all_data[NIFTY_TICKER]
        
        for i, signal in enumerate(self.all_signals):
            self._simulate_position(signal, nifty_data)
            progress.update(task_id, completed=i + 1)
    
    def _simulate_position(
        self,
        signal: BacktestSignal,
        nifty_data: Optional[pd.DataFrame]
    ) -> None:
        """Simulate daily position management with 6 exit conditions."""
        import logging
        logger = logging.getLogger(__name__)
        
        entry_price = signal.entry_price
        hard_stop = entry_price * (1 - config.MAX_STOP_LOSS_LARGE_CAP / 100)
        first_target = entry_price * 1.04      # +4% pyramid trigger
        second_target = entry_price * 1.08     # +8% aggressive trail
        max_hold_days = 30
        
        # State tracking
        sl_moved_to_breakeven = False
        pyramid_triggered = False
        trailing_stop_active = False
        trailing_stop_price = hard_stop
        recent_high = entry_price
        
        # Get symbol data
        if isinstance(self.all_data.columns, pd.MultiIndex):
            if signal.symbol not in self.all_data.columns:
                signal.outcome = "expired"
                signal.actual_return_pct = 0.0
                return
            symbol_data = self.all_data[signal.symbol]
            if symbol_data is None or symbol_data.dropna(how='all').empty:
                signal.outcome = "expired"
                signal.actual_return_pct = 0.0
                return
        else:
            symbol_data = self.all_data
        
        # Get future trading days after signal date
        future_dates = symbol_data[symbol_data.index > pd.Timestamp(signal.signal_date)].index
        future_dates = future_dates[:max_hold_days]
        
        if len(future_dates) == 0:
            signal.outcome = "expired"
            signal.actual_return_pct = 0.0
            return
        
        for i, day in enumerate(future_dates):
            try:
                day_high = float(symbol_data.loc[day, 'High'])
                day_low = float(symbol_data.loc[day, 'Low'])
                day_close = float(symbol_data.loc[day, 'Close'])
                day_open = float(symbol_data.loc[day, 'Open'])
            except (KeyError, TypeError):
                continue
            
            # Update recent high for trailing stop
            if day_close > recent_high:
                recent_high = day_close
            
            # === EXIT CONDITION 1: Stop loss check ===
            # During breathing period (first N days), use a wider SL (2× normal)
            # to give positions room while still protecting against large drops.
            # After breathing period, use normal hard stop.
            if i < config.BACKTEST_MIN_HOLD_DAYS:
                # Wider SL during breathing period: 2× normal SL
                breathing_sl = entry_price * (1 - (config.MAX_STOP_LOSS_LARGE_CAP * 2) / 100)
                if day_low <= breathing_sl:
                    # Exit at the worse of open or breathing SL (realistic fill)
                    actual_exit = min(day_open, breathing_sl) if day_open < breathing_sl else breathing_sl
                    signal.outcome = "loss"
                    signal.exit_price = actual_exit
                    signal.exit_date = day.date()
                    signal.actual_return_pct = ((actual_exit - entry_price) / entry_price) * 100
                    signal.days_to_exit = i + 1
                    return
                continue_sl_check = False
            else:
                continue_sl_check = True
            
            if continue_sl_check:
                current_sl = trailing_stop_price if trailing_stop_active else (
                    entry_price if sl_moved_to_breakeven else hard_stop
                )
                
                if day_low <= current_sl:
                    # Price gapped below SL — exit at day open (realistic)
                    if day_open < current_sl:
                        # Gap down — exit at open price (worse than SL)
                        actual_exit = day_open
                    else:
                        # Normal SL hit during day
                        actual_exit = current_sl
                    
                    signal.exit_price = actual_exit
                    signal.actual_return_pct = ((actual_exit - entry_price) / entry_price) * 100
                    signal.outcome = "loss" if actual_exit < entry_price else "win"
                    signal.exit_date = day.date()
                    signal.days_to_exit = i + 1
                    return
            
            # === EXIT CONDITION 2: First target hit (+4%) → move SL to breakeven ===
            if not pyramid_triggered and day_high >= first_target:
                pyramid_triggered = True
                sl_moved_to_breakeven = True
                trailing_stop_price = entry_price  # SL moves to breakeven
            
            # === EXIT CONDITION 3: Second target hit (+8%) → activate trailing stop ===
            if pyramid_triggered and not trailing_stop_active and day_high >= second_target:
                trailing_stop_active = True
                # Trail = 2×ATR below recent high
                # Use simplified ATR: 1.5% of recent high as approximation
                atr_approx = recent_high * 0.015
                trailing_stop_price = recent_high - (2 * atr_approx)
            
            # === EXIT CONDITION 4: Update trailing stop as price moves up ===
            if trailing_stop_active:
                atr_approx = recent_high * 0.015
                new_trail = recent_high - (2 * atr_approx)
                if new_trail > trailing_stop_price:
                    trailing_stop_price = new_trail  # Only move up, never down
            
            # === EXIT CONDITION 5: Reversal signal (simplified for backtest) ===
            # Use close below 5-day SMA as simple reversal proxy
            slice_end_idx = symbol_data.index.get_loc(day)
            if slice_end_idx >= 5:
                close_series = symbol_data['Close']
                sma5 = close_series.iloc[slice_end_idx-5:slice_end_idx].mean()
                if (day_close < sma5 * 0.98 and  # 2% below 5-day SMA
                    pyramid_triggered and          # Only exit after first target hit
                    trailing_stop_active):         # Only when trailing
                    signal.outcome = "win"
                    signal.exit_price = day_close
                    signal.exit_date = day.date()
                    signal.actual_return_pct = ((day_close - entry_price) / entry_price) * 100
                    signal.days_to_exit = i + 1
                    return
            
            # === EXIT CONDITION 6: Time stop — 30 days elapsed ===
            if i == len(future_dates) - 1:
                signal.outcome = "win" if day_close > entry_price else "loss"
                signal.exit_price = day_close
                signal.exit_date = day.date()
                signal.actual_return_pct = ((day_close - entry_price) / entry_price) * 100
                signal.days_to_exit = i + 1
                return
        
        # Fallback
        signal.outcome = "expired"
        signal.actual_return_pct = 0.0
    
    def _calculate_stats(self, run: BacktestRun) -> BacktestRun:
        """Calculate aggregate statistics."""
        if not self.all_signals:
            return run
        
        # Update run_id for all signals
        for signal in self.all_signals:
            signal.run_id = run.id
        
        # Calculate outcomes
        wins = [s for s in self.all_signals if s.outcome == "win"]
        losses = [s for s in self.all_signals if s.outcome == "loss"]
        
        run.total_signals = len(self.all_signals)
        run.win_rate = len(wins) / len(self.all_signals) * 100 if self.all_signals else 0
        
        if wins:
            run.avg_return_pct = mean([s.actual_return_pct for s in wins if s.actual_return_pct is not None])
        
        if losses:
            losses_pct = [s.actual_return_pct for s in losses if s.actual_return_pct is not None]
            if losses_pct:
                run.avg_loss_pct = mean(losses_pct)
        
        # Calculate risk/reward ratio
        if run.avg_loss_pct != 0:
            run.risk_reward_ratio = abs(run.avg_return_pct / run.avg_loss_pct)
        
        # Find best holding period by win rate
        run.best_holding_days = self._find_best_holding_days()
        
        # Calculate exit timing stats
        self._calculate_exit_timing_stats(run, wins, losses)
        
        return run
    
    def _calculate_exit_timing_stats(
        self,
        run: BacktestRun,
        wins: List[BacktestSignal],
        losses: List[BacktestSignal]
    ) -> None:
        """Calculate variable exit day statistics."""
        # Average days to exit for wins and losses
        wins_with_days = [s for s in wins if s.days_to_exit is not None]
        losses_with_days = [s for s in losses if s.days_to_exit is not None]
        
        if wins_with_days:
            run.avg_days_to_exit_wins = mean([s.days_to_exit for s in wins_with_days])
        else:
            run.avg_days_to_exit_wins = 0.0
        
        if losses_with_days:
            run.avg_days_to_exit_losses = mean([s.days_to_exit for s in losses_with_days])
        else:
            run.avg_days_to_exit_losses = 0.0
        
        # Count early exits (< 10 days) and full runs (>= 25 days)
        all_with_days = wins_with_days + losses_with_days
        run.early_exits = len([s for s in all_with_days if s.days_to_exit < 10])
        run.full_runs = len([s for s in all_with_days if s.days_to_exit >= 25])
    
    def _find_best_holding_days(self) -> Optional[int]:
        """Find holding period with highest win rate."""
        if not self.all_signals:
            return None
        
        best_hd = None
        best_win_rate = 0
        
        for hd in self.holding_days:
            hd_signals = [s for s in self.all_signals if s.holding_days == hd]
            if not hd_signals:
                continue
            
            hd_wins = [s for s in hd_signals if s.outcome == "win"]
            win_rate = len(hd_wins) / len(hd_signals) * 100
            
            if win_rate > best_win_rate:
                best_win_rate = win_rate
                best_hd = hd
        
        return best_hd
    
    def _period_to_days(self, period: str) -> int:
        """Convert period string to days."""
        mapping = {
            "6mo": 126,   # ~21 trading days/month * 6
            "1y": 252,    # ~252 trading days/year
            "2y": 504,
            "3y": 756
        }
        return mapping.get(period, 252)