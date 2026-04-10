"""Trend indicators - SMA, EMA, ADX, Support/Resistance."""

import numpy as np
import pandas as pd


def calculate_sma(prices: pd.Series, period: int = 20) -> pd.Series:
    """Calculate Simple Moving Average."""
    return prices.rolling(window=period).mean()


def calculate_ema(prices: pd.Series, period: int = 20) -> pd.Series:
    """Calculate Exponential Moving Average."""
    return prices.ewm(span=period).mean()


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
    high = df["High"]
    low = df["Low"]
    close = df["Close"]

    # True Range
    high_low = high - low
    high_close = np.abs(high - close.shift())
    low_close = np.abs(low - close.shift())
    tr = pd.concat([high_low, high_close, low_close], axis=1).max(axis=1)

    # Directional Movement
    up_move = high - high.shift()
    down_move = low.shift() - low

    plus_dm = pd.Series(
        np.where((up_move > down_move) & (up_move > 0), up_move, 0.0), index=df.index
    )
    minus_dm = pd.Series(
        np.where((down_move > up_move) & (down_move > 0), down_move, 0.0),
        index=df.index,
    )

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


def calculate_support_resistance(df: pd.DataFrame, window: int = 20) -> tuple:
    """Calculate support and resistance levels.

    Returns:
        tuple: (support_level, resistance_level)
    """
    recent_highs = df["High"].rolling(window=window).max()
    recent_lows = df["Low"].rolling(window=window).min()

    resistance = recent_highs.iloc[-1]
    support = recent_lows.iloc[-1]

    return support, resistance


def is_near_support(
    current_price: float,
    support_level: float,
    tolerance: float = 0.02,
) -> bool:
    """Check if price is near support level."""
    return abs(current_price - support_level) / support_level <= tolerance


def is_near_resistance(
    current_price: float,
    resistance_level: float,
    tolerance: float = 0.02,
) -> bool:
    """Check if price is near resistance level."""
    return abs(current_price - resistance_level) / resistance_level <= tolerance