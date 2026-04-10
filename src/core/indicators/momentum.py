"""Momentum indicators - RSI, MACD, Momentum."""

import logging
import pandas as pd

logger = logging.getLogger(__name__)


def calculate_rsi(prices: pd.Series, period: int = 14, debug: bool = False, debug_symbol: str = None) -> pd.Series:
    """Calculate Relative Strength Index (RSI) using Wilder's smoothing."""
    if debug_symbol:
        logger.info(f"calculate_rsi() received {len(prices)} candles")
        logger.info(f"Last candle date: {prices.index[-1]}")
        logger.info(f"Last 3 closes: {prices.tail(3).tolist()}")

    delta = prices.diff()

    # Separate gains and losses
    gain = delta.where(delta > 0, 0)
    loss = -delta.where(delta < 0, 0)

    # Wilder's smoothing: EMA with alpha = 1/period
    avg_gain = gain.ewm(alpha=1 / period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / period, adjust=False).mean()

    if debug and debug_symbol:
        logger.info(f"RSI Debug for {debug_symbol}:")
        logger.info(f"Last 5 closes:\n{prices.tail(5)}")
        logger.info(f"Data ends on: {prices.index[-1]}")
        logger.info(f"Total candles: {len(prices)}")
        logger.info(f"Wilder's smoothing used: alpha=1/{period}={1/period:.4f}")

    rs = avg_gain / avg_loss
    rsi = 100 - (100 / (1 + rs))

    return rsi


def calculate_macd(
    prices: pd.Series,
    fast: int = 12,
    slow: int = 26,
    signal: int = 9,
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


def calculate_momentum(prices: pd.Series, period: int = 10) -> pd.Series:
    """Calculate price momentum."""
    return prices.pct_change(periods=period) * 100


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