"""Technical indicators for BTST analysis."""

import logging
import pandas as pd
import numpy as np
from typing import Optional

logger = logging.getLogger(__name__)


def calculate_rsi(prices: pd.Series, period: int = 14, debug: bool = False, debug_symbol: str = None) -> pd.Series:
    """Calculate Relative Strength Index (RSI) using Wilder's smoothing."""
    # Debug: log what was received
    if debug_symbol:
        logger.info(f"calculate_rsi() received {len(prices)} candles")
        logger.info(f"Last candle date: {prices.index[-1]}")
        logger.info(f"Last 3 closes: {prices.tail(3).tolist()}")
    
    delta = prices.diff()
    
    # Separate gains and losses
    gain = delta.where(delta > 0, 0)
    loss = -delta.where(delta < 0, 0)
    
    # Wilder's smoothing: EMA with alpha = 1/period
    avg_gain = gain.ewm(alpha=1/period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1/period, adjust=False).mean()
    
    # Debug output
    if debug and debug_symbol:
        logger.info(f"RSI Debug for {debug_symbol}:")
        logger.info(f"Last 5 closes:\n{prices.tail(5)}")
        logger.info(f"Data ends on: {prices.index[-1]}")
        logger.info(f"Total candles: {len(prices)}")
        logger.info(f"Wilder's smoothing used: alpha=1/{period}={1/period:.4f}")
    
    rs = avg_gain / avg_loss
    rsi = 100 - (100 / (1 + rs))
    
    return rsi


def debug_all_indicators(df: pd.DataFrame, symbol: str):
    """Print full debug info for all indicators"""
    
    logger.info(f"\n{'='*60}")
    logger.info(f"FULL INDICATOR DEBUG — {symbol}")
    logger.info(f"{'='*60}")
    
    # 1. Raw data
    logger.info(f"\nLast 10 candles:")
    logger.info(df[['Open','High','Low','Close','Volume']].tail(10).to_string())
    logger.info(f"\nData range: {df.index[0]} → {df.index[-1]}")
    logger.info(f"Total candles: {len(df)}")
    
    # 2. RSI step by step
    close = df['Close']
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1/14, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1/14, adjust=False).mean()
    rs = avg_gain / avg_loss
    rsi = 100 - (100 / (1 + rs))
    logger.info(f"\nRSI (14) last 5 values:")
    logger.info(rsi.tail(5).to_string())
    logger.info(f"Current RSI: {rsi.iloc[-1]:.2f}")
    
    # 3. MACD
    ema12 = close.ewm(span=12, adjust=False).mean()
    ema26 = close.ewm(span=26, adjust=False).mean()
    macd_line = ema12 - ema26
    signal_line = macd_line.ewm(span=9, adjust=False).mean()
    logger.info(f"\nMACD: {macd_line.iloc[-1]:.3f}")
    logger.info(f"Signal: {signal_line.iloc[-1]:.3f}")
    logger.info(f"Histogram: {(macd_line - signal_line).iloc[-1]:.3f}")
    
    # 4. Volume
    avg_vol = df['Volume'].tail(20).mean()
    current_vol = df['Volume'].iloc[-1]
    logger.info(f"\nVolume: {current_vol:,.0f}")
    logger.info(f"20-day avg volume: {avg_vol:,.0f}")
    logger.info(f"Volume spike ratio: {current_vol/avg_vol:.2f}x")
    
    # 5. Close position
    latest = df.iloc[-1]
    day_range = latest['High'] - latest['Low']
    close_pos = (latest['Close'] - latest['Low']) / day_range if day_range > 0 else 0.5
    logger.info(f"\nClose position: {close_pos:.3f}")
    logger.info(f"  High: {latest['High']}, Low: {latest['Low']}, Close: {latest['Close']}")
    
    # 6. ATR
    high = df['High']
    low = df['Low']
    prev_close = close.shift(1)
    tr = pd.concat([
        high - low,
        (high - prev_close).abs(),
        (low - prev_close).abs()
    ], axis=1).max(axis=1)
    atr = tr.ewm(alpha=1/14, adjust=False).mean()
    logger.info(f"\nATR (14): {atr.iloc[-1]:.2f}")
    logger.info(f"Daily move %: {(atr.iloc[-1]/close.iloc[-1]*100):.2f}%")
    
    # 7. EMA/SMA
    sma20 = close.rolling(20).mean().iloc[-1]
    ema20 = close.ewm(span=20, adjust=False).mean().iloc[-1]
    logger.info(f"\nSMA20: {sma20:.2f}")
    logger.info(f"EMA20: {ema20:.2f}")
    logger.info(f"Price vs SMA20: {'ABOVE' if close.iloc[-1] > sma20 else 'BELOW'}")
    logger.info(f"Price vs EMA20: {'ABOVE' if close.iloc[-1] > ema20 else 'BELOW'}")
    
    logger.info(f"\n{'='*60}")


