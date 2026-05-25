"""Pure scoring functions for the BTST screener.

All functions here are stateless — they take inputs and return scores.
No external calls, no side effects. Imported by BTSTScreener.
"""

from typing import NamedTuple, Optional
import pandas as pd


class TechnicalBreakdown(NamedTuple):
    total: int
    rsi_score: int
    macd_score: int
    bb_score: int
    sr_score: int
    vwap_score: int


class VolumeBreakdown(NamedTuple):
    total: int
    spike_score: int
    accum_score: int
    delivery_score: int


class MomentumBreakdown(NamedTuple):
    total: int
    price_score: int      # ATR-normalized price move (primary signal)
    breakout_score: int   # 20d/60d high breakout bonus
    rs_score: int         # RS vs Nifty
    cb_score: int         # consolidation breakout bonus
    rs_delta_score: int   # RS delta 1d alpha (BTST only)

from src.core.models import Stock
from src.core import indicators
from src.core.indicators import calculate_close_position
import config


# ---------------------------------------------------------------------------
# Tier helpers
# ---------------------------------------------------------------------------

def holding_tier(holding_days: int) -> str:
    """Classify holding period into short/medium/long tier."""
    if holding_days <= 5:
        return "short"
    elif holding_days <= 15:
        return "medium"
    else:
        return "long"


def calculate_period_rsi(close: pd.Series, period: int) -> float:
    """Calculate Wilder's RSI for a given period."""
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1 / period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / period, adjust=False).mean()
    last_loss = float(avg_loss.iloc[-1])
    if last_loss == 0:
        return 100.0  # no losses at all → fully overbought
    rs = avg_gain / avg_loss
    rsi = 100 - (100 / (1 + rs))
    return float(rsi.iloc[-1])


# ---------------------------------------------------------------------------
# Volume scoring
# ---------------------------------------------------------------------------

def calculate_volume_spike_score(stock: Stock, indicators_data: pd.Series) -> int:
    """Calculate volume spike sub-score (0-15 pts, half of VOLUME_WEIGHT).

    Volume spike alone is noise — it only signals when price also closes near
    the session high (top 25% of day's range). Research: Lo & Wang 2000;
    practitioner backtests consistently show volume+close-near-high is the
    strongest short-horizon setup signal.
    """
    max_pts = config.VOLUME_WEIGHT // 2  # 15 pts
    score = 0

    _vs = indicators_data.get('Volume_Spike')
    if _vs is not None and not pd.isna(_vs):
        volume_spike = float(_vs)
    else:
        volume_spike = stock.volume_spike or 1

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

    # Close-near-high qualifier: scale score by where price closed in day's range
    # Top 25% = full score, top 50% = 70%, bottom 50% = 40%
    day_range = stock.day_high - stock.day_low
    if day_range > 0:
        close_pos = (stock.current_price - stock.day_low) / day_range
        if close_pos >= 0.75:
            pass                            # full score — closed near high
        elif close_pos >= 0.5:
            score = int(score * 0.7)        # closed in upper half — partial
        else:
            score = 0                       # closed in lower half — distribution signal, no reward

    return min(score, max_pts)


def calculate_volume_accumulation_score(df: pd.DataFrame, tier: str) -> int:
    """Detect multi-day volume accumulation pattern (0-10 pts).

    Compares average volume on up-days vs down-days over the last N candles
    (lookback is tier-dependent). Strong accumulation = heavy buying on up-days,
    light selling on down-days — a sign of institutional interest.

    Lookback: short=3d, medium=5d, long=20d.
    This score is additive to spike score, but total volume_score is still
    capped at VOLUME_WEIGHT (30) in the caller.
    """
    if df is None or len(df) < 4:
        return 0

    lookback = 3 if tier == "short" else (5 if tier == "medium" else 20)
    window = df.iloc[-min(lookback + 1, len(df)):-1]  # exclude latest candle

    if len(window) < 2:
        return 0

    up_vols   = window.loc[window['Close'] >= window['Open'], 'Volume'].astype(float)
    down_vols = window.loc[window['Close'] <  window['Open'], 'Volume'].astype(float)

    # Need at least one up-day to measure accumulation
    if len(up_vols) == 0:
        return 0

    up_avg = up_vols.mean()
    if len(down_vols) == 0:
        return 10 if len(up_vols) >= 3 else 0  # all up-days: min 3 candles for max score

    down_avg = down_vols.mean()
    ratio = up_avg / down_avg if down_avg > 0 else 2.0

    # Continuous linear scoring — 3 segments anchored at validated breakpoints:
    # ratio=0.8→0, ratio=1.0→3, ratio=1.5→7, ratio=2.0→10
    if ratio <= 0.8:
        return 0
    elif ratio <= 1.0:
        return max(0, round((ratio - 0.8) * 15))       # 0–3
    elif ratio <= 1.5:
        return round(3 + (ratio - 1.0) * 8)            # 3–7
    else:
        return min(10, round(7 + (ratio - 1.5) * 6))   # 7–10


