"""BTST Stock Screener - Signal generation engine."""

import logging
from typing import List, Dict, Optional
from datetime import datetime, timedelta
import pandas as pd

from src.core.models import Stock, BTSTSignal
from src.data.client import StockClient
from src.data import DeliveryFetcher
from src.analysis.market_regime import RegimeDetector
from src.core import indicators
from src.core.indicators import calculate_close_position
import config

logger = logging.getLogger(__name__)


class BTSTScreener:
    """Stock screening engine with variable holding periods."""
    
    def __init__(self, holding_days: int = None, period: str = "15d"):
        self.client = StockClient()
        self.holding_days = holding_days or config.DEFAULT_HOLDING_PERIOD
        self.period = period
        self.delivery_fetcher = DeliveryFetcher()
        self.regime_detector = RegimeDetector()
        # Track symbols where delivery % was unavailable (for CLI warnings)
        self.delivery_unavailable_symbols: list[str] = []
        # Store current market regime
        self.current_regime: dict = None
    
    def set_holding_period(self, days: int):
        """Set the target holding period in days."""
        self.holding_days = max(1, min(days, 30))  # Limit to 1-30 days
    
    def scan_stock(self, symbol: str, holding_days: int = None) -> Optional[BTSTSignal]:
        """Scan a single stock and generate trading signal.
        
        Always fetches 3mo of data for accurate indicator calculation
        (RSI needs 14+ candles with Wilder's smoothing warmup).
        """
        if holding_days:
            self.set_holding_period(holding_days)
        
        # Fetch stock data
        stock = self.client.fetch_stock(symbol)
        if not stock:
            return None
        
        # Always fetch 3mo for accurate indicators — "15d" is too short for RSI warmup
        history = self.client.fetch_history(symbol, period="3mo")
        if history.empty:
            return None
        
        # Fetch delivery %
        delivery_pct = self.delivery_fetcher.get_delivery_percent(symbol)
        
        # Generate signal using the fetched history (no re-fetching)
        return self._generate_signal_from_df(stock, history, self.holding_days, delivery_pct)
    
    def calculate_signal_from_df(
        self,
        symbol: str,
        df: pd.DataFrame,
        holding_days: int = 1,
        stock: Stock = None,
        force_fresh: bool = False
    ) -> Optional[BTSTSignal]:
        """Generate signal from a pre-fetched DataFrame.
        
        This is the preferred entry point when the caller already has OHLCV data.
        Avoids duplicate data fetches.
        
        Args:
            symbol: Stock symbol
            df: Pre-fetched OHLCV DataFrame
            holding_days: Target holding period
            stock: Pre-fetched Stock object (fetched if None)
            force_fresh: Force fresh stock info fetch
        
        Returns:
            BTSTSignal or None
        """
        if df is None or df.empty:
            return None
        
        # Fetch stock info if not provided
        if stock is None:
            stock = self.client.fetch_stock(symbol, force_fresh=force_fresh)
            if not stock:
                return None
        
        # Fetch delivery %
        delivery_pct = self.delivery_fetcher.get_delivery_percent(symbol)
        
        # Generate signal using the provided df (no independent fetch)
        return self._generate_signal_from_df(stock, df, holding_days, delivery_pct)
    
    def _generate_signal_from_df(
        self,
        stock: Stock,
        history_df: pd.DataFrame,
        holding_days: int = 1,
        delivery_pct: Optional[float] = None
    ) -> BTSTSignal:
        """Generate trading signal from a single DataFrame.
        
        All indicator calculations and scoring use this ONE DataFrame.
        No internal fetch calls.
        """
        # Calculate all indicators on the provided df
        df = indicators.calculate_all_indicators(history_df)

        # Get latest values
        latest = df.iloc[-1]

        # Calculate support/resistance
        support, resistance = indicators.calculate_support_resistance(df)

        confidence = 0
        reasoning = []

        # 1. Volume Analysis (0-VOLUME_WEIGHT points, split: spike 15 + delivery 15)
        # Use last completed candle for volume — if the most recent candle has
        # abnormally low volume (< 30% of 20-day avg) it's likely a partial/intraday
        # candle. Fall back to the previous completed candle in that case.
        avg_vol = df['Volume'].rolling(20).mean().iloc[-1]
        if latest['Volume'] < avg_vol * 0.3 and len(df) > 1:
            volume_row = df.iloc[-2]
        else:
            volume_row = latest
        volume_spike_score = self._calculate_volume_spike_score(stock, volume_row)
        delivery_score, delivery_available = self._calculate_delivery_score(delivery_pct, stock.symbol)
        volume_score = volume_spike_score + delivery_score
        confidence += volume_score
        
        # 2. Price Momentum (0-MOMENTUM_WEIGHT points)
        momentum_score = self._calculate_momentum_score(stock, latest)
        confidence += momentum_score
        
        # 3. Technical Indicators (0-TECHNICAL_WEIGHT points)
        technical_score = self._calculate_technical_score(latest, support, resistance)
        confidence += technical_score
        
        # 4. Pattern/Setup Score (0-PATTERN_WEIGHT points)
        # Use the SAME df for close position — no re-fetch
        pattern_score, close_pos = self._calculate_pattern_score(stock, latest, support, resistance, df=df)
        confidence += pattern_score
        
        # Determine signal type
        signal_type = self._determine_signal_type(confidence, stock)
        
        # Calculate risk metrics using the SAME df — no re-fetch
        risk_metrics = indicators.get_dynamic_target(
            historical_df=df,
            holding_days=holding_days,
            atr_period=config.RSI_PERIOD,
            multiplier_per_day=config.ATR_TARGET_MULTIPLIER,
            max_target_large_cap=config.MAX_TARGET_LARGE_CAP,
            max_target_midsmall_cap=config.MAX_TARGET_MIDSMALL_CAP,
            atr_stop_loss_multiplier=config.ATR_STOP_LOSS_MULTIPLIER,
            max_stop_loss_large_cap=config.MAX_STOP_LOSS_LARGE_CAP,
            max_stop_loss_midsmall_cap=config.MAX_STOP_LOSS_MIDSMALL_CAP,
        )
        
        entry = risk_metrics["entry"] or stock.current_price
        stop_loss = risk_metrics["stop_loss_price"] or entry * 0.98
        target = risk_metrics["target_price"] or entry * 1.04
        risk_reward = risk_metrics["risk_reward"]
        
        # Calculate expected exit date
        expected_exit = datetime.now() + timedelta(days=holding_days)
        
        # Get RSI value
        rsi_value = latest.get('RSI')
        
        # Add reasoning based on holding period and ATR
        if holding_days == 1:
            reasoning.append("BTST: Quick momentum play")
        elif holding_days <= 5:
            reasoning.append(f"Short-term swing: {holding_days} days")
        else:
            reasoning.append(f"Medium-term hold: {holding_days} days")
        
        if risk_metrics["atr"] > 0:
            reasoning.append(f"ATR: ₹{risk_metrics['atr']:.2f} (daily move: {risk_metrics['daily_move_pct']:.1f}%)")
            reasoning.append(f"Target: {risk_metrics['target_pct']:.1f}% | SL: {risk_metrics['stop_loss_pct']:.1f}%")
        
        return BTSTSignal(
            symbol=stock.symbol,
            signal_type=signal_type,
            confidence=min(confidence, 100),
            volume_score=volume_score,
            momentum_score=momentum_score,
            technical_score=technical_score,
            pattern_score=pattern_score,
            reasoning=reasoning,
            current_price=stock.current_price,
            suggested_entry=entry,
            suggested_stop_loss=stop_loss,
            suggested_target=target,
            risk_reward_ratio=risk_reward,
            rsi=rsi_value,
            holding_period_days=holding_days,
            expected_exit_date=expected_exit,
            delivery_percent=delivery_pct,
            delivery_score=delivery_score,
            delivery_available=delivery_available,
            close_position=close_pos
        )
    
    # Legacy wrapper — kept for backward compatibility with _generate_signal calls
    def _generate_signal(
        self,
        stock: Stock,
        indicators_data: pd.Series,
        support: float,
        resistance: float,
        holding_days: int = 1,
        delivery_pct: Optional[float] = None
    ) -> BTSTSignal:
        """Legacy signal generation — delegates to _generate_signal_from_df via scan_stock.
        
        This method is no longer the primary path. Use _generate_signal_from_df instead.
        Kept only for any external callers.
        """
        # Fetch history once for pattern/ATR calculations
        history = self.client.fetch_history(stock.symbol, period=self.period)
        if history.empty:
            # Fallback: create minimal signal
            return BTSTSignal(
                symbol=stock.symbol, signal_type="HOLD", confidence=0,
                volume_score=0, momentum_score=0, technical_score=0, pattern_score=0,
                reasoning=["Insufficient data"], current_price=stock.current_price,
                suggested_entry=stock.current_price, suggested_stop_loss=stock.current_price * 0.98,
                suggested_target=stock.current_price * 1.04, risk_reward_ratio=0,
                holding_period_days=holding_days, expected_exit_date=datetime.now() + timedelta(days=holding_days),
            )
        return self._generate_signal_from_df(stock, history, holding_days, delivery_pct)
    
    def _calculate_volume_spike_score(self, stock: Stock, indicators_data: pd.Series) -> int:
        """Calculate volume spike sub-score (0-15 pts, half of VOLUME_WEIGHT)."""
        max_pts = config.VOLUME_WEIGHT // 2  # 15 pts
        score = 0
        # Prefer OHLCV-derived spike (from completed candle) over ticker.info volume
        # which may reflect a partial intraday candle
        volume_spike = indicators_data.get('Volume_Spike') or stock.volume_spike or 1
        
        if volume_spike > 3.0:
            score = max_pts
        elif volume_spike > 2.5:
            score = int(max_pts * 0.8)
        elif volume_spike > 2.0:
            score = int(max_pts * 0.6)
        elif volume_spike > 1.5:
            score = int(max_pts * 0.4)
        elif volume_spike > 1.0:
            score = int(max_pts * 0.2)
        
        return min(score, max_pts)
    
    def _calculate_delivery_score(self, delivery_pct: Optional[float], symbol: str) -> tuple[int, bool]:
        """Calculate delivery % sub-score (0-15 pts, half of VOLUME_WEIGHT).
        
        Returns:
            Tuple of (score, delivery_available)
        """
        max_pts = config.VOLUME_WEIGHT // 2  # 15 pts
        
        if delivery_pct is None:
            # Track unavailable symbols for CLI warning
            clean = symbol.replace('.NS', '').replace('.BO', '')
            if clean not in self.delivery_unavailable_symbols:
                self.delivery_unavailable_symbols.append(clean)
            return 0, False
        
        if delivery_pct >= config.DELIVERY_HIGH_THRESHOLD:
            return max_pts, True
        elif delivery_pct >= config.DELIVERY_MID_THRESHOLD:
            return 10, True
        elif delivery_pct >= config.DELIVERY_LOW_THRESHOLD:
            return 5, True
        else:
            return 0, True
    
    def _calculate_momentum_score(self, stock: Stock, indicators_data: pd.Series) -> int:
        """Calculate momentum-based score (0-MOMENTUM_WEIGHT)."""
        score = 0
        change_percent = stock.change_percent
        
        # Scale momentum score based on MOMENTUM_WEIGHT
        # Ideal BTST momentum: +2% to +5%
        if 2 <= change_percent <= 5:
            score = config.MOMENTUM_WEIGHT
        elif 1.5 <= change_percent < 2:
            score = int(config.MOMENTUM_WEIGHT * 0.8)
        elif 1 <= change_percent < 1.5:
            score = int(config.MOMENTUM_WEIGHT * 0.6)
        elif 0.5 <= change_percent < 1:
            score = int(config.MOMENTUM_WEIGHT * 0.4)
        elif 0 <= change_percent < 0.5:
            score = int(config.MOMENTUM_WEIGHT * 0.2)
        # Negative momentum gets lower score
        elif -1 <= change_percent < 0:
            score = int(config.MOMENTUM_WEIGHT * 0.08)
        else:
            score = 0
        
        # Bonus for momentum indicator alignment
        momentum = indicators_data.get('Momentum')
        if momentum and momentum > 2:
            score += int(config.MOMENTUM_WEIGHT * 0.2)
        
        return min(score, config.MOMENTUM_WEIGHT)
    
    def _calculate_technical_score(
        self,
        indicators_data: pd.Series,
        support: float,
        resistance: float
    ) -> int:
        """Calculate technical indicator score (0-TECHNICAL_WEIGHT)."""
        score = 0
        current_price = indicators_data['Close']
        
        # RSI analysis - scale based on TECHNICAL_WEIGHT
        rsi = indicators_data.get('RSI')
        if rsi:
            if 45 <= rsi <= 55:  # Neutral zone - room to move
                score += int(config.TECHNICAL_WEIGHT * 0.6)
            elif 40 <= rsi <= 60:
                score += int(config.TECHNICAL_WEIGHT * 0.4)
            elif rsi > 70:  # Overbought
                score -= int(config.TECHNICAL_WEIGHT * 0.2)
            elif rsi < 30:  # Oversold - potential bounce
                score += int(config.TECHNICAL_WEIGHT * 0.2)
        
        # MACD analysis
        macd = indicators_data.get('MACD')
        macd_signal = indicators_data.get('MACD_Signal')
        if macd and macd_signal:
            if macd > macd_signal:  # Bullish
                score += int(config.TECHNICAL_WEIGHT * 0.4)
            else:
                score += int(config.TECHNICAL_WEIGHT * 0.08)
        
        # Support/Resistance proximity
        if support > 0:
            support_distance = abs(current_price - support) / support
            if support_distance < 0.02:  # Near support
                score += int(config.TECHNICAL_WEIGHT * 0.4)
            elif support_distance < 0.05:
                score += int(config.TECHNICAL_WEIGHT * 0.2)
        
        if resistance > 0:
            resistance_distance = abs(resistance - current_price) / current_price
            if resistance_distance < 0.02:  # Near resistance - caution
                score -= int(config.TECHNICAL_WEIGHT * 0.2)
        
        # Bollinger Bands
        bb_upper = indicators_data.get('BB_Upper')
        bb_lower = indicators_data.get('BB_Lower')
        if bb_upper and bb_lower:
            bb_range = bb_upper - bb_lower
            if bb_range > 0:
                position = (current_price - bb_lower) / bb_range
                if 0.3 <= position <= 0.7:  # Middle zone
                    score += int(config.TECHNICAL_WEIGHT * 0.2)
        
        return max(0, min(score, config.TECHNICAL_WEIGHT))
    
    def _calculate_pattern_score(
        self,
        stock: Stock,
        indicators_data: pd.Series,
        support: float,
        resistance: float,
        df: pd.DataFrame = None
    ) -> tuple[int, float]:
        """Calculate pattern/setup score (0-PATTERN_WEIGHT = 20 pts).
        
        Split: 12 pts close position + 8 pts trend alignment.
        
        Returns:
            Tuple of (score, close_position_value)
        """
        current_price = stock.current_price
        
        # --- Close position scoring (12 pts of 20) ---
        # Use indicators.calculate_close_position if df available, else fallback to stock data
        if df is not None and not df.empty:
            close_pos = calculate_close_position(df)
        else:
            day_range = stock.day_high - stock.day_low
            if day_range > 0:
                close_pos = (current_price - stock.day_low) / day_range
            else:
                close_pos = 0.5
        
        if close_pos >= 0.8:
            close_score = 12   # Closed near high — strong BTST
        elif close_pos >= 0.6:
            close_score = 8    # Closed in upper range
        elif close_pos >= 0.4:
            close_score = 4    # Closed at midpoint
        else:
            close_score = 0    # Closed near low — avoid
        
        # --- Trend alignment scoring (8 pts of 20) ---
        trend_score = 0
        sma_20 = indicators_data.get('SMA_20')
        ema_20 = indicators_data.get('EMA_20')
        if sma_20 and current_price > sma_20:
            trend_score += 4
        if ema_20 and current_price > ema_20:
            trend_score += 4
        
        total = close_score + trend_score
        return min(total, config.PATTERN_WEIGHT), close_pos
    
    def _determine_signal_type(self, confidence: int, stock: Stock) -> str:
        """Determine signal type based on confidence and regime-adjusted threshold."""
        regime_name = self.get_market_regime().get("regime", "unknown")
        if regime_name in ["bear", "unknown"]:
            effective_threshold = config.MIN_CONFIDENCE_THRESHOLD + config.REGIME_BEAR_ADJUSTMENT
        elif regime_name == "sideways":
            effective_threshold = config.MIN_CONFIDENCE_THRESHOLD + config.REGIME_SIDEWAYS_ADJUSTMENT
        else:
            effective_threshold = config.MIN_CONFIDENCE_THRESHOLD

        if confidence >= effective_threshold:
            return "BUY"
        elif stock.change_percent < -2:
            return "AVOID"
        else:
            return "HOLD"
    
    def get_market_regime(self) -> dict:
        """Get current market regime with caching."""
        if self.current_regime is None:
            self.current_regime = self.regime_detector.get_regime()
        return self.current_regime
    
    def scan_watchlist(self, symbols: Optional[List[str]] = None) -> List[BTSTSignal]:
        """Scan watchlist and return all signals."""
        if symbols is None:
            symbols = self.client.get_default_watchlist()
        
        # Get market regime at start of scan
        regime = self.get_market_regime()
        
        signals = []
        for symbol in symbols:
            signal = self.scan_stock(symbol)
            if signal:
                # Attach regime to each signal
                signal.market_regime = regime
                signals.append(signal)
        
        # Sort by confidence (highest first)
        signals.sort(key=lambda x: x.confidence, reverse=True)
        
        return signals
    
    def get_buy_candidates(
        self,
        symbols: Optional[List[str]] = None,
        min_confidence: Optional[int] = None
    ) -> List[BTSTSignal]:
        """Get only BUY candidates above threshold."""
        if min_confidence is None:
            min_confidence = config.MIN_CONFIDENCE_THRESHOLD
        
        # Get regime and apply adjustment to effective threshold
        # Filter both bear and unknown regimes (insufficient data)
        regime = self.get_market_regime()
        regime_name = regime.get("regime", "unknown")
        
        if regime_name in ["bear", "unknown"]:
            effective_threshold = min_confidence + config.REGIME_BEAR_ADJUSTMENT
        elif regime_name == "sideways":
            effective_threshold = min_confidence + config.REGIME_SIDEWAYS_ADJUSTMENT
        else:  # bull
            effective_threshold = min_confidence
        
        signals = self.scan_watchlist(symbols)
        return [s for s in signals if s.signal_type == "BUY" and s.confidence >= effective_threshold]
    
    def analyze_stock(self, symbol: str, force_fresh: bool = False) -> Dict:
        """Deep analysis of a single stock.
        
        Fetches data ONCE and uses the same DataFrame for both
        display indicators and signal generation.
        """
        stock = self.client.fetch_stock(symbol, force_fresh=force_fresh)
        history = self.client.fetch_history(symbol, period="3mo", force_fresh=force_fresh)
        
        if not stock or history.empty:
            return {"error": f"Could not fetch data for {symbol}"}
        
        df = indicators.calculate_all_indicators(history)
        support, resistance = indicators.calculate_support_resistance(df)
        
        # Calculate additional metrics
        avg_volume = df['Volume'].mean()
        avg_close = df['Close'].mean()
        volatility = df['Close'].pct_change().std() * 100
        
        # Generate signal using the SAME history df — no independent fetch
        signal = self.calculate_signal_from_df(
            symbol=symbol,
            df=history,
            holding_days=self.holding_days,
            stock=stock,
            force_fresh=force_fresh
        )
        
        return {
            "stock": stock,
            "support": support,
            "resistance": resistance,
            "avg_volume": avg_volume,
            "avg_price": avg_close,
            "volatility": volatility,
            "indicators": df.iloc[-1].to_dict(),
            "signal": signal
        }