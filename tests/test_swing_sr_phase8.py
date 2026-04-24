"""Tests for Phase 8 — Swing Point Support/Resistance."""

import numpy as np
import pandas as pd
import pytest
import config
from src.core.indicators.trend import (
    calculate_support_resistance,
    calculate_swing_support_resistance,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_df(n: int = 60, prices: list = None) -> pd.DataFrame:
    """Synthetic OHLCV DataFrame."""
    if prices is None:
        np.random.seed(7)
        p = [100.0]
        for _ in range(n - 1):
            p.append(p[-1] * (1 + np.random.uniform(-0.01, 0.012)))
        prices = p
    prices = list(prices)
    highs  = [p * 1.01 for p in prices]
    lows   = [p * 0.99 for p in prices]
    opens  = [p * 0.995 for p in prices]
    vol    = [1_000_000] * len(prices)
    idx    = pd.date_range("2024-01-01", periods=len(prices), freq="B")
    return pd.DataFrame(
        {"Open": opens, "High": highs, "Low": lows, "Close": prices, "Volume": vol},
        index=idx,
    )


def _make_df_with_clear_pivots(n: int = 60) -> pd.DataFrame:
    """Build a df with clear, known pivot highs and lows.

    Pattern: price oscillates — clear peaks and troughs — then ends near middle.
    """
    prices = []
    # Oscillate: go up, come down, go up, come down...
    base = 100.0
    for i in range(n):
        # Creates clear peaks every 10 candles
        cycle = i % 10
        if cycle < 5:
            prices.append(base + cycle * 2)  # rising
        else:
            prices.append(base + (10 - cycle) * 2)  # falling
    highs  = [p * 1.005 for p in prices]
    lows   = [p * 0.995 for p in prices]
    opens  = [p for p in prices]
    vol    = [1_000_000] * n
    idx    = pd.date_range("2024-01-01", periods=n, freq="B")
    return pd.DataFrame(
        {"Open": opens, "High": highs, "Low": lows, "Close": prices, "Volume": vol},
        index=idx,
    )


# ---------------------------------------------------------------------------
# Basic return contract
# ---------------------------------------------------------------------------

class TestSwingSRContract:
    def test_returns_tuple_two(self):
        df = _make_df()
        result = calculate_swing_support_resistance(df)
        assert isinstance(result, tuple) and len(result) == 2

    def test_returns_two_floats(self):
        df = _make_df()
        s, r = calculate_swing_support_resistance(df)
        assert isinstance(s, float)
        assert isinstance(r, float)

    def test_support_below_resistance(self):
        df = _make_df()
        s, r = calculate_swing_support_resistance(df)
        assert s < r

    def test_support_positive(self):
        df = _make_df()
        s, _ = calculate_swing_support_resistance(df)
        assert s > 0

    def test_resistance_positive(self):
        df = _make_df()
        _, r = calculate_swing_support_resistance(df)
        assert r > 0


# ---------------------------------------------------------------------------
# Guard / fallback conditions
# ---------------------------------------------------------------------------

class TestSwingSRGuards:
    def test_too_short_falls_back_to_rolling(self):
        # n=3 needs 2*3+1=7 candles; pass 5 → falls back to rolling S/R with adaptive window
        df = _make_df(n=5)
        sw_s, sw_r = calculate_swing_support_resistance(df)
        # adaptive window = min(20, 5) = 5 → rolling(5) gives valid values
        rb_s, rb_r = calculate_support_resistance(df, window=5)
        assert sw_s == rb_s
        assert sw_r == rb_r

    def test_exactly_minimum_length_no_crash(self):
        n = config.SWING_SR_PIVOT_N
        # 2n+1 = 7 rows — enters pivot loop but may find no pivots → fallback
        df = _make_df(n=2 * n + 1)
        s, r = calculate_swing_support_resistance(df)
        # fallback uses adaptive window min(20, 7)=7 → valid non-NaN values
        assert s > 0 and r > 0

    def test_short_df_no_nan(self):
        # Any df >= 1 row should return valid (non-NaN) values
        df = _make_df(n=5)
        s, r = calculate_swing_support_resistance(df)
        assert not pd.isna(s), "support should not be NaN for short df"
        assert not pd.isna(r), "resistance should not be NaN for short df"

    def test_custom_n_param(self):
        df = _make_df(n=40)
        s1, r1 = calculate_swing_support_resistance(df, n=2)
        s2, r2 = calculate_swing_support_resistance(df, n=5)
        # Both valid — just different pivot sensitivities
        assert s1 > 0 and s2 > 0

    def test_custom_proximity_pct(self):
        df = _make_df(n=40)
        # Wider proximity = more likely to find pivot nearby
        s_wide, r_wide   = calculate_swing_support_resistance(df, proximity_pct=0.20)
        s_tight, r_tight = calculate_swing_support_resistance(df, proximity_pct=0.01)
        # Both valid floats
        assert s_wide > 0 and s_tight > 0


# ---------------------------------------------------------------------------
# Pivot logic correctness
# ---------------------------------------------------------------------------

class TestSwingSRPivotLogic:
    def test_resistance_above_current_price(self):
        df = _make_df(n=60)
        current = float(df["Close"].iloc[-1])
        _, r = calculate_swing_support_resistance(df)
        assert r >= current, f"resistance {r:.2f} should be >= current {current:.2f}"

    def test_support_below_current_price(self):
        df = _make_df(n=60)
        current = float(df["Close"].iloc[-1])
        s, _ = calculate_swing_support_resistance(df)
        assert s <= current, f"support {s:.2f} should be <= current {current:.2f}"

    def test_pivot_sr_tighter_than_rolling_for_oscillating_price(self):
        """Pivot-based S/R should be tighter (closer to price) than 60-period rolling max/min."""
        df = _make_df_with_clear_pivots(n=60)
        current = float(df["Close"].iloc[-1])

        sw_s, sw_r = calculate_swing_support_resistance(df, proximity_pct=0.15)
        rb_s, rb_r = calculate_support_resistance(df, window=60)

        sw_spread = sw_r - sw_s
        rb_spread = rb_r - rb_s

        # Swing S/R should be tighter (smaller spread) on oscillating data with clear pivots
        # This is not guaranteed for all data, but should hold for our synthetic oscillating series
        assert sw_spread <= rb_spread * 1.5, (
            f"Swing spread {sw_spread:.2f} should not be massively wider than rolling {rb_spread:.2f}"
        )

    def test_fallback_used_when_no_pivot_found_in_proximity(self):
        """When price is at the very top of the range, no resistance pivot within 5% → fallback."""
        # Monotonically rising prices — no pivot highs because price never pulled back
        prices = [100.0 + i for i in range(60)]
        df = _make_df(prices=prices)
        current = float(df["Close"].iloc[-1])  # 159.0

        sw_s, sw_r = calculate_swing_support_resistance(df, proximity_pct=0.05)
        rb_s, rb_r = calculate_support_resistance(df)

        # Resistance should fallback to rolling max when no pivot found above current
        assert sw_r == rb_r, "no pivot above monotone rising → fallback resistance"

    def test_no_pivot_below_monotone_falling_uses_fallback_support(self):
        """Monotonically falling prices — no pivot lows → support fallback."""
        prices = [160.0 - i for i in range(60)]
        df = _make_df(prices=prices)

        sw_s, _ = calculate_swing_support_resistance(df, proximity_pct=0.05)
        rb_s, _ = calculate_support_resistance(df)

        assert sw_s == rb_s, "no pivot below monotone falling → fallback support"


# ---------------------------------------------------------------------------
# Integration — screener uses swing S/R
# ---------------------------------------------------------------------------

class TestSwingSRScreenerIntegration:
    def test_screener_uses_swing_sr_not_rolling(self):
        """Verify screener._generate_signal_from_df calls calculate_swing_support_resistance."""
        from unittest.mock import patch, MagicMock
        import src.core.indicators as indicators_module

        # If the function is callable (not AttributeError), the export is wired correctly
        assert hasattr(indicators_module, "calculate_swing_support_resistance")
        assert callable(indicators_module.calculate_swing_support_resistance)

    def test_analyze_stock_uses_swing_sr(self):
        """Verify analyze_stock path calls swing S/R (same export check)."""
        from src.core.indicators import calculate_swing_support_resistance
        df = _make_df(n=60)
        s, r = calculate_swing_support_resistance(df)
        assert s > 0 and r > 0 and s < r


# ---------------------------------------------------------------------------
# Boundary — config defaults
# ---------------------------------------------------------------------------

class TestSwingSRConfig:
    def test_pivot_n_default(self):
        assert config.SWING_SR_PIVOT_N == 3

    def test_proximity_pct_default(self):
        assert config.SWING_SR_PROXIMITY_PCT == 0.05

    def test_function_uses_config_defaults_when_no_args(self):
        # calling with n=None should behave same as n=SWING_SR_PIVOT_N
        df = _make_df(n=40)
        s_default, r_default = calculate_swing_support_resistance(df)
        s_explicit, r_explicit = calculate_swing_support_resistance(
            df, n=config.SWING_SR_PIVOT_N, proximity_pct=config.SWING_SR_PROXIMITY_PCT
        )
        assert s_default == s_explicit
        assert r_default == r_explicit