def calculate_delivery_score(
    delivery_pct: Optional[float],
    symbol: str,
    delivery_zscore: Optional[float] = None,
) -> tuple[int, bool]:
    """Calculate delivery % sub-score (0-15 pts, half of VOLUME_WEIGHT).

    When delivery_zscore is available, uses per-stock rolling baseline instead
    of fixed thresholds. Stock at 45% when normally 70% → low score.

    Returns:
        Tuple of (score, delivery_available)
    """
    max_pts = config.VOLUME_WEIGHT // 2  # 15 pts

    if delivery_pct is None:
        return 0, False

    # Z-score path: contextual scoring vs stock's own baseline
    if delivery_zscore is not None:
        if delivery_zscore > config.DELIVERY_ZSCORE_HIGH:
            return max_pts, True
        elif delivery_zscore > config.DELIVERY_ZSCORE_MID:
            return int(max_pts * 0.60), True
        elif delivery_zscore > config.DELIVERY_ZSCORE_LOW:
            return int(max_pts * 0.30), True
        else:
            return 0, True

    # Fallback: fixed absolute thresholds
    if delivery_pct >= config.DELIVERY_HIGH_THRESHOLD:
        return max_pts, True
    elif delivery_pct >= config.DELIVERY_MID_THRESHOLD:
        return int(max_pts * 0.67), True
    elif delivery_pct >= config.DELIVERY_LOW_THRESHOLD:
        return int(max_pts * 0.33), True
    else:
        return 0, True


# ---------------------------------------------------------------------------
# Volume breakdown wrapper (BTST mode)
# ---------------------------------------------------------------------------

def calculate_volume_score_btst(
    stock: Stock,
    indicators_data: pd.Series,
    df: pd.DataFrame,
    tier: str,
    delivery_pct: Optional[float],
    symbol: str,
    delivery_zscore: Optional[float] = None,
    price_change: float = 0.0,
) -> VolumeBreakdown:
    """Compute BTST volume score with sub-component breakdown."""
    spike = calculate_volume_spike_score(stock, indicators_data)
    accum = calculate_volume_accumulation_score(df, tier)
    delivery, _ = calculate_delivery_score(delivery_pct, symbol, delivery_zscore=delivery_zscore)
    if price_change <= 0:
        delivery = 0  # high delivery on down day = distribution, not accumulation
    total = min(spike + accum + delivery, config.VOLUME_WEIGHT)
    return VolumeBreakdown(total, spike, accum, delivery)


# ---------------------------------------------------------------------------
# Momentum scoring
# ---------------------------------------------------------------------------

