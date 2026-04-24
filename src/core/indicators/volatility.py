"""Volatility indicators - ATR, Bollinger Bands, Volume Spike, Volatility."""

import numpy as np
import pandas as pd
import config


def calculate_atr(high: pd.Series, low: pd.Series, close: pd.Series, period: int = 14) -> pd.Series:
    """Calculate Average True Range (ATR)."""
    high_low = high - low
    high_close = np.abs(high - close.shift())
    low_close = np.abs(low - close.shift())

    tr = pd.concat([high_low, high_close, low_close], axis=1).max(axis=1)
    atr = tr.rolling(window=period).mean()

    return atr


def calculate_bollinger_bands(
    prices: pd.Series,
    period: int = 20,
    std_dev: int = 2,
) -> tuple:
    """Calculate Bollinger Bands.

    Returns:
        tuple: (upper_band, middle_band, lower_band)
    """
    from src.core.indicators.trend import calculate_sma

    middle_band = calculate_sma(prices, period)
    std = prices.rolling(window=period).std()

    upper_band = middle_band + (std * std_dev)
    lower_band = middle_band - (std * std_dev)

    return upper_band, middle_band, lower_band


def calculate_volume_spike(volume: pd.Series, period: int = 20) -> pd.Series:
    """Calculate volume spike ratio."""
    avg_volume = volume.rolling(window=period).mean()
    return volume / avg_volume


def calculate_volatility(prices: pd.Series, period: int = 20) -> pd.Series:
    """Calculate price volatility (standard deviation)."""
    return prices.pct_change().rolling(window=period).std() * 100


def detect_consolidation_breakout(df: pd.DataFrame, lookback: int = 10) -> tuple:
    """Detect breakout from a tight consolidation range.

    Consolidation: ATR compressed — 10d avg ATR < CONSOLIDATION_ATR_THRESHOLD (0.7) × 20d avg ATR.
    Breakout: today's close above the highest high in the lookback window (excludes today).

    Requires df to have ATR column (produced by calculate_all_indicators).

    Returns:
        (is_consolidation_breakout: bool, compression_ratio: float)
    """
    if df is None or "ATR" not in df.columns or len(df) < lookback + 10:
        return False, 1.0

    atr = df["ATR"].dropna()
    if len(atr) < 20:
        return False, 1.0

    atr_10d = float(atr.iloc[-10:].mean())
    atr_20d = float(atr.iloc[-20:].mean())
    if atr_20d == 0:
        return False, 1.0

    compression_ratio = atr_10d / atr_20d
    consolidation = compression_ratio < config.CONSOLIDATION_ATR_THRESHOLD

    if len(df) < lookback + 2:
        return False, compression_ratio

    range_high = float(df["High"].iloc[-(lookback + 1):-1].max())
    current_close = float(df["Close"].iloc[-1])
    breakout = current_close > range_high

    return consolidation and breakout, round(compression_ratio, 3)


def calculate_vwap(df: pd.DataFrame, period: int = 20) -> pd.Series:
    """Calculate rolling VWAP (Volume-Weighted Average Price) over N days.

    Uses typical price = (High + Low + Close) / 3 as the price proxy.
    On a daily chart this gives the volume-weighted cost basis over the period —
    a key institutional reference level (support when price is above, resistance below).

    Args:
        df: OHLCV DataFrame with High, Low, Close, Volume columns
        period: Rolling window in days (default 20 — approx 1 month)

    Returns:
        Series of VWAP values aligned with df index
    """
    typical_price = (df["High"] + df["Low"] + df["Close"]) / 3
    tp_vol = typical_price * df["Volume"]
    vwap = tp_vol.rolling(period).sum() / df["Volume"].rolling(period).sum()
    return vwap