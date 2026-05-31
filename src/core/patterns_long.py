"""Multi-week chart pattern detection for long mode (20-30d holds).

All functions take a daily OHLCV DataFrame and use only data up to the last row
(no look-ahead). Designed to be called with completed_df in the paper trader.

Return convention: (detected: bool, detail: float | int)
"""

from typing import Optional
import numpy as np
import pandas as pd
import config


# ---------------------------------------------------------------------------
# Flat Base
# ---------------------------------------------------------------------------

def detect_flat_base(
    df: pd.DataFrame,
    min_bars: int = 25,
    max_bars: int = 40,
    max_range_pct: float = 15.0,
    max_extension_pct: float = config.LONG_FLAT_BASE_MAX_EXTENSION_PCT,
) -> tuple[bool, float]:
    """Detect a tight flat base (O'Neil / Minervini stage-2 base).

    Stock consolidates in a narrow range (< max_range_pct) for min_bars+ days
    with volume declining — signals institutional accumulation / no distribution.

    max_extension_pct: if current close is already > this% above base high, breakout
    is extended — late entry, return False (O'Neil: buy within 5-8% of pivot).

    Returns:
        (detected, base_weeks) — base_weeks = 0.0 if not detected
    """
    if df is None or len(df) < min_bars + 5:
        return False, 0.0

    window = df.iloc[-max_bars:]
    if len(window) < min_bars:
        return False, 0.0

    high = float(window["High"].max())
    low = float(window["Low"].min())
    base_start_close = float(window["Close"].iloc[0])

    if base_start_close <= 0:
        return False, 0.0

    range_pct = (high - low) / base_start_close * 100
    if range_pct >= max_range_pct:
        return False, 0.0

    # Volume declining: avg volume in first half > avg volume in second half
    mid = len(window) // 2
    vol_first_half = float(window["Volume"].iloc[:mid].mean())
    vol_second_half = float(window["Volume"].iloc[mid:].mean())
    vol_declining = vol_first_half > vol_second_half * 1.05  # first half at least 5% heavier

    if not vol_declining:
        return False, 0.0

    # Late entry gate: current price must be within max_extension_pct% of base high.
    # If already extended beyond pivot, breakout is stale — don't reward late chase.
    current_close = float(df["Close"].iloc[-1])
    if high > 0:
        extension_pct = (current_close - high) / high * 100
        if extension_pct > max_extension_pct:
            return False, 0.0

    base_weeks = round(len(window) / 5, 1)
    return True, base_weeks


# ---------------------------------------------------------------------------
# VCP — Volatility Contraction Pattern (Minervini)
# ---------------------------------------------------------------------------

def detect_vcp(
    df: pd.DataFrame,
    lookback: int = 80,
    min_contractions: int = 3,
    max_final_contraction_pct: float = 15.0,
    shrink_ratio: float = 0.85,
    swing_window: int = 5,
) -> tuple[bool, int]:
    """Detect Volatility Contraction Pattern — successive tighter corrections.

    Finds actual swing highs (local maxima), measures the correction depth between
    each consecutive pair, then checks if recent corrections are shrinking.
    Valid VCP: last min_contractions corrections each < shrink_ratio × prior,
    final contraction < max_final_contraction_pct%.

    Returns:
        (detected, contraction_count) — count = 0 if not detected
    """
    if df is None or len(df) < lookback:
        return False, 0

    window = df.iloc[-lookback:].reset_index(drop=True)
    highs = window["High"].values
    lows = window["Low"].values
    n = len(window)

    # Find swing highs: bar i is local max in [i-swing_window, i+swing_window]
    swing_high_indices = [
        i for i in range(swing_window, n - swing_window)
        if highs[i] == max(highs[i - swing_window:i + swing_window + 1])
    ]

    if len(swing_high_indices) < min_contractions:
        return False, 0

    # For each consecutive swing high pair, measure correction to lowest low between them
    contractions = []
    for k in range(len(swing_high_indices) - 1):
        h_idx = swing_high_indices[k]
        h_next_idx = swing_high_indices[k + 1]
        h_price = float(highs[h_idx])
        if h_price <= 0:
            continue
        low_between = float(min(lows[h_idx:h_next_idx + 1]))
        contractions.append((h_price - low_between) / h_price * 100)

    if len(contractions) < min_contractions:
        return False, 0

    # Use most recent min_contractions corrections
    recent = contractions[-min_contractions:]

    if not all(recent[i] < recent[i - 1] * shrink_ratio for i in range(1, len(recent))):
        return False, 0

    if recent[-1] >= max_final_contraction_pct:
        return False, 0

    return True, len(recent)


# ---------------------------------------------------------------------------
# Ascending Triangle
# ---------------------------------------------------------------------------

def detect_ascending_triangle(
    df: pd.DataFrame,
    lookback: int = 60,
    resistance_band_pct: float = 2.0,
    min_touches: int = 3,
    min_higher_lows: int = 3,
    freshness_bars: int = 15,
    breakout_vol_ratio: float = 1.5,
) -> tuple[bool, float]:
    """Detect ascending triangle — flat resistance + higher lows.

    Resistance computed as median of top-3 pivot highs (5-bar window) — resistant to
    NSE earnings spikes. Entry confirmed by close above resistance with volume >= 1.5x
    avg and gap < 1.5x ATR (filters gap-up fakeouts).

    Returns:
        (detected, resistance_level) — level = 0.0 if not detected
    """
    if df is None or len(df) < lookback:
        return False, 0.0

    window = df.iloc[-lookback:]
    highs = window["High"].values
    lows = window["Low"].values
    closes = window["Close"].values
    n = len(highs)

    # --- Fix 1: Resistance = median of top-3 pivot highs (5-bar window) ---
    # Spike candles (earnings gaps) don't qualify as pivots unless sustained.
    pivot_highs = []
    for i in range(5, n - 5):
        if highs[i] >= max(highs[i - 5:i]) and highs[i] >= max(highs[i + 1:i + 6]):
            pivot_highs.append(highs[i])
    if len(pivot_highs) < 2:
        return False, 0.0
    top3 = sorted(pivot_highs, reverse=True)[:3]
    resistance = float(np.median(top3))
    band = resistance * (resistance_band_pct / 100)

    # Count touches of resistance zone
    touches = sum(1 for h in highs if h >= resistance - band)
    if touches < min_touches:
        return False, 0.0

    # --- Fix 2: Swing lows — 5-bar pivot detection, check higher lows on pivots only ---
    swing_lows = []
    for i in range(5, n - 5):
        if lows[i] <= min(lows[i - 5:i]) and lows[i] <= min(lows[i + 1:i + 6]):
            swing_lows.append((i, lows[i]))

    if len(swing_lows) < min_higher_lows:
        return False, 0.0

    # Higher lows: first and last pivot must show upward slope; majority of pairs higher
    low_values = [sl[1] for sl in swing_lows]
    if low_values[-1] <= low_values[0]:
        return False, 0.0
    higher_pairs = sum(1 for i in range(1, len(low_values)) if low_values[i] > low_values[i - 1])
    if higher_pairs < min_higher_lows - 1:
        return False, 0.0

    # --- Fix 3: Freshness gate — latest swing low must be recent ---
    latest_pivot_bar = swing_lows[-1][0]
    if (n - 1 - latest_pivot_bar) > freshness_bars:
        return False, 0.0

    # --- Fix 4: Breakout-confirmed entry — close above resistance + volume + gap filter ---
    current_close = float(closes[-1])
    if current_close <= resistance:
        return False, 0.0

    # Volume confirmation: breakout bar volume >= 1.5x 20d avg
    if "Volume" in window.columns:
        avg_vol = float(window["Volume"].iloc[:-1].rolling(20).mean().iloc[-1])
        if not pd.isna(avg_vol) and avg_vol > 0:
            if float(window["Volume"].iloc[-1]) < avg_vol * breakout_vol_ratio:
                return False, 0.0

    # Gap filter: gap from prior close to current open < 1.5x ATR (catches gap-up fakeouts)
    if "ATR" in window.columns and "Open" in window.columns:
        atr = float(window["ATR"].iloc[-1])
        prior_close = float(closes[-2]) if len(closes) >= 2 else current_close
        current_open = float(window["Open"].iloc[-1])
        gap = abs(current_open - prior_close)
        if not pd.isna(atr) and atr > 0 and gap > 1.5 * atr:
            return False, 0.0

    return True, round(resistance, 2)


# ---------------------------------------------------------------------------
# Cup & Handle
# ---------------------------------------------------------------------------

def detect_cup_handle(
    df: pd.DataFrame,
    min_cup_bars: int = 30,
    max_cup_bars: int = 200,
    min_handle_bars: int = 5,
    max_handle_bars: int = 25,
    min_cup_depth_pct: float = 12.0,
    max_cup_depth_pct: float = 50.0,
    rim_tolerance_pct: float = 10.0,
    regime: str = "unknown",
) -> tuple[bool, float]:
    """Detect cup-and-handle pattern (O'Neil / Bulkowski criteria).

    Fixes vs prior implementation:
    - Pivot-based rim/bottom detection (not thirds of fixed window)
    - Both-sided rim symmetry check (prior version was one-sided)
    - Bulkowski midpoint rule for handle depth
    - Variable cup/handle duration search (not fixed window)
    - Prior uptrend requirement (+30% before cup, O'Neil)
    - Breakout confirmation: close above right rim + volume ≥ 1.4× 50d avg
    - Bull-regime gate: sideways/bear → disabled

    Returns:
        (detected, cup_depth_pct) — depth = 0.0 if not detected
    """
    # Regime gate: cup-and-handle is a bull market continuation pattern
    if regime in ("bear", "sideways"):
        return False, 0.0

    min_bars_needed = max_cup_bars + max_handle_bars + 60  # 60 bars for prior uptrend
    if df is None or len(df) < min_bars_needed:
        return False, 0.0

    closes = df["Close"].values
    highs  = df["High"].values
    lows   = df["Low"].values
    n      = len(df)

    # --- Handle region: last max_handle_bars bars ---
    # Try each handle length from min to max; use the one where current close > right rim
    handle_end = n - 1
    best_result = None

    for h_len in range(min_handle_bars, max_handle_bars + 1):
        handle_start = handle_end - h_len + 1
        if handle_start < 1:
            break

        handle_highs = highs[handle_start:handle_end + 1]
        handle_lows  = lows[handle_start:handle_end + 1]
        handle_vols  = df["Volume"].values[handle_start:handle_end + 1]

        # --- Cup region: search within [min_cup_bars, max_cup_bars] before handle ---
        for c_len in range(min_cup_bars, max_cup_bars + 1):
            cup_end   = handle_start - 1
            cup_start = cup_end - c_len + 1
            if cup_start < 60:  # need 60 bars before cup for prior uptrend check
                break

            cup_highs  = highs[cup_start:cup_end + 1]
            cup_lows   = lows[cup_start:cup_end + 1]
            cup_vols   = df["Volume"].values[cup_start:cup_end + 1]

            # --- Left rim: rolling pivot high in first half of cup (5-bar window) ---
            half = c_len // 2
            left_pivot_highs = []
            for i in range(5, half - 5):
                if cup_highs[i] >= max(cup_highs[max(0, i-5):i]) and cup_highs[i] >= max(cup_highs[i+1:i+6]):
                    left_pivot_highs.append(cup_highs[i])
            if not left_pivot_highs:
                continue
            left_rim = float(max(left_pivot_highs))

            # --- Cup bottom: actual lowest low ---
            cup_bottom = float(min(cup_lows))
            if cup_bottom <= 0 or left_rim <= 0:
                continue

            cup_depth_pct = (left_rim - cup_bottom) / left_rim * 100
            if not (min_cup_depth_pct <= cup_depth_pct <= max_cup_depth_pct):
                continue

            # --- Right rim: rolling pivot high in second half of cup ---
            right_pivot_highs = []
            for i in range(half + 5, c_len - 5):
                if cup_highs[i] >= max(cup_highs[max(0, i-5):i]) and cup_highs[i] >= max(cup_highs[i+1:min(c_len, i+6)]):
                    right_pivot_highs.append(cup_highs[i])
            if not right_pivot_highs:
                continue
            right_rim = float(max(right_pivot_highs))

            # --- Rim symmetry: both rims within rim_tolerance_pct% of each other ---
            rim_diff_pct = abs(right_rim - left_rim) / left_rim * 100
            if rim_diff_pct > rim_tolerance_pct:
                continue

            # --- Prior uptrend: +30% advance in 60 bars before cup (O'Neil) ---
            pre_cup_start_close = float(closes[cup_start - 60])
            pre_cup_peak = float(max(highs[cup_start - 60:cup_start]))
            prior_advance = (pre_cup_peak - pre_cup_start_close) / pre_cup_start_close * 100
            if prior_advance < 30.0:
                continue

            # --- Handle: must stay in upper half of cup (Bulkowski midpoint rule) ---
            cup_midpoint = (right_rim + cup_bottom) / 2
            handle_low = float(min(handle_lows))
            if handle_low < cup_midpoint:
                continue

            # Handle pullback from its own high <= 12% (O'Neil 8-12%)
            handle_high = float(max(handle_highs))
            if handle_high <= 0:
                continue
            handle_pullback = (handle_high - handle_low) / handle_high * 100
            if handle_pullback > 12.0:
                continue

            # --- Volume dry-up in handle vs cup ---
            cup_vol_avg    = float(np.mean(cup_vols)) if len(cup_vols) > 0 else 0
            handle_vol_avg = float(np.mean(handle_vols)) if len(handle_vols) > 0 else 0
            if cup_vol_avg > 0 and handle_vol_avg >= cup_vol_avg:
                continue

            # --- Breakout confirmation: close above right rim ---
            current_close = float(closes[-1])
            if current_close <= right_rim:
                continue

            # Breakout volume >= 1.4× 50d avg
            vol_50d_avg = float(np.mean(df["Volume"].values[max(0, n - 50):n - 1]))
            if vol_50d_avg > 0 and float(df["Volume"].values[-1]) < vol_50d_avg * 1.4:
                continue

            # Gap filter: breakout open gap < 1.5× ATR (avoids gap-up fakeouts)
            if "ATR" in df.columns:
                atr = float(df["ATR"].iloc[-1])
                gap = abs(float(df["Open"].iloc[-1]) - float(closes[-2]))
                if not pd.isna(atr) and atr > 0 and gap > 1.5 * atr:
                    continue

            # Valid pattern found — take first match
            best_result = round(cup_depth_pct, 1)
            break

        if best_result is not None:
            break

    if best_result is None:
        return False, 0.0
    return True, best_result


# ---------------------------------------------------------------------------
# Convenience: detect all patterns at once
# ---------------------------------------------------------------------------

def detect_all_long_patterns(df: pd.DataFrame, regime: str = "unknown") -> dict[str, bool]:
    """Run all 4 detectors and return name → detected mapping."""
    return {
        "flat_base":           detect_flat_base(df)[0],
        "vcp":                 detect_vcp(df)[0],
        "ascending_triangle":  detect_ascending_triangle(df)[0],
        "cup_handle":          detect_cup_handle(df, regime=regime)[0],
    }