def calculate_macd(
    prices: pd.Series,
    fast: int = 12,
    slow: int = 26,
    signal: int = 9
) -> tuple:
    """Calculate MACD (Moving Average Convergence Divergence).
    
    Returns:
        tuple: (macd_line, signal_line, histogram)
    """
    ema_fast = prices.ewm(span=fast).mean()
    ema_slow = prices.ewm(span=slow).mean()
    
    macd_line = ema_fast - ema_slow
    signal_line = macd_line.ewm(span=signal).mean()
    histogram = macd_line - signal_line
    
    return macd_line, signal_line, histogram


def calculate_sma(prices: pd.Series, period: int = 20) -> pd.Series:
    """Calculate Simple Moving Average."""
    return prices.rolling(window=period).mean()


def calculate_ema(prices: pd.Series, period: int = 20) -> pd.Series:
    """Calculate Exponential Moving Average."""
    return prices.ewm(span=period).mean()


def calculate_bollinger_bands(
    prices: pd.Series,
    period: int = 20,
    std_dev: int = 2
) -> tuple:
    """Calculate Bollinger Bands.
    
    Returns:
        tuple: (upper_band, middle_band, lower_band)
    """
    middle_band = calculate_sma(prices, period)
    std = prices.rolling(window=period).std()
    
    upper_band = middle_band + (std * std_dev)
    lower_band = middle_band - (std * std_dev)
    
    return upper_band, middle_band, lower_band


def calculate_volume_spike(volume: pd.Series, period: int = 20) -> pd.Series:
    """Calculate volume spike ratio."""
    avg_volume = volume.rolling(window=period).mean()
    return volume / avg_volume


def calculate_atr(high: pd.Series, low: pd.Series, close: pd.Series, period: int = 14) -> pd.Series:
    """Calculate Average True Range (ATR)."""
    high_low = high - low
    high_close = np.abs(high - close.shift())
    low_close = np.abs(low - close.shift())
    
    tr = pd.concat([high_low, high_close, low_close], axis=1).max(axis=1)
    atr = tr.rolling(window=period).mean()
    
    return atr


def calculate_adx(df: pd.DataFrame, period: int = 14) -> pd.Series:
    """Calculate Average Directional Index (ADX) using Wilder's smoothing.
    
    Measures trend strength regardless of direction.
    ADX > 25 indicates a strong trend; < 20 indicates weak/no trend.
    
    Args:
        df: DataFrame with 'High', 'Low', 'Close' columns
        period: Lookback period (default 14)
    
    Returns:
        pd.Series: ADX values
    """
    high = df['High']
    low = df['Low']
    close = df['Close']
    
    # True Range
    high_low = high - low
    high_close = np.abs(high - close.shift())
    low_close = np.abs(low - close.shift())
    tr = pd.concat([high_low, high_close, low_close], axis=1).max(axis=1)
    
    # Directional Movement
    up_move = high - high.shift()
    down_move = low.shift() - low
    
    plus_dm = pd.Series(np.where((up_move > down_move) & (up_move > 0), up_move, 0.0), index=df.index)
    minus_dm = pd.Series(np.where((down_move > up_move) & (down_move > 0), down_move, 0.0), index=df.index)
    
    # Wilder's smoothing (equivalent to EMA with alpha = 1/period)
    alpha = 1.0 / period
    
    atr_smooth = tr.ewm(alpha=alpha, adjust=False).mean()
    plus_dm_smooth = plus_dm.ewm(alpha=alpha, adjust=False).mean()
    minus_dm_smooth = minus_dm.ewm(alpha=alpha, adjust=False).mean()
    
    # Directional Indicators
    plus_di = 100 * (plus_dm_smooth / atr_smooth)
    minus_di = 100 * (minus_dm_smooth / atr_smooth)
    
    # Directional Index
    di_sum = plus_di + minus_di
    di_diff = np.abs(plus_di - minus_di)
    dx = 100 * (di_diff / di_sum.replace(0, np.nan))
    
    # ADX = Wilder's smoothed DX
    adx = dx.ewm(alpha=alpha, adjust=False).mean()
    
    return adx


