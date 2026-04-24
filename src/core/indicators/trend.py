"""Trend indicators - SMA, EMA, ADX, Support/Resistance."""

import numpy as np
import pandas as pd
import config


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


def calculate_swing_support_resistance(
    df: pd.DataFrame,
    n: int = None,
    proximity_pct: float = None,
) -> tuple:
    """Pivot-based support and resistance — tighter and price-action derived.

    Pivot high: high[i] is a local peak — greater than all highs in [i-n:i] and [i+1:i+n+1].
    Pivot low: symmetric.

    Resistance = nearest pivot high ABOVE current price within proximity_pct.
    Support    = nearest pivot low  BELOW current price within proximity_pct.

    Fallback to calculate_support_resistance() when no nearby pivots found.

    Args:
        df: OHLCV DataFrame (needs High, Low, Close columns)
        n: pivot window size (default SWING_SR_PIVOT_N = 3)
        proximity_pct: max distance from current price to count as nearby (default 0.05 = 5%)

    Returns:
        tuple: (support_level, resistance_level)
    """
    if n is None:
        n = config.SWING_SR_PIVOT_N
    if proximity_pct is None:
        proximity_pct = config.SWING_SR_PROXIMITY_PCT

    # Need at least 2n+1 candles to identify a pivot
    if df is None or len(df) < 2 * n + 1:
        w = min(20, len(df)) if df is not None and len(df) > 0 else 20
        return calculate_support_resistance(df, window=w)

    highs  = df["High"].values
    lows   = df["Low"].values
    closes = df["Close"].values
    current_price = float(closes[-1])

    pivot_highs = []
    pivot_lows  = []

    # Scan all candles except the last n (need right-side confirmation)
    for i in range(n, len(df) - n):
        left_h  = highs[i - n:i]
        right_h = highs[i + 1:i + n + 1]
        if highs[i] > left_h.max() and highs[i] > right_h.max():
            pivot_highs.append(float(highs[i]))

        left_l  = lows[i - n:i]
        right_l = lows[i + 1:i + n + 1]
        if lows[i] < left_l.min() and lows[i] < right_l.min():
            pivot_lows.append(float(lows[i]))

    # Resistance: closest pivot high above current price within proximity_pct
    upper_bound = current_price * (1 + proximity_pct)
    candidates_r = [p for p in pivot_highs if current_price < p <= upper_bound]
    resistance = min(candidates_r) if candidates_r else None

    # Support: closest pivot low below current price within proximity_pct
    lower_bound = current_price * (1 - proximity_pct)
    candidates_s = [p for p in pivot_lows if lower_bound <= p < current_price]
    support = max(candidates_s) if candidates_s else None

    # Fallback to rolling S/R when no pivots found nearby
    # Use adaptive window so short dfs don't produce NaN
    fallback_window = min(20, len(df))
    fallback_s, fallback_r = calculate_support_resistance(df, window=fallback_window)
    if support is None:
        support = fallback_s
    if resistance is None:
        resistance = fallback_r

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