def calculate_momentum_score(
    stock: Stock,
    indicators_data: pd.Series,
    df: pd.DataFrame = None,
    tier: str = "short",
    rs_value: Optional[float] = None,
    futures_premium: Optional[float] = None,
    consolidation_breakout: bool = False,
    rs_delta_1d: Optional[float] = None,
    regime: str = "unknown",
) -> "MomentumBreakdown":
    """Calculate momentum-based score (0-MOMENTUM_WEIGHT).

    Scoring adapts to holding period tier:
    - short  (1-5d):  daily % change is the primary signal
    - medium (6-15d): daily % change + 5-day trend bonus
    - long   (16-30d): daily % change + 20-day trend bonus (sustained move)

    Returns MomentumBreakdown with total + sub-scores for correlation analysis.
    """
    price_pts = breakout_pts = rs_pts = cb_pts = rs_delta_pts = 0
    change_percent = stock.change_percent

    if tier == "short":
        _atr_val = indicators_data.get('ATR')
        atr_val = None if (_atr_val is None or pd.isna(_atr_val)) else float(_atr_val)
        current_price = stock.current_price

        if atr_val and current_price and current_price > 0:
            atr_pct = (atr_val / current_price) * 100
            move_ratio = change_percent / atr_pct if atr_pct > 0 else 0
        else:
            move_ratio = None

        if move_ratio is not None:
            if move_ratio >= 2.0:
                price_pts = -int(config.MOMENTUM_WEIGHT * 0.2)  # overextended — gap-fill risk, penalize
            elif move_ratio >= 1.5:
                price_pts = 0                                    # strong move = reversal risk for BTST
            elif move_ratio >= 1.0:
                price_pts = int(config.MOMENTUM_WEIGHT * 0.32)  # reduced — sim shows losses cluster here
            elif move_ratio >= 0.5:
                price_pts = int(config.MOMENTUM_WEIGHT * 0.68)  # sweet spot — building, not exhausted
            elif move_ratio >= 0.0:
                price_pts = int(config.MOMENTUM_WEIGHT * 0.52)  # quiet day — not exhausted, setup forming
            elif move_ratio >= -0.5:
                price_pts = int(config.MOMENTUM_WEIGHT * 0.08)  # slight red
        else:
            if change_percent >= 2:
                price_pts = 0                                    # strong move = reversal risk for BTST
            elif change_percent >= 1.5:
                price_pts = int(config.MOMENTUM_WEIGHT * 0.32)  # reduced
            elif change_percent >= 0.5:
                price_pts = int(config.MOMENTUM_WEIGHT * 0.68)  # sweet spot
            elif change_percent >= 0:
                price_pts = int(config.MOMENTUM_WEIGHT * 0.52)  # quiet day
            elif change_percent >= -1:
                price_pts = int(config.MOMENTUM_WEIGHT * 0.08)  # slight red

        # 20-day high breakout: reduced for BTST — sim shows ↓ (exhaustion signal), partial credit only
        if df is not None and len(df) >= 20:
            high_20d = float(df['High'].rolling(20).max().iloc[-1])
            pct_from_high = (stock.current_price - high_20d) / high_20d * 100
            if pct_from_high >= -1.0:
                breakout_pts = int(config.MOMENTUM_WEIGHT * 0.30)   # +7 pts
            elif pct_from_high >= -3.0:
                breakout_pts = int(config.MOMENTUM_WEIGHT * 0.15)   # +3 pts

        # Consolidation breakout bonus — only fires when NOT already at 20d high
        # (both signals reflect same breakout event; gate prevents double-count)
        at_20d_high = breakout_pts > 0
        if consolidation_breakout and not at_20d_high:
            cb_pts = config.CONSOLIDATION_BREAKOUT_BONUS

        # Futures premium
        if futures_premium is not None:
            if futures_premium > config.FUTURES_PREMIUM_HIGH:
                breakout_pts += config.FUTURES_PREMIUM_BONUS_HIGH
            elif futures_premium > config.FUTURES_PREMIUM_MID:
                breakout_pts += config.FUTURES_PREMIUM_BONUS_MID
            elif futures_premium < config.FUTURES_DISCOUNT_THRESHOLD:
                breakout_pts -= config.FUTURES_DISCOUNT_PENALTY

        # RS delta 1d
        if rs_delta_1d is not None:
            if rs_delta_1d > 3.0:
                rs_delta_pts = config.RS_DELTA_1D_BONUS_HIGH
            elif rs_delta_1d > 1.0:
                rs_delta_pts = config.RS_DELTA_1D_BONUS_MID
            elif rs_delta_1d < -1.0:
                rs_delta_pts = -config.RS_DELTA_1D_PENALTY

    elif tier == "medium":
        if 1.5 <= change_percent <= 5:
            price_pts = int(config.MOMENTUM_WEIGHT * 0.7)
        elif 0.5 <= change_percent < 1.5:
            price_pts = int(config.MOMENTUM_WEIGHT * 0.5)
        elif 0 <= change_percent < 0.5:
            price_pts = int(config.MOMENTUM_WEIGHT * 0.2)
        elif -1 <= change_percent < 0:
            price_pts = int(config.MOMENTUM_WEIGHT * 0.08)

        if df is not None and len(df) >= 6:
            five_day_return = (
                float(df['Close'].iloc[-1]) - float(df['Close'].iloc[-6])
            ) / float(df['Close'].iloc[-6]) * 100
            if five_day_return > 3:
                price_pts += int(config.MOMENTUM_WEIGHT * 0.3)
            elif five_day_return > 1:
                price_pts += int(config.MOMENTUM_WEIGHT * 0.15)

        if df is not None and len(df) >= 60:
            high_60d = float(df['High'].rolling(60).max().iloc[-1])
            pct_from_high = (stock.current_price - high_60d) / high_60d * 100
            if pct_from_high >= -1.5:
                breakout_pts = int(config.MOMENTUM_WEIGHT * 0.3)
            elif pct_from_high >= -5.0:
                breakout_pts = int(config.MOMENTUM_WEIGHT * 0.15)

    else:  # long
        if change_percent > 0:
            price_pts = int(config.MOMENTUM_WEIGHT * 0.3)

        if df is not None and len(df) >= 21:
            twenty_day_return = (
                float(df['Close'].iloc[-1]) - float(df['Close'].iloc[-21])
            ) / float(df['Close'].iloc[-21]) * 100
            if twenty_day_return > 5:
                price_pts += int(config.MOMENTUM_WEIGHT * 0.7)
            elif twenty_day_return > 2:
                price_pts += int(config.MOMENTUM_WEIGHT * 0.4)
            elif twenty_day_return > 0:
                price_pts += int(config.MOMENTUM_WEIGHT * 0.2)

    # RSI slope bonus: rising RSI in sideways/bear = genuine stock-level momentum
    # (In bull markets RSI rises everywhere — not discriminating)
    if regime in ("sideways", "bear"):
        _rsi_slope = indicators_data.get("RSI_Slope")
        if _rsi_slope is not None and not pd.isna(_rsi_slope) and float(_rsi_slope) > 3.0:
            price_pts += 3

    # RS vs Nifty — all tiers
    if rs_value is not None:
        if rs_value > 3.0:    rs_pts = config.RS_SCORE_T3
        elif rs_value > 2.0:  rs_pts = config.RS_SCORE_T2
        elif rs_value > 1.0:  rs_pts = config.RS_SCORE_T1
        elif rs_value > 0.0:  rs_pts = config.RS_SCORE_T0
        elif rs_value < -2.0: rs_pts = config.RS_SCORE_NEG2
        elif rs_value < -1.0: rs_pts = config.RS_SCORE_NEG1

    total = max(0, min(price_pts + breakout_pts + rs_pts + cb_pts + rs_delta_pts, config.MOMENTUM_WEIGHT))
    return MomentumBreakdown(total, max(0, price_pts), breakout_pts, rs_pts, cb_pts, rs_delta_pts)