def calculate_close_position(df: pd.DataFrame) -> float:
    """
    Measures where price closed within the day's range.
    Returns 0.0 to 1.0:
      1.0 = closed exactly at day high (strongest BTST signal)
      0.0 = closed exactly at day low (weakest)
      0.5 = closed at midpoint
    """
    latest = df.iloc[-1]
    day_range = latest['High'] - latest['Low']
    if day_range == 0:
        return 0.5
    return (latest['Close'] - latest['Low']) / day_range


def calculate_support_resistance(
    df: pd.DataFrame,
    window: int = 20
) -> tuple:
    """Calculate support and resistance levels.
    
    Returns:
        tuple: (support_level, resistance_level)
    """
    recent_highs = df['High'].rolling(window=window).max()
    recent_lows = df['Low'].rolling(window=window).min()
    
    resistance = recent_highs.iloc[-1]
    support = recent_lows.iloc[-1]
    
    return support, resistance


def calculate_momentum(prices: pd.Series, period: int = 10) -> pd.Series:
    """Calculate price momentum."""
    return prices.pct_change(periods=period) * 100


def calculate_volatility(prices: pd.Series, period: int = 20) -> pd.Series:
    """Calculate price volatility (standard deviation)."""
    return prices.pct_change().rolling(window=period).std() * 100


def is_near_support(
    current_price: float,
    support_level: float,
    tolerance: float = 0.02
) -> bool:
    """Check if price is near support level."""
    return abs(current_price - support_level) / support_level <= tolerance


def is_near_resistance(
    current_price: float,
    resistance_level: float,
    tolerance: float = 0.02
) -> bool:
    """Check if price is near resistance level."""
    return abs(current_price - resistance_level) / resistance_level <= tolerance


def get_rsi_signal(rsi_value: float) -> str:
    """Get RSI-based signal."""
    if rsi_value > 70:
        return "OVERBOUGHT"
    elif rsi_value < 30:
        return "OVERSOLD"
    elif 40 <= rsi_value <= 60:
        return "NEUTRAL"
    else:
        return "MILD_" + ("BULLISH" if rsi_value > 50 else "BEARISH")


def get_macd_signal(macd_line: float, signal_line: float) -> str:
    """Get MACD-based signal."""
    if macd_line > signal_line:
        return "BULLISH"
    else:
        return "BEARISH"


