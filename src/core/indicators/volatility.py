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
    atr = tr.ewm(alpha=1 / period, adjust=False).mean()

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


def detect_consolidation_breakout(df: pd.DataFrame, lookback: int = 10) -> tuple[bool, float]:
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


def detect_ascending_flag(
    df: pd.DataFrame,
    pole_bars: int,
    flag_bars: int,
    min_pole_pct: float,
    max_retrace_ratio: float,
    vol_ratio: float,
    pole_slides: int = 1,
) -> tuple[bool, float]:
    """Detect ascending flag pattern (flagpole + tight consolidation + volume dry-up).

    Flagpole: sharp up move over pole_bars days ending flag_bars ago.
    Flag: last flag_bars days — slight pullback/flat, tight range, declining volume.

    pole_slides: number of pole start positions to try. Use >1 for short-term modes
    (e.g. BTST pole_slides=3) where the catalyst may have occurred within the flag
    window under a fixed single-offset check.

    Args:
        pole_bars: bars for flagpole measurement
        flag_bars: bars for flag consolidation
        min_pole_pct: minimum flagpole move % (e.g. 5.0)
        max_retrace_ratio: max flag slope as fraction of pole move (e.g. 0.33 = 33%)
        vol_ratio: flag avg volume must be below this fraction of pole avg volume
        pole_slides: number of consecutive pole end offsets to try (default 1)

    Returns:
        (is_flag: bool, pole_move_pct: float) — pole_move_pct of matching pole or 0.0
    """
    if df is None or len(df) < pole_bars + flag_bars + (pole_slides - 1):
        return False, 0.0

    flag_df = df.iloc[-flag_bars:]

    # Pre-compute flag metrics once — same regardless of pole position
    flag_open_close  = float(flag_df['Close'].iloc[0])
    flag_close_close = float(flag_df['Close'].iloc[-1])
    if flag_open_close <= 0:
        return False, 0.0
    flag_slope_pct = (flag_close_close - flag_open_close) / flag_open_close * 100

    flag_high      = float(flag_df['High'].max())
    flag_low       = float(flag_df['Low'].min())
    flag_range_pct = (flag_high - flag_low) / flag_low * 100 if flag_low > 0 else 999.0

    avg_flag_vol = flag_df['Volume'].mean()
    if pd.isna(avg_flag_vol):
        return False, 0.0

    # Try pole at end_offset = flag_bars, flag_bars+1, ..., flag_bars+pole_slides-1
    # Each offset slides the pole window one bar earlier — catches recent catalysts
    for end_offset in range(flag_bars, flag_bars + pole_slides):
        if len(df) < pole_bars + end_offset:
            continue

        pole_df    = df.iloc[-(pole_bars + end_offset):-end_offset]
        pole_start = float(pole_df['Close'].iloc[0])
        pole_end   = float(pole_df['Close'].iloc[-1])
        if pole_start <= 0:
            continue

        pole_move_pct = (pole_end - pole_start) / pole_start * 100
        if pole_move_pct < min_pole_pct:
            continue

        # Flag slope must be slight pullback relative to this pole
        if not (-(pole_move_pct * max_retrace_ratio) <= flag_slope_pct <= pole_move_pct * 0.1):
            continue

        # Flag range must be tight relative to this pole
        if flag_range_pct >= pole_move_pct * 0.35:
            continue

        # Volume must dry up vs this pole
        avg_pole_vol = pole_df['Volume'].mean()
        if pd.isna(avg_pole_vol) or avg_pole_vol <= 0:
            continue
        if float(avg_flag_vol) >= float(avg_pole_vol) * vol_ratio:
            continue

        return True, round(pole_move_pct, 1)

    return False, 0.0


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