# ---------------------------------------------------------------------------
# Technical scoring
# ---------------------------------------------------------------------------

def calculate_technical_score(
    indicators_data: pd.Series,
    support: float,
    resistance: float,
    tier: str = "short",
    period_rsi: float = None,
    df: pd.DataFrame = None,
    regime: str = "unknown",
) -> TechnicalBreakdown:
    """Calculate technical indicator score (0-TECHNICAL_WEIGHT).

    Multi-timeframe Bollinger Bands:
    - short  (1-5d):  BB(20) daily only — position within band
    - medium (6-15d): BB(20) daily position + BB(50) daily midline confirmation
    - long   (16-30d): BB(50) daily is primary gate; BB(20) for extreme signals only

    RSI thresholds adapt to holding tier:
    - short:  RSI14, ideal 45-55 (room to move)
    - medium: RSI21, ideal 50-65 (healthy uptrend)
    - long:   RSI28, ideal 45-65 (sustained bull)

    S/R proximity tolerance widens with holding period.
    """
    current_price = float(indicators_data['Close'])

    # Use period-appropriate RSI; fall back to RSI14 from calculate_all_indicators.
    _rsi_raw = period_rsi if period_rsi is not None else indicators_data.get('RSI')
    rsi = None if (_rsi_raw is None or pd.isna(_rsi_raw)) else float(_rsi_raw)

    rsi_pts = macd_pts = bb_pts = sr_pts = vwap_pts = 0

    # --- RSI scoring ---
    # Periods: short=RSI-14, medium=RSI-14, long=RSI-21 — set by caller.
    if tier == "short":
        # RSI: for 3d BTST, RSI >70 = momentum (not reversal risk). Reward moving stocks.
        if rsi is not None:
            if 55 <= rsi <= 70:
                rsi_pts = int(config.TECHNICAL_WEIGHT * 0.07)   # stock already moving — ideal BTST entry
            elif rsi < 45:
                rsi_pts = -int(config.TECHNICAL_WEIGHT * 0.07)  # not moving yet — avoid
        sr_tight, sr_wide = 0.02, 0.05

    elif tier == "medium":
        # RSI-14 (faster than RSI-21); zones same — 50-65 is momentum confirmation for swing.
        if rsi is not None:
            if 50 <= rsi <= 65:
                rsi_pts = int(config.TECHNICAL_WEIGHT * 0.5)
            elif 40 <= rsi < 50:
                rsi_pts = int(config.TECHNICAL_WEIGHT * 0.3)
            elif rsi > 70:
                rsi_pts = -int(config.TECHNICAL_WEIGHT * 0.15)
            elif rsi < 35:
                rsi_pts = int(config.TECHNICAL_WEIGHT * 0.1)
        sr_tight, sr_wide = 0.03, 0.07

    else:  # long
        # RSI-21 (less lagged than RSI-28); sustained above 50 = uptrend intact.
        if rsi is not None:
            if 50 <= rsi <= 65:
                rsi_pts = int(config.TECHNICAL_WEIGHT * 0.5)
            elif 40 <= rsi < 50:
                rsi_pts = int(config.TECHNICAL_WEIGHT * 0.2)
            elif 65 < rsi <= 72:
                rsi_pts = int(config.TECHNICAL_WEIGHT * 0.15)
            elif rsi > 72:
                rsi_pts = -int(config.TECHNICAL_WEIGHT * 0.2)
            elif rsi < 40:
                rsi_pts = -int(config.TECHNICAL_WEIGHT * 0.1)
        sr_tight, sr_wide = 0.05, 0.10

    # --- MACD: unified crossover + slope scoring ---
    _macd_raw = indicators_data.get('MACD')
    _macd_sig_raw = indicators_data.get('MACD_Signal')
    macd = None if (_macd_raw is None or pd.isna(_macd_raw)) else float(_macd_raw)
    macd_signal_val = None if (_macd_sig_raw is None or pd.isna(_macd_sig_raw)) else float(_macd_sig_raw)
    if macd is not None and macd_signal_val is not None:
        histogram_positive = macd > macd_signal_val
        zero_cross = hist_rising_3 = hist_rising_2 = hist_falling = False
        if df is not None and 'MACD_Hist' in df.columns:
            _hist = df['MACD_Hist'].dropna()
            if len(_hist) >= 3:
                h0 = float(_hist.iloc[-1])
                h1 = float(_hist.iloc[-2])
                h2 = float(_hist.iloc[-3])
                zero_cross    = h2 < 0 and h1 < 0 and h0 >= 0
                hist_rising_3 = h0 > h1 > h2
                hist_rising_2 = h0 > h1
                hist_falling  = h0 < h1 < h2 and h0 < 0

        if histogram_positive:
            if tier == "short":
                # BTST: fresh cross = early entry (best). Rising-3 = move already played out (penalize).
                if zero_cross:
                    macd_pts = int(config.TECHNICAL_WEIGHT * 0.40)
                elif hist_rising_3:
                    macd_pts = int(config.TECHNICAL_WEIGHT * 0.12)  # 3 bars = late entry
                elif hist_rising_2:
                    macd_pts = int(config.TECHNICAL_WEIGHT * 0.25)
                else:
                    macd_pts = int(config.TECHNICAL_WEIGHT * 0.10)
            else:
                if zero_cross:
                    macd_pts = int(config.TECHNICAL_WEIGHT * 0.38)
                elif hist_rising_3:
                    macd_pts = int(config.TECHNICAL_WEIGHT * 0.35)
                elif hist_rising_2:
                    macd_pts = int(config.TECHNICAL_WEIGHT * 0.32)
                else:
                    macd_pts = int(config.TECHNICAL_WEIGHT * 0.30)
        else:
            if hist_rising_3:
                macd_pts = int(config.TECHNICAL_WEIGHT * 0.15)
            elif hist_rising_2:
                macd_pts = int(config.TECHNICAL_WEIGHT * 0.08)
            elif hist_falling:
                macd_pts = -int(config.TECHNICAL_WEIGHT * 0.08)
            else:
                macd_pts = int(config.TECHNICAL_WEIGHT * 0.05)

    # S/R removed from technical score — regime-dependent signal adds noise.
    # S/R still used in pattern score as entry quality context.

    # --- VWAP ---
    _vwap = indicators_data.get('VWAP')
    vwap = None if (_vwap is None or pd.isna(_vwap)) else float(_vwap)
    if vwap is not None and vwap > 0:
        dist_from_vwap = (current_price - vwap) / vwap
        if dist_from_vwap > 0.01:
            vwap_pts = int(config.TECHNICAL_WEIGHT * 0.1)
        elif dist_from_vwap >= -0.005:
            vwap_pts = int(config.TECHNICAL_WEIGHT * 0.05)
        else:
            vwap_pts = -int(config.TECHNICAL_WEIGHT * 0.08)

    # --- Bollinger Bands (multi-timeframe) ---
    _bb_u = indicators_data.get('BB_Upper')
    _bb_m = indicators_data.get('BB_Middle')
    _bb_l = indicators_data.get('BB_Lower')
    bb_upper  = None if (_bb_u is None or pd.isna(_bb_u)) else float(_bb_u)
    bb_middle = None if (_bb_m is None or pd.isna(_bb_m)) else float(_bb_m)
    bb_lower  = None if (_bb_l is None or pd.isna(_bb_l)) else float(_bb_l)

    bb50_middle = None
    if df is not None and len(df) >= 52 and tier in ("medium", "long"):
        _, bb50_mid_series, _ = indicators.calculate_bollinger_bands(df['Close'], period=50)
        val = bb50_mid_series.iloc[-1]
        if val is not None and not pd.isna(val):
            bb50_middle = float(val)

    if tier == "short":
        if bb_upper is not None and bb_middle is not None and bb_lower is not None:
            bb_range = bb_upper - bb_lower
            if bb_range > 0:
                pos = (current_price - bb_lower) / bb_range
                if current_price >= bb_upper * 0.98:
                    bb_pts = int(config.TECHNICAL_WEIGHT * 0.35)   # breakout / near upper — strongest momentum
                elif pos >= 0.5:
                    bb_pts = int(config.TECHNICAL_WEIGHT * 0.21)   # upper half — uptrend intact
                elif pos >= 0.3:
                    bb_pts = 0                                      # below midline — losing momentum
                elif current_price <= bb_lower * 1.005:
                    bb_pts = -int(config.TECHNICAL_WEIGHT * 0.29)  # at/below lower band — breakdown risk
                else:
                    bb_pts = -int(config.TECHNICAL_WEIGHT * 0.14)  # low zone — weak

    elif tier == "medium":
        if bb_upper is not None and bb_middle is not None and bb_lower is not None:
            bb_range = bb_upper - bb_lower
            if bb_range > 0:
                pos = (current_price - bb_lower) / bb_range
                if pos >= 0.5:
                    bb_pts += int(config.TECHNICAL_WEIGHT * 0.15)
                elif pos < 0.25:
                    bb_pts -= int(config.TECHNICAL_WEIGHT * 0.1)
                if current_price >= bb_upper * 0.98:
                    bb_pts -= int(config.TECHNICAL_WEIGHT * 0.1)
        if bb50_middle is not None:
            if current_price > bb50_middle * 1.01:
                bb_pts += int(config.TECHNICAL_WEIGHT * 0.35)
            elif current_price > bb50_middle:
                bb_pts += int(config.TECHNICAL_WEIGHT * 0.2)
            else:
                bb_pts -= int(config.TECHNICAL_WEIGHT * 0.2)

    else:  # long
        if bb50_middle is not None:
            if current_price > bb50_middle * 1.02:
                bb_pts += int(config.TECHNICAL_WEIGHT * 0.4)
            elif current_price > bb50_middle:
                bb_pts += int(config.TECHNICAL_WEIGHT * 0.2)
            else:
                bb_pts -= int(config.TECHNICAL_WEIGHT * 0.25)
        if bb_upper is not None and bb_lower is not None and bb_middle is not None:
            bb_range = bb_upper - bb_lower
            if bb_range > 0:
                pos = (current_price - bb_lower) / bb_range
                if pos < 0.2:
                    bb_pts -= int(config.TECHNICAL_WEIGHT * 0.15)

    score = rsi_pts + macd_pts + bb_pts + sr_pts + vwap_pts

    # --- ADX: regime-aware choppiness filter ---
    _adx_raw = indicators_data.get('ADX')
    adx = None if (_adx_raw is None or pd.isna(_adx_raw)) else float(_adx_raw)
    if adx is not None:
        if regime == "sideways" and adx < 20:
            return TechnicalBreakdown(0, 0, 0, 0, 0, 0)
        elif adx < 20:
            adx_rising = (
                tier == "short"
                and df is not None
                and "ADX" in df.columns
                and len(df) >= 6
                and (float(df["ADX"].iloc[-1]) - float(df["ADX"].iloc[-6])) > 2
            )
            multiplier = 0.5 if adx_rising else 1.0
            if adx < 15:
                score -= int(config.TECHNICAL_WEIGHT * (0.90 if tier == "long" else 0.75) * multiplier)
            else:
                score -= int(config.TECHNICAL_WEIGHT * (0.65 if tier == "long" else 0.40) * multiplier)

    # --- ADX slope: trend exhaustion penalty (swing + long only) ---
    # Falling ADX from a strong peak = distribution phase risk on multi-day holds
    if adx is not None and adx > 20 and tier in ("medium", "long") and df is not None and "ADX" in df.columns:
        peak_threshold = 35 if tier == "medium" else 40
        lookback = 10 if tier == "medium" else 14
        adx_series = df["ADX"].dropna()
        if len(adx_series) >= lookback:
            recent_peak = float(adx_series.iloc[-lookback:].max())
            if recent_peak >= peak_threshold and (recent_peak - adx) >= 10:
                score -= 3

    total = max(0, min(score, config.TECHNICAL_WEIGHT))
    return TechnicalBreakdown(total, rsi_pts, macd_pts, bb_pts, sr_pts, vwap_pts)