def get_dynamic_target(
    historical_df: pd.DataFrame,
    holding_days: int = 1,
    atr_period: int = 14,
    multiplier_per_day: float = 0.3,
    max_target_large_cap: float = 3.0,
    max_target_midsmall_cap: float = 5.0,
    market_cap_category: str = "large_cap",
    atr_stop_loss_multiplier: float = 1.5,
    max_stop_loss_large_cap: float = 3.0,
    max_stop_loss_midsmall_cap: float = 5.0,
) -> dict:
    """Calculate dynamic target and stop loss based on stock's own ATR.
    
    Uses ATR (Average True Range) — how much the stock actually moves per day historically.
    Both target and stop loss are stock-specific and data-driven, not fixed formulas.
    
    Args:
        historical_df: OHLCV DataFrame
        holding_days: Expected holding period
        atr_period: ATR lookback period (default 14)
        multiplier_per_day: Target multiplier per holding day (default 0.3)
        max_target_large_cap: Max target % for large caps (from config)
        max_target_midsmall_cap: Max target % for mid/small caps (from config)
        market_cap_category: "large_cap", "mid_cap", or "small_cap" (from index membership)
        atr_stop_loss_multiplier: ATR multiplier for stop loss (default 1.5)
        max_stop_loss_large_cap: Max stop loss % for large caps (default 3.0)
        max_stop_loss_midsmall_cap: Max stop loss % for mid/small caps (default 5.0)
    
    Returns:
        dict with: target_pct, stop_loss_pct, entry, target_price, stop_loss_price,
                   atr, daily_move_pct, risk_reward
    """
    if historical_df.empty or len(historical_df) < atr_period + 1:
        # Not enough data, return conservative defaults
        return {
            "target_pct": 2.0,
            "stop_loss_pct": 1.5,
            "entry": 0,
            "target_price": 0,
            "stop_loss_price": 0,
            "atr": 0,
            "daily_move_pct": 0,
            "risk_reward": 1.33,
        }
    
    # Calculate ATR
    atr_series = calculate_atr(
        historical_df['High'],
        historical_df['Low'],
        historical_df['Close'],
        period=atr_period
    )
    atr = atr_series.iloc[-1]
    current_price = historical_df['Close'].iloc[-1]
    
    # Guard against invalid ATR values
    if atr is None or atr == 0 or pd.isna(atr):
        # ATR unavailable — use conservative fixed target
        symbol = historical_df.get('symbol', 'UNKNOWN')
        logger.warning(f"{symbol}: ATR unavailable (atr={atr}), using fixed 1.5% target")
        daily_move_pct = 1.5
    else:
        # Daily move % based on ATR
        daily_move_pct = (atr / current_price) * 100
    
    # Debug logging
    symbol = historical_df.get('symbol', 'UNKNOWN')
    logger.debug(f"{symbol}: ATR={atr:.2f}, price={current_price:.2f}, "
                 f"daily_move_pct={daily_move_pct:.2f}%, "
                 f"holding_days={holding_days}")
    
    # Target % = daily_move × holding_days × multiplier
    if holding_days <= 1:
        # BTST: 1.5× ATR (one good daily move)
        target_pct = daily_move_pct * 1.5
    else:
        # Multi-day: diminishing returns per day
        target_pct = daily_move_pct * holding_days * multiplier_per_day
    
    # Determine target cap tier based on holding period
    if holding_days <= 5:
        tier = "short"
    elif holding_days <= 15:
        tier = "mid"
    else:
        tier = "long"
    
    # Select appropriate max target based on market cap category and holding period tier
    try:
        import config as _cfg
        if market_cap_category == "large_cap":
            cap_map = {"short": _cfg.MAX_TARGET_LARGE_CAP_SHORT, "mid": _cfg.MAX_TARGET_LARGE_CAP_MID, "long": _cfg.MAX_TARGET_LARGE_CAP_LONG}
        else:
            cap_map = {"short": _cfg.MAX_TARGET_MIDSMALL_CAP_SHORT, "mid": _cfg.MAX_TARGET_MIDSMALL_CAP_MID, "long": _cfg.MAX_TARGET_MIDSMALL_CAP_LONG}
        max_target = cap_map[tier]
    except (ImportError, AttributeError):
        # Fallback to legacy single caps if tiered config not available
        max_target = max_target_large_cap if market_cap_category == "large_cap" else max_target_midsmall_cap
    
    target_pct = min(target_pct, max_target)
    
    # ATR-based stop loss (replaces legacy fixed STOP_LOSS_PERCENT)
    raw_stop_loss_pct = (atr * atr_stop_loss_multiplier / current_price) * 100
    if market_cap_category == "large_cap":
        stop_loss_pct = min(raw_stop_loss_pct, max_stop_loss_large_cap)
    else:
        stop_loss_pct = min(raw_stop_loss_pct, max_stop_loss_midsmall_cap)
    
    # Calculate actual prices
    entry = current_price
    target_price = entry * (1 + target_pct / 100)
    stop_loss_price = entry * (1 - stop_loss_pct / 100)
    
    # Risk/Reward ratio
    risk = entry - stop_loss_price
    reward = target_price - entry
    risk_reward = reward / risk if risk > 0 else 0
    
    return {
        "target_pct": round(target_pct, 2),
        "stop_loss_pct": round(stop_loss_pct, 2),
        "entry": round(entry, 2),
        "target_price": round(target_price, 2),
        "stop_loss_price": round(stop_loss_price, 2),
        "atr": round(atr, 2),
        "daily_move_pct": round(daily_move_pct, 2),
        "risk_reward": round(risk_reward, 2),
    }


