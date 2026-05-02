"""Deterministic OHLCV scenario generators for integration tests."""

import numpy as np
import pandas as pd


def bullish_df() -> pd.DataFrame:
    """90 rows moderate uptrend ~+11%, RSI ~61 and ADX ~34 (BTST ideal).

    3-up/2-down staircase (up=+0.4%, down=-0.3%) gives:
    - RSI ~61 (ideal BTST zone 50-65)
    - ADX ~34 (passes ADX > 20 gate in technical scoring)
    - BB position ~0.70 (upper zone 0.5-0.85)
    No override on last bars — staircase maintained through end for stable indicators.
    """
    rng = np.random.default_rng(42)
    n = 90
    idx = pd.date_range("2024-01-01", periods=n, freq="B")
    pattern = ([True] * 3 + [False] * 2) * 18   # 90 bars, 18 complete cycles
    changes = np.where(
        pattern,
        rng.uniform(0.003, 0.005, n),    # up: +0.3% to +0.5%
        -rng.uniform(0.002, 0.004, n),   # down: -0.2% to -0.4%
    )
    closes = 100.0 * np.cumprod(1 + changes)
    opens = closes * (1 - rng.uniform(0, 0.002, n))
    highs = closes * (1 + rng.uniform(0.001, 0.004, n))
    lows = closes * (1 - rng.uniform(0.001, 0.004, n))
    volumes = np.full(n, 1_000_000, dtype=float)
    # Volume spike on the "up" bars (positions 0,1,2 of each 5-bar cycle)
    up_mask = np.array(pattern, dtype=bool)
    volumes[up_mask] = 2_000_000
    return pd.DataFrame(
        {"Open": opens, "High": highs, "Low": lows, "Close": closes, "Volume": volumes},
        index=idx,
    )


def bearish_df() -> pd.DataFrame:
    """90 rows trending down ~-20%, consistent sell pressure."""
    np.random.seed(43)
    n = 90
    idx = pd.date_range("2024-01-01", periods=n, freq="B")
    closes = np.linspace(100, 80, n) + np.random.normal(0, 0.4, n)
    opens = closes + np.abs(np.random.normal(0, 0.3, n))
    highs = closes + np.abs(np.random.normal(0.3, 0.2, n))
    lows = closes - np.abs(np.random.normal(0.7, 0.3, n))
    volumes = np.full(n, 800_000, dtype=float)
    return pd.DataFrame(
        {"Open": opens, "High": highs, "Low": lows, "Close": closes, "Volume": volumes},
        index=idx,
    )


def sideways_df() -> pd.DataFrame:
    """90 rows oscillating ±2.5%, low ATR, choppy action."""
    np.random.seed(44)
    n = 90
    idx = pd.date_range("2024-01-01", periods=n, freq="B")
    closes = 100 + 2.5 * np.sin(np.linspace(0, 4 * np.pi, n)) + np.random.normal(0, 0.2, n)
    opens = closes + np.random.normal(0, 0.15, n)
    highs = closes + np.abs(np.random.normal(0.3, 0.1, n))
    lows = closes - np.abs(np.random.normal(0.3, 0.1, n))
    volumes = np.full(n, 700_000, dtype=float) + np.abs(np.random.normal(0, 50_000, n))
    return pd.DataFrame(
        {"Open": opens, "High": highs, "Low": lows, "Close": closes, "Volume": volumes},
        index=idx,
    )


def breakout_df() -> pd.DataFrame:
    """85 rows flat + 5-bar explosive breakout: +8% close, 3.5× volume surge."""
    np.random.seed(45)
    n = 90
    idx = pd.date_range("2024-01-01", periods=n, freq="B")
    closes = np.full(n, 100.0) + np.random.normal(0, 0.4, n)
    closes[-5:] = np.linspace(104, 108, 5) + np.random.normal(0, 0.2, 5)
    opens = closes - np.abs(np.random.normal(0, 0.25, n))
    highs = closes + np.abs(np.random.normal(0.4, 0.2, n))
    highs[-5:] = closes[-5:] + np.abs(np.random.normal(0.8, 0.3, 5))
    lows = closes - np.abs(np.random.normal(0.4, 0.2, n))
    volumes = np.full(n, 800_000, dtype=float)
    volumes[-5:] = 2_800_000
    return pd.DataFrame(
        {"Open": opens, "High": highs, "Low": lows, "Close": closes, "Volume": volumes},
        index=idx,
    )