# ---------------------------------------------------------------------------
# Pattern scoring
# ---------------------------------------------------------------------------

def detect_candlestick_pattern(df: pd.DataFrame, tier: str) -> tuple[int, Optional[str]]:
    """Detect bullish candlestick patterns and return (bonus_pts, pattern_name).

    Patterns and their bonus points:
    - Bullish engulfing : +8 pts — strongest single-session reversal
    - Inside bar        : +6 pts — tight consolidation, buyers winning (close in top half)
    - Hammer            : +6 pts — rejection of lower prices, tail bounce
    - Morning star      : +6 pts — 3-candle reversal (medium/long tiers only)
    - Doji at support   : +4 pts — indecision at key level, potential bounce

    Only the highest-scoring pattern is returned (no stacking).
    Returns (0, None) if no pattern detected or df is too short.
    """
    if df is None or len(df) < 3:
        return 0, None

    c0 = df.iloc[-1]   # latest (completed) candle
    c1 = df.iloc[-2]   # previous candle
    c2 = df.iloc[-3]   # two candles ago

    o0, h0, l0, cl0 = float(c0['Open']), float(c0['High']), float(c0['Low']), float(c0['Close'])
    o1, h1, l1, cl1 = float(c1['Open']), float(c1['High']), float(c1['Low']), float(c1['Close'])
    o2, cl2 = float(c2['Open']), float(c2['Close'])

    range0 = h0 - l0
    body0  = abs(cl0 - o0)
    lower_wick0 = min(o0, cl0) - l0

    range1 = h1 - l1
    body1  = abs(cl1 - o1)

    candidates = []

    # --- Inside bar (bullish bias) ---
    # Today's range fits inside yesterday's range + close in top half = buyers winning
    # Overnight gap-up likely if buyers control the tight range into close
    if h0 <= h1 and l0 >= l1 and range0 > 0 and cl0 > (h0 + l0) / 2:
        candidates.append((6, "Inside bar"))

    # --- Bullish Engulfing ---
    # Previous candle bearish, current candle bullish and body engulfs previous body
    if (cl1 < o1                    # prev bearish
            and cl0 > o0            # curr bullish
            and o0 <= cl1           # curr opens at or below prev close
            and cl0 >= o1):         # curr closes at or above prev open
        candidates.append((8, "Bullish engulfing"))

    # --- Hammer ---
    # Lower wick > 60% of range, small body (< 30%), candle is bullish or neutral
    if (range0 > 0
            and lower_wick0 / range0 > 0.6
            and body0 / range0 < 0.3
            and cl0 >= o0):         # bullish/neutral close (not a hanging man)
        candidates.append((6, "Hammer"))

    # --- Morning Star (3-candle, medium/long tiers only) ---
    # c2 bearish, c1 small body (indecision), c0 bullish and closes > midpoint of c2
    if tier in ("medium", "long"):
        c2_bearish = cl2 < o2
        c1_small   = range1 > 0 and body1 / range1 < 0.3
        c0_bullish = cl0 > o0 and cl0 > (o2 + cl2) / 2
        if c2_bearish and c1_small and c0_bullish:
            candidates.append((6, "Morning star"))

    # --- Doji at support ---
    # Body < 10% of range (indecision) + price near day's low (at support zone)
    if (range0 > 0
            and body0 / range0 < 0.1
            and lower_wick0 / range0 > 0.4):   # significant lower wick = tested support
        candidates.append((4, "Doji at support"))

    if not candidates:
        return 0, None

    # Return only the highest-scoring pattern
    candidates.sort(key=lambda x: x[0], reverse=True)
    return candidates[0]