def calculate_trailing_stop(df: pd.DataFrame, atr_period: int = 14, atr_multiplier: float = 2.0) -> dict:
    """Calculate ATR-based trailing stop for an open position.
    
    Uses the latest ATR to determine a trailing stop level below the recent high.
    
    Args:
        df: OHLCV DataFrame (must have High, Low, Close columns)
        atr_period: ATR lookback period (default 14)
        atr_multiplier: How many ATRs below the high to place the stop (default 2.0)
    
    Returns:
        dict with: trailing_stop_price, recent_high, atr, distance_pct
    """
    if df.empty or len(df) < atr_period + 1:
        return {"trailing_stop_price": 0, "recent_high": 0, "atr": 0, "distance_pct": 0}
    
    atr_series = calculate_atr(df['High'], df['Low'], df['Close'], period=atr_period)
    atr = float(atr_series.iloc[-1])
    recent_high = float(df['High'].iloc[-5:].max())  # Highest high in last 5 bars
    current_price = float(df['Close'].iloc[-1])
    
    trailing_stop = recent_high - (atr * atr_multiplier)
    distance_pct = ((current_price - trailing_stop) / current_price) * 100 if current_price > 0 else 0
    
    return {
        "trailing_stop_price": round(trailing_stop, 2),
        "recent_high": round(recent_high, 2),
        "atr": round(atr, 2),
        "distance_pct": round(distance_pct, 2),
    }


def calculate_pyramid_signal(df: pd.DataFrame, entry_price: float, pyramid_level: int = 0, trigger_pct: float = 4.0) -> dict:
    """Check if a pyramid (add-on) signal should trigger for an existing position.
    
    Pyramid triggers when the stock has gained >= trigger_pct from entry.
    
    Args:
        df: OHLCV DataFrame
        entry_price: Original entry price of the position
        pyramid_level: Current pyramid level (0 = no pyramids yet)
        trigger_pct: % gain required to trigger pyramid (default 4.0)
    
    Returns:
        dict with: should_pyramid, current_price, gain_pct, pyramid_level, reason
    """
    if df.empty:
        return {"should_pyramid": False, "current_price": 0, "gain_pct": 0, "pyramid_level": pyramid_level, "reason": "No data"}
    
    current_price = float(df['Close'].iloc[-1])
    gain_pct = ((current_price - entry_price) / entry_price) * 100 if entry_price > 0 else 0
    
    should_pyramid = False
    reason = ""
    
    if pyramid_level >= 1:
        reason = f"Max pyramid level reached (level {pyramid_level})"
    elif gain_pct < trigger_pct:
        reason = f"Gain {gain_pct:.1f}% < trigger {trigger_pct:.1f}%"
    else:
        should_pyramid = True
        reason = f"Gain {gain_pct:.1f}% >= trigger {trigger_pct:.1f}% — pyramid recommended"
    
    return {
        "should_pyramid": should_pyramid,
        "current_price": round(current_price, 2),
        "gain_pct": round(gain_pct, 2),
        "pyramid_level": pyramid_level,
        "reason": reason,
    }


def detect_reversal_signal(df: pd.DataFrame, rsi_period: int = 14) -> dict:
    """Detect potential reversal signals using RSI divergence and candlestick patterns.
    
    Checks for:
    - RSI oversold bounce (RSI crossed back above 30)
    - RSI overbought rejection (RSI crossed back below 70)
    - Hammer/inverted hammer at lows
    - Bullish engulfing pattern
    
    Args:
        df: OHLCV DataFrame
        rsi_period: RSI lookback period
    
    Returns:
        dict with: reversal_detected, reversal_type, signals (list), rsi, confidence
    """
    if df.empty or len(df) < rsi_period + 5:
        return {"reversal_detected": False, "reversal_type": "none", "signals": [], "rsi": 0, "confidence": 0}
    
    rsi = calculate_rsi(df['Close'], rsi_period)
    current_rsi = float(rsi.iloc[-1])
    prev_rsi = float(rsi.iloc[-2])
    
    signals = []
    reversal_type = "none"
    confidence = 0
    
    latest = df.iloc[-1]
    prev = df.iloc[-2]
    
    # RSI oversold bounce
    if prev_rsi < 30 and current_rsi >= 30:
        signals.append("RSI oversold bounce (crossed above 30)")
        reversal_type = "bullish"
        confidence += 30
    
    # RSI overbought rejection
    if prev_rsi > 70 and current_rsi <= 70:
        signals.append("RSI overbought rejection (crossed below 70)")
        reversal_type = "bearish"
        confidence += 30
    
    # Hammer pattern (small body at top, long lower wick)
    body = abs(float(latest['Close']) - float(latest['Open']))
    full_range = float(latest['High']) - float(latest['Low'])
    lower_wick = min(float(latest['Open']), float(latest['Close'])) - float(latest['Low'])
    
    if full_range > 0 and lower_wick / full_range > 0.6 and body / full_range < 0.3:
        signals.append("Hammer candlestick pattern")
        if reversal_type != "bearish":
            reversal_type = "bullish"
        confidence += 20
    
    # Bullish engulfing
    if (float(prev['Close']) < float(prev['Open']) and  # prev was red
        float(latest['Close']) > float(latest['Open']) and  # current is green
        float(latest['Close']) > float(prev['Open']) and  # current close > prev open
        float(latest['Open']) < float(prev['Close'])):  # current open < prev close
        signals.append("Bullish engulfing pattern")
        reversal_type = "bullish"
        confidence += 25
    
    # Price near lower Bollinger Band
    if len(df) >= 20:
        _, _, bb_lower = calculate_bollinger_bands(df['Close'], period=20)
        if float(latest['Close']) <= float(bb_lower.iloc[-1]) * 1.01:
            signals.append("Price at/below lower Bollinger Band")
            if reversal_type != "bearish":
                reversal_type = "bullish"
            confidence += 15
    
    confidence = min(confidence, 100)
    reversal_detected = len(signals) > 0
    
    return {
        "reversal_detected": reversal_detected,
        "reversal_type": reversal_type,
        "signals": signals,
        "rsi": round(current_rsi, 2),
        "confidence": confidence,
    }


