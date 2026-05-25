"""Backtesting engine for BTST Stock Screener."""

import uuid
from datetime import date, datetime
from typing import Dict, List, Optional
from statistics import mean

import yfinance as yf
import pandas as pd
from rich.progress import Progress, SpinnerColumn, TextColumn, BarColumn, TaskProgressColumn

from src.core.models import BacktestRun, BacktestSignal, Stock
from src.data import IndexFetcher
from src.storage.database import DatabaseManager
from src.core import indicators
from src.core.indicators import calculate_adx
from src.core.scoring import (
    holding_tier,
    calculate_period_rsi,
    calculate_volume_spike_score,
    calculate_volume_accumulation_score,
    calculate_delivery_score,
    calculate_momentum_score,
    calculate_technical_score,
    calculate_pattern_score,
)
import config

# Theoretical max confidence in backtest — delivery always 0 so volume max = spike+accum only.
# spike(VOLUME_WEIGHT//2) + accum(10) + momentum(MOMENTUM_WEIGHT) + technical(TECHNICAL_WEIGHT) + pattern(PATTERN_WEIGHT)
# = 17 + 10 + 25 + 28 + 12 = 92  (live max = 100 with delivery)
# ADX uses linear penalty (not binary gate) so technical_score is always 0-28; denominator is always achievable.
_BACKTEST_MAX_SCORE = (config.VOLUME_WEIGHT // 2) + 10 + config.MOMENTUM_WEIGHT + config.TECHNICAL_WEIGHT + config.PATTERN_WEIGHT

# Long mode: fundamentals unavailable historically → max = V + M + T only (no fundamentals 30pts)
_LONG_BACKTEST_MAX_SCORE = config.LONG_VOLUME_WEIGHT + config.LONG_MOMENTUM_WEIGHT + config.LONG_TECHNICAL_WEIGHT

# Nifty 50 ticker for regime detection from historical data
NIFTY_TICKER = "^NSEI"


def _mcap_category(mcap: Optional[float]) -> str:
    if mcap is None or mcap >= 2e12:
        return "large_cap"
    if mcap >= 20e9:
        return "mid_cap"
    return "small_cap"


class BacktestRunner:
    """Backtesting engine for historical signal analysis."""
    
    VALID_PERIODS = ["6mo", "1y", "2y", "3y"]
    
    def __init__(
        self,
        index_name: str,
        period: str,
        holding_days: List[int],
        min_confidence: int = config.MIN_CONFIDENCE_THRESHOLD,
        mode: str = "btst",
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
        self.mode = mode

        self.db = DatabaseManager()
        self.db.initialize()
        self.all_signals: List[BacktestSignal] = []
        self.all_data: Optional[pd.DataFrame] = None
        self.symbols: List[str] = []
        self._market_caps: Dict[str, Optional[float]] = {}
        self._current_prices: Dict[str, Optional[float]] = {}  # for historical mcap scaling
    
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
            self._fetch_market_caps()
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
    
    def _fetch_market_caps(self) -> None:
        """Fetch current market caps and prices for all symbols (once per run).

        Historical mcap is approximated as: current_mcap × (historical_price / current_price).
        Shares outstanding changes slowly (<10% over 3y for most NSE stocks) so price
        ratio captures the dominant source of mcap change between signal date and today.
        """
        tickers = yf.Tickers(" ".join(self.symbols))
        for sym in self.symbols:
            try:
                fi = tickers.tickers[sym].fast_info
                self._market_caps[sym] = fi.market_cap
                self._current_prices[sym] = fi.last_price
            except Exception:
                self._market_caps[sym] = None
                self._current_prices[sym] = None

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
                and not self.all_data[s].dropna(subset=['Close']).empty),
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
                    if sym_data is None or sym_data.dropna(subset=['Close']).empty:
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
            # bull → lower to MIN_CONFIDENCE_BULL (65); sideways → +10; bear/unknown → +25
            if nifty_regime == "bull":
                effective_threshold = config.MIN_CONFIDENCE_BULL
            elif nifty_regime == "sideways":
                effective_threshold = self.min_confidence + config.REGIME_SIDEWAYS_ADJUSTMENT
            elif nifty_regime in ["bear", "unknown"]:
                effective_threshold = self.min_confidence + config.REGIME_BEAR_ADJUSTMENT
                if nifty_regime == "unknown":
                    logger.debug(f"Day {day}: insufficient history for regime — treating as bear")
            else:
                effective_threshold = self.min_confidence

            if signal and signal.confidence_score >= effective_threshold:
                if self.mode == "auto":
                    # Auto mode already picked the best tier — save as-is, no copies
                    self.all_signals.append(signal)
                else:
                    # Non-auto: copy signal for each requested holding period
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
        market_regime: str = "unknown",
        _mode: Optional[str] = None,
        _holding_days: Optional[List[int]] = None,
    ) -> Optional[BacktestSignal]:
        """Generate signal from historical data using the same scoring functions as the live screener.

        Delivery % is always None in backtesting (no historical NSE data), so the raw
        confidence sum peaks at _BACKTEST_MAX_SCORE (92) instead of 100. We normalise
        to 0-100 so the threshold comparison is on the same scale as the live screener.

        _mode/_holding_days: override self.mode/self.holding_days without mutation (thread-safe).
        """
        assert df.index[-1].date() <= signal_date, (
            f"Look-ahead bias: df ends at {df.index[-1].date()}, signal_date={signal_date}"
        )

        mode = _mode if _mode is not None else self.mode
        holding_days = _holding_days if _holding_days is not None else self.holding_days

        if mode == "auto":
            return self._generate_best_tier_signal(symbol, signal_date, latest, prev, df, market_regime)

        primary_hd = max(holding_days)
        tier = holding_tier(primary_hd)

        prev_close = float(prev['Close'])
        current_price = float(latest['Close'])
        price_change = ((current_price - prev_close) / prev_close * 100) if prev_close > 0 else 0

        # Guard: skip rows with missing OHLCV
        vol_raw = latest.get('Volume')
        if vol_raw is None or pd.isna(vol_raw):
            return None

        # Build a minimal Stock object so live scoring functions can be reused directly
        avg_vol_raw = df['Volume'].rolling(20).mean().iloc[-1] if len(df) >= 20 else None
        vol_spike_raw = latest.get('Volume_Spike')
        stock = Stock(
            symbol=symbol,
            company_name=symbol,
            current_price=current_price,
            previous_close=prev_close,
            open_price=float(latest['Open']),
            day_high=float(latest['High']),
            day_low=float(latest['Low']),
            change=current_price - prev_close,
            change_percent=price_change,
            volume=int(vol_raw),
            avg_volume_20d=int(avg_vol_raw) if avg_vol_raw is not None and not pd.isna(avg_vol_raw) else None,
            volume_spike=float(vol_spike_raw) if vol_spike_raw is not None and not pd.isna(vol_spike_raw) else None,
        )

        support, resistance = indicators.calculate_swing_support_resistance(df)

        rsi_period = 14 if tier == "short" else (21 if tier == "medium" else 28)
        close = df['Close']
        period_rsi = calculate_period_rsi(close, rsi_period) if len(close) >= rsi_period + 5 else None

        if mode == "swing":
            from src.core.scoring_swing import (
                calculate_swing_volume_score,
                calculate_swing_momentum_score,
                calculate_swing_technical_score,
                calculate_swing_pattern_score,
            )
            volume_score = calculate_swing_volume_score(stock, latest, df, delivery_pct=None).total
            momentum_score = calculate_swing_momentum_score(stock, latest, df).total
            technical_score = calculate_swing_technical_score(latest, support, resistance, period_rsi, df=df).total
            pattern_score, _close_pos, _pattern = calculate_swing_pattern_score(
                stock, latest, support, resistance, df=df
            )
            raw_confidence = volume_score + momentum_score + technical_score + pattern_score
            # No normalisation — swing max = 100 even without delivery
            confidence = min(raw_confidence, 100)
        elif mode == "long":
            from src.core.scoring_long import (
                calculate_long_volume_score,
                calculate_long_momentum_score,
                calculate_long_technical_score,
            )
            volume_score = calculate_long_volume_score(stock, latest, df, delivery_trend_score=None).total
            momentum_score = calculate_long_momentum_score(stock, latest, df, period_rsi).total
            technical_score = calculate_long_technical_score(latest, df).total
            pattern_score = 0
            raw_confidence = volume_score + momentum_score + technical_score
            # Normalize to 0-100: fundamentals unavailable in backtest, max = V+M+T = 70
            confidence = min(round(raw_confidence * 100 / _LONG_BACKTEST_MAX_SCORE), 100) if _LONG_BACKTEST_MAX_SCORE > 0 else 0
        else:
            # === 1. Volume (spike + accumulation; delivery always 0 in backtest) ===
            vol_spike_score = calculate_volume_spike_score(stock, latest)
            accum_score = calculate_volume_accumulation_score(df, tier)
            delivery_score, _ = calculate_delivery_score(None, symbol)
            volume_score = min(vol_spike_score + accum_score + delivery_score, config.VOLUME_WEIGHT)

            # === 2. Momentum (ATR-normalised, same as live screener) ===
            momentum_score = calculate_momentum_score(stock, latest, df, tier).total

            # === 3. Technical (RSI, MACD, BB, S/R, VWAP, ADX gate) ===
            technical_score = calculate_technical_score(latest, support, resistance, tier, period_rsi, df=df, regime=market_regime).total

            # === 4. Pattern (close position + trend alignment + candlestick bonus) ===
            pattern_score, _close_pos, _pattern = calculate_pattern_score(
                stock, latest, support, resistance, df=df, tier=tier
            )

            raw_confidence = volume_score + momentum_score + technical_score + pattern_score

            # Normalise to 0-100 so threshold comparison matches live screener scale
            confidence = min(round(raw_confidence * 100 / _BACKTEST_MAX_SCORE), 100)

        if confidence < self.min_confidence:
            return None

        # Calculate risk metrics — scale market cap to signal date using price ratio
        # (shares outstanding changes slowly; price ratio captures most of the mcap change)
        current_mcap = self._market_caps.get(symbol)
        current_px = self._current_prices.get(symbol)
        historical_px = float(df["Close"].iloc[-1]) if not df.empty else None
        if current_mcap and current_px and historical_px and current_px > 0:
            mcap_cat = _mcap_category(current_mcap * (historical_px / current_px))
        else:
            mcap_cat = _mcap_category(current_mcap)

        if mode == "long":
            from src.core.scoring_long import long_large_cap_gate
            if long_large_cap_gate(confidence, mcap_cat):
                return None

        _sl_large = config.MAX_STOP_LOSS_LARGE_CAP_LONG if tier == "long" else config.MAX_STOP_LOSS_LARGE_CAP
        _sl_midsmall = config.MAX_STOP_LOSS_MIDSMALL_CAP_LONG if tier == "long" else config.MAX_STOP_LOSS_MIDSMALL_CAP
        risk_metrics = indicators.get_dynamic_target(
            historical_df=df,
            holding_days=primary_hd,
            atr_period=config.RSI_PERIOD,
            multiplier_per_day=config.ATR_TARGET_MULTIPLIER,
            max_target_large_cap=config.MAX_TARGET_LARGE_CAP,
            max_target_midsmall_cap=config.MAX_TARGET_MIDSMALL_CAP,
            atr_stop_loss_multiplier=config.ATR_STOP_LOSS_MULTIPLIER,
            max_stop_loss_large_cap=_sl_large,
            max_stop_loss_midsmall_cap=_sl_midsmall,
            market_cap_category=mcap_cat,
            support_level=round(float(support), 2) if support else None,
        )
        if risk_metrics is None:
            return None

        entry = current_price
        raw_target = risk_metrics.get('target_price')
        raw_sl = risk_metrics.get('stop_loss_price')
        target = float(raw_target) if raw_target is not None and pd.notna(raw_target) else entry * 1.04
        stop_loss = float(raw_sl) if raw_sl is not None and pd.notna(raw_sl) else entry * 0.98

        _adx_raw = latest.get('ADX')
        adx_at_signal = round(float(_adx_raw), 1) if _adx_raw is not None and not pd.isna(_adx_raw) else None
        _atr_raw = latest.get('ATR')
        atr_pct_at_signal = round(float(_atr_raw) / entry * 100, 3) if _atr_raw is not None and not pd.isna(_atr_raw) and entry > 0 else None

        # ADX floor for swing — mirrors screener gate (weak trend → skip entry)
        if mode == "swing" and (adx_at_signal is None or adx_at_signal < config.SWING_ADX_FLOOR):
            return None

        return BacktestSignal(
            id=str(uuid.uuid4()),
            run_id="",
            symbol=symbol,
            signal_date=signal_date,
            holding_days=primary_hd,
            confidence_score=confidence,
            volume_score=volume_score,
            technical_score=technical_score,
            momentum_score=momentum_score,
            pattern_score=pattern_score,
            market_regime=market_regime,
            market_cap_category=mcap_cat,
            entry_price=entry,
            target_price=target,
            stop_loss=stop_loss,
            adx_at_signal=adx_at_signal,
            atr_pct_at_signal=atr_pct_at_signal,
        )
    
    def _generate_best_tier_signal(
        self,
        symbol: str,
        signal_date: date,
        latest: pd.Series,
        prev: pd.Series,
        df: pd.DataFrame,
        market_regime: str = "unknown",
    ) -> Optional[BacktestSignal]:
        """Auto mode: score each tier independently, return highest-confidence signal."""
        _AUTO_TIERS = [1, 3, 5, 7, 10, 15, 20, 25, 30]
        _TIER_MODE = {
            1: "btst", 3: "btst", 5: "btst",
            7: "swing", 10: "swing", 15: "swing",
            20: "long", 25: "long", 30: "long",
        }
        best: Optional[BacktestSignal] = None
        for hd in _AUTO_TIERS:
            sig = self._generate_signal_from_data(
                symbol, signal_date, latest, prev, df, market_regime,
                _mode=_TIER_MODE[hd],
                _holding_days=[hd],
            )
            if sig is not None and (best is None or sig.confidence_score > best.confidence_score):
                best = sig
        return best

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
            stop_loss=signal.stop_loss,
            adx_at_signal=signal.adx_at_signal,
            atr_pct_at_signal=signal.atr_pct_at_signal,
        )
    
    def _resolve_outcomes(
        self,
        progress: Progress,
        task_id: int
    ) -> None:
        """
        Simulate daily exit decisions for each signal.
        Checks 6 exit conditions in priority order.
        Max hold = signal.holding_days (capped at 30).
        """
        # Get Nifty data for reversal checks
        nifty_data = None
        if isinstance(self.all_data.columns, pd.MultiIndex) and NIFTY_TICKER in self.all_data.columns:
            nifty_data = self.all_data[NIFTY_TICKER]
        
        for i, signal in enumerate(self.all_signals):
            self._simulate_position(signal, nifty_data)
            progress.update(task_id, completed=i + 1)
    
    @staticmethod
    def _round_trip_cost_pct(trade_value: float) -> float:
        """Net cost % for one round-trip trade (buy + sell) at given ₹ trade value."""
        brokerage = max(trade_value * config.BROKERAGE_PCT, config.BROKERAGE_MIN_RS)
        stt = trade_value * config.STT_PCT
        slippage = trade_value * config.SLIPPAGE_PCT * 2
        return ((brokerage * 2 + stt + slippage) / trade_value) * 100

    def _simulate_position(
        self,
        signal: BacktestSignal,
        nifty_data: Optional[pd.DataFrame]
    ) -> None:
        """Simulate daily position management with 6 exit conditions."""
        import logging
        logger = logging.getLogger(__name__)
        
        entry_price = signal.entry_price
        _cost_pct = self._round_trip_cost_pct(config.BACKTEST_ASSUMED_TRADE_VALUE)
        # Use signal's own stop_loss (R:R-calibrated) as the hard stop.
        # Fallback to global config only if signal SL is missing/invalid.
        signal_sl = signal.stop_loss
        if signal_sl and signal_sl < entry_price:
            hard_stop = signal_sl
        else:
            hard_stop = entry_price * (1 - config.MAX_STOP_LOSS_LARGE_CAP / 100)
        first_target = signal.target_price if signal.target_price and signal.target_price > entry_price else entry_price * 1.04
        second_target = entry_price * (1 + (first_target / entry_price - 1) * 2)   # 2× the first target move
        # Time stop = signal's intended holding period (BTST=1d, swing=5d, long=20d+).
        # Capped at 30 days absolute max.
        max_hold_days = min(signal.holding_days, 30)
        # Breathing period: only for swing/long (holding_days > 5).
        # BTST signals use their SL from day 1 — breathing would override R:R fix.
        use_breathing = signal.holding_days > 5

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
            if symbol_data is None or symbol_data.dropna(subset=['Close']).empty:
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
            signal.actual_return_pct = -_cost_pct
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
            # Breathing period scales with holding period:
            #   long (>15d): 10 days — 30d holds need more time to breathe
            #   swing/short (<=15d): 5 days
            # Scale breathing to half the holding period: 20d→10d, 25d→12d, 30d→15d
            breathing_days = signal.holding_days // 2 if signal.holding_days > 15 else config.BACKTEST_MIN_HOLD_DAYS
            _sl_cap = config.MAX_STOP_LOSS_LARGE_CAP_LONG if signal.holding_days > 15 else config.MAX_STOP_LOSS_LARGE_CAP
            if use_breathing and i < breathing_days:
                breathing_sl = entry_price * (1 - (_sl_cap * 1.5) / 100)
                if day_low <= breathing_sl:
                    actual_exit = min(day_open, breathing_sl) if day_open < breathing_sl else breathing_sl
                    signal.outcome = "loss"
                    signal.exit_price = actual_exit
                    signal.exit_date = day.date()
                    signal.actual_return_pct = ((actual_exit - entry_price) / entry_price) * 100 - _cost_pct
                    signal.days_to_exit = i + 1
                    return
                do_sl_check = False
            else:
                do_sl_check = True

            if do_sl_check:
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
                    signal.actual_return_pct = ((actual_exit - entry_price) / entry_price) * 100 - _cost_pct
                    signal.outcome = "loss" if signal.actual_return_pct < 0 else "win"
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
                    signal.exit_price = day_close
                    signal.exit_date = day.date()
                    signal.actual_return_pct = ((day_close - entry_price) / entry_price) * 100 - _cost_pct
                    signal.outcome = "win" if signal.actual_return_pct > 0 else "loss"
                    signal.days_to_exit = i + 1
                    return

            # === EXIT CONDITION 6: Time stop — 30 days elapsed ===
            if i == len(future_dates) - 1:
                signal.exit_price = day_close
                signal.exit_date = day.date()
                signal.actual_return_pct = ((day_close - entry_price) / entry_price) * 100 - _cost_pct
                signal.outcome = "win" if signal.actual_return_pct > 0 else "loss"
                signal.days_to_exit = i + 1
                return
        
        # Fallback
        signal.outcome = "expired"
        signal.actual_return_pct = -_cost_pct
    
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
        if run.avg_return_pct is not None and run.avg_loss_pct not in (None, 0):
            run.risk_reward_ratio = abs(run.avg_return_pct / run.avg_loss_pct)
        
        # Find best holding period by win rate
        run.best_holding_days = self._find_best_holding_days()

        # Calculate exit timing stats
        self._calculate_exit_timing_stats(run, wins, losses)

        # Benchmark comparison vs Nifty
        all_returns = [s.actual_return_pct for s in self.all_signals if s.actual_return_pct is not None]
        self._compute_benchmark_metrics(run, all_returns)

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
    
    def _compute_benchmark_metrics(self, run: BacktestRun, all_returns: list) -> None:
        """Compute Nifty buy-and-hold return, per-trade alpha, and annualized Sharpe."""
        from statistics import stdev
        try:
            if not (isinstance(self.all_data.columns, pd.MultiIndex) and NIFTY_TICKER in self.all_data.columns):
                return
            nifty_df = self.all_data[NIFTY_TICKER].dropna(subset=["Close"])
            period_days = self._period_to_days(self.period)
            nifty_slice = nifty_df.iloc[-period_days:]
            if len(nifty_slice) < 2:
                return
            start_price = float(nifty_slice["Close"].iloc[0])
            end_price = float(nifty_slice["Close"].iloc[-1])
            run.nifty_return_pct = (end_price - start_price) / start_price * 100

            if all_returns and run.nifty_return_pct is not None:
                mean_return = mean(all_returns)
                avg_hold = mean([s.holding_days for s in self.all_signals if s.actual_return_pct is not None])
                # Per-trade alpha: excess return vs holding Nifty for the same number of days
                nifty_per_trade = run.nifty_return_pct * (avg_hold / period_days)
                run.alpha_pct = mean_return - nifty_per_trade

            if len(all_returns) >= 2:
                avg_hold = mean([s.holding_days for s in self.all_signals if s.actual_return_pct is not None])
                s = stdev(all_returns)
                if s > 0:
                    run.sharpe_ratio = round((mean(all_returns) / s) * (252 / avg_hold) ** 0.5, 2)
        except Exception:
            pass  # benchmark metrics are non-critical; don't fail the run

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