def _detect_bearish_pattern(
    df: pd.DataFrame,
    current_price: float,
    resistance: float,
    volume_spike: float = 0.0,
) -> tuple[int, Optional[str]]:
    """Detect bearish reversal candles. Returns (penalty_pts, pattern_name).

    Shooting star and bearish engulfing after prior uptrend signal rejection at resistance.
    Penalties are negative. Returns (0, None) if no pattern or conditions not met.

    Definitions per Nison / Bulkowski:
    - Shooting star: upper wick >= 2x body, body < 30% range, lower wick < 20% range
    - Bearish engulfing: prev bullish, curr bearish, curr body engulfs prev body
    Both require prior uptrend (3+ rising closes). Shooting star near resistance only.
    """
    if df is None or len(df) < 4:
        return 0, None

    c0, c1, c2, c3 = df.iloc[-1], df.iloc[-2], df.iloc[-3], df.iloc[-4]
    o0, h0, l0, cl0 = float(c0['Open']), float(c0['High']), float(c0['Low']), float(c0['Close'])
    o1, cl1 = float(c1['Open']), float(c1['Close'])
    cl2, cl3 = float(c2['Close']), float(c3['Close'])

    range0 = h0 - l0
    body0 = abs(cl0 - o0)
    upper_wick0 = h0 - max(o0, cl0)
    lower_wick0 = min(o0, cl0) - l0

    # Prior uptrend: at least 3 of last 3 closes rising
    prior_uptrend = cl1 > cl2 > cl3

    if not prior_uptrend:
        return 0, None

    # --- Shooting star (near resistance only) ---
    near_resistance = resistance > 0 and (resistance - current_price) / resistance < 0.03
    if near_resistance and range0 > 0 and body0 > 0:
        if (upper_wick0 >= 2 * body0
                and body0 < 0.30 * range0
                and lower_wick0 < 0.20 * range0):
            # NSE: require volume confirmation on F&O stocks (volume_spike >= 1.0)
            if volume_spike is None or volume_spike <= 0 or volume_spike >= 1.0:
                return -3, "Shooting star"

    # --- Bearish engulfing (no resistance proximity required) ---
    if cl1 > o1 and cl0 < o0 and o0 >= cl1 and cl0 <= o1:
        return -4, "Bearish engulfing"

    return 0, None