def calculate_relative_strength(stock_df: pd.DataFrame, benchmark_df: pd.DataFrame, period: int = 20) -> dict:
    """Calculate relative strength of a stock vs a benchmark (e.g., Nifty 50).
    
    RS > 1.0 means the stock is outperforming the benchmark.
    RS < 1.0 means the stock is underperforming.
    
    Args:
        stock_df: Stock OHLCV DataFrame
        benchmark_df: Benchmark OHLCV DataFrame (e.g., ^NSEI)
        period: Lookback period in trading days (default 20)
    
    Returns:
        dict with: rs_ratio, stock_return_pct, benchmark_return_pct, outperforming
    """
    if stock_df.empty or benchmark_df.empty or len(stock_df) < period or len(benchmark_df) < period:
        return {
            "rs_ratio": 0,
            "stock_return_pct": 0,
            "benchmark_return_pct": 0,
            "outperforming": False,
            "error": "Benchmark data unavailable" if (benchmark_df.empty or len(benchmark_df) < period) else "Stock data insufficient",
        }
    
    stock_close = stock_df['Close']
    bench_close = benchmark_df['Close']
    
    stock_return = (float(stock_close.iloc[-1]) - float(stock_close.iloc[-period])) / float(stock_close.iloc[-period]) * 100
    bench_return = (float(bench_close.iloc[-1]) - float(bench_close.iloc[-period])) / float(bench_close.iloc[-period]) * 100
    
    # RS ratio: (1 + stock_return%) / (1 + benchmark_return%)
    rs_ratio = (1 + stock_return / 100) / (1 + bench_return / 100) if (1 + bench_return / 100) != 0 else 0
    
    return {
        "rs_ratio": round(rs_ratio, 4),
        "stock_return_pct": round(stock_return, 2),
        "benchmark_return_pct": round(bench_return, 2),
        "outperforming": rs_ratio > 1.0,
    }


def calculate_all_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """Calculate all technical indicators for a dataframe.
    
    Args:
        df: DataFrame with OHLCV data
        
    Returns:
        DataFrame with added indicator columns
    """
    df = df.copy()
    
    # RSI
    df['RSI'] = calculate_rsi(df['Close'])
    
    # MACD
    macd, signal, hist = calculate_macd(df['Close'])
    df['MACD'] = macd
    df['MACD_Signal'] = signal
    df['MACD_Hist'] = hist
    
    # Moving Averages
    df['SMA_20'] = calculate_sma(df['Close'], 20)
    df['SMA_50'] = calculate_sma(df['Close'], 50)
    df['EMA_20'] = calculate_ema(df['Close'], 20)
    
    # Bollinger Bands
    bb_upper, bb_middle, bb_lower = calculate_bollinger_bands(df['Close'])
    df['BB_Upper'] = bb_upper
    df['BB_Middle'] = bb_middle
    df['BB_Lower'] = bb_lower
    
    # Volume
    df['Volume_Spike'] = calculate_volume_spike(df['Volume'])
    
    # ATR
    df['ATR'] = calculate_atr(df['High'], df['Low'], df['Close'])
    
    # Momentum
    df['Momentum'] = calculate_momentum(df['Close'])
    
    # Volatility
    df['Volatility'] = calculate_volatility(df['Close'])
    
    return df