def calculate_pattern_score(
    stock: Stock,
    indicators_data: pd.Series,
    support: float,
    resistance: float,
    df: pd.DataFrame = None,
    tier: str = "short",
) -> tuple[int, float, Optional[str]]:
    """Calculate pattern/setup score (0-PATTERN_WEIGHT = 20 pts).

    Split: up to 8 pts S/R proximity + 8 pts trend alignment + up to 8 pts
    candlestick pattern bonus (total capped at PATTERN_WEIGHT).

    Close position is computed for display only — scoring moved to volume bucket
    where it already acts as a multiplier (removing double-count).

    Trend alignment uses EMA stack (not SMA) to avoid double-counting with
    Bollinger Bands in technical score (BB middle = SMA20):
    - EMA20 > EMA50 → +4 pts (trend direction confirmed)
    - Price > EMA20  → +4 pts (price riding momentum)
    - Long tier: EMA20 < EMA50 → −4 pts penalty (bearish EMA cross)

    Returns:
        Tuple of (score, close_position_value, detected_pattern_name)
    """
    current_price = stock.current_price

    # --- Close position (display only — not scored here) ---
    # Volume spike score already uses this as a multiplier; scoring it here
    # would double-count the same signal across two buckets.
    if df is not None and not df.empty:
        close_pos = calculate_close_position(df)
    else:
        day_range = stock.day_high - stock.day_low
        if day_range > 0:
            close_pos = (current_price - stock.day_low) / day_range
        else:
            close_pos = 0.5

    # --- S/R proximity scoring (up to 8 pts) ---
    # Measures entry quality: buying near support = good risk/reward.
    # Buying near resistance = bad risk/reward (limited upside, potential rejection).
    sr_score = 0
    if support > 0:
        dist_to_support = (current_price - support) / support
        if dist_to_support >= 0:
            if dist_to_support < 0.01:       # at/just above support
                sr_score += 8
            elif dist_to_support < 0.02:     # nearby above support
                sr_score += 4
        elif dist_to_support >= -0.01:       # shallow dip — zone bounce possible
            sr_score += 2
        elif dist_to_support < -0.02:        # real breakdown
            sr_score -= 3
    if resistance > 0 and current_price < resistance:
        dist_to_resistance = (resistance - current_price) / current_price
        if dist_to_resistance < 0.01:        # hugging resistance
            sr_score -= 4
        elif dist_to_resistance < 0.02:      # approaching resistance
            sr_score -= 2

    # --- Trend alignment scoring (8 pts of 20) ---
    # Uses EMA stack (not SMA) to avoid double-counting with Bollinger Bands in
    # technical score. BB middle = SMA20; EMA is a different, faster signal.
    # EMA20 > EMA50 = trend direction. Price > EMA20 = momentum confirmation.
    trend_score = 0
    _e20 = indicators_data.get('EMA_20')
    ema_20 = None if (_e20 is None or pd.isna(_e20)) else float(_e20)

    # Compute EMA50 from df (not pre-computed in indicators_data)
    ema_50 = None
    if df is not None and len(df) >= 52:
        ema_50_series = indicators.calculate_ema(df['Close'], 50)
        _e50 = ema_50_series.iloc[-1]
        ema_50 = None if pd.isna(_e50) else float(_e50)

    # EMA direction: is fast MA above slow MA? (trend pointing up)
    if ema_20 is not None and ema_50 is not None:
        if ema_20 > ema_50:
            trend_score += 4   # EMAs aligned bullish — uptrend confirmed
        elif tier == "long":
            trend_score -= 4   # EMA bearish cross = avoid for long holds

    # Price vs EMA20: is price riding above fast MA? (momentum active)
    if ema_20 is not None and current_price > ema_20:
        trend_score += 4

    # --- Candlestick pattern bonus (up to 8 pts) ---
    candle_bonus, detected_pattern = detect_candlestick_pattern(df, tier)

    # --- Bearish reversal penalty ---
    bearish_pts, bearish_name = _detect_bearish_pattern(
        df, current_price, resistance, volume_spike=getattr(stock, 'volume_spike', 0.0)
    )
    if bearish_pts < 0:
        candle_bonus += bearish_pts
        detected_pattern = bearish_name

    total = max(0, sr_score + trend_score + candle_bonus)
    return min(total, config.PATTERN_WEIGHT), close_pos, detected_pattern


# ---------------------------------------------------------------------------
# Unified BTST scoring pipeline
# ---------------------------------------------------------------------------

class BTSTScoreResult(NamedTuple):
    confidence: int
    delivery_available: bool
    vol: VolumeBreakdown
    mom: MomentumBreakdown
    tech: TechnicalBreakdown
    pattern_score: int
    close_pos: float
    detected_pattern: Optional[str]


def score_btst(
    stock: "Stock",
    df: pd.DataFrame,
    completed_row: pd.Series,
    completed_df: pd.DataFrame,
    tier: str,
    delivery_pct: Optional[float],
    delivery_zscore: Optional[float],
    rs_value: Optional[float],
    rs_delta_1d: Optional[float],
    futures_premium: Optional[float],
    consolidation_breakout: bool,
    support: float,
    resistance: float,
    period_rsi: Optional[float],
    regime: str,
    symbol: str,
) -> BTSTScoreResult:
    """Single BTST scoring pipeline — called by both live screener and sim."""
    vol = calculate_volume_score_btst(
        stock, completed_row, df, tier, delivery_pct, symbol,
        delivery_zscore=delivery_zscore, price_change=stock.change_percent,
    )
    mom = calculate_momentum_score(
        stock, completed_row, df, tier, rs_value=rs_value,
        futures_premium=futures_premium, consolidation_breakout=consolidation_breakout,
        rs_delta_1d=rs_delta_1d, regime=regime,
    )
    tech = calculate_technical_score(
        completed_row, support, resistance, tier, period_rsi, df=df, regime=regime,
    )
    pattern_score, close_pos, detected_pattern = calculate_pattern_score(
        stock, completed_row, support, resistance, df=completed_df, tier=tier,
    )
    confidence = min(vol.total + mom.total + tech.total + pattern_score, 100)
    return BTSTScoreResult(
        confidence, delivery_pct is not None, vol, mom, tech, pattern_score, close_pos, detected_pattern,
    )
