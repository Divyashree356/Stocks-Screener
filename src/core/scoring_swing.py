"""Swing mode scoring functions (7-15d holds).

Entry thesis: momentum continuation breakout — stock making new 20d/60d highs
with expanding volume, RSI 55-70 (already trending), SMA50 rising with price
well above it, SMA200 slope positive. Volume confirms participation; high volume
on breakout day is a positive signal (opposite of pullback setup).

Weights: Technical 40%, Momentum 25%, Volume 20%, Pattern 15%.
"""

from typing import Optional, Tuple, NamedTuple

import pandas as pd

from src.core.models import Stock
from src.core import indicators
from src.core.indicators import calculate_close_position
from src.core.scoring import calculate_volume_accumulation_score, _detect_bearish_pattern
import config


class SwingVolumeBreakdown(NamedTuple):
    total: int
    spike_score: int
    accum_score: int
    delivery_score: int
    delivery_available: bool


class SwingTechnicalBreakdown(NamedTuple):
    total: int
    rsi_pts: int     # RSI trending zone (55-70)
    macd_pts: int    # MACD histogram positive + rising
    ema_pts: int     # SMA50 rising slope + price above
    bb50_pts: int    # SMA200 slope (structural trend)


class SwingMomentumBreakdown(NamedTuple):
    total: int
    atr_pts: int      # ATR-normalized 1d move (strong breakout day = good)
    trend5d_pts: int  # 5-day trend strength
    high60_pts: int   # 60d high proximity (primary breakout signal)
    cb_pts: int       # consolidation breakout bonus
    rs_pts: int       # RS vs Nifty adjustment


# ---------------------------------------------------------------------------
# Volume scoring  (max = SWING_VOLUME_WEIGHT = 20)
# ---------------------------------------------------------------------------

def calculate_swing_volume_score(
    stock: Stock,
    indicators_data: pd.Series,
    df: pd.DataFrame,
    delivery_pct: Optional[float] = None,
    delivery_zscore: Optional[float] = None,
) -> SwingVolumeBreakdown:
    """Volume score for swing mode.

    Accumulation pattern (5-day up/down volume ratio) is primary.
    Single-day spike is secondary confirmation.
    Delivery still valued but max is smaller (SWING_VOLUME_WEIGHT // 2 = 10).

    Returns:
        SwingVolumeBreakdown(total, spike_score, accum_score, delivery_score, delivery_available)
    """
    spike_max    = config.SWING_VOLUME_WEIGHT // 2   # 10 pts
    delivery_max = config.SWING_VOLUME_WEIGHT // 2   # 10 pts

    # --- Spike score ---
    _vs = indicators_data.get('Volume_Spike')
    vol_spike = float(_vs) if _vs is not None and not pd.isna(_vs) else 1.0

    if vol_spike > 2.5:
        spike_score = spike_max
    elif vol_spike > 2.0:
        spike_score = int(spike_max * 0.7)
    elif vol_spike > 1.5:
        spike_score = int(spike_max * 0.4)
    elif vol_spike > 1.0:
        spike_score = int(spike_max * 0.2)
    else:
        spike_score = 0

    # Close-near-high qualifier (same logic as BTST spike scoring)
    day_range = stock.day_high - stock.day_low
    if day_range > 0:
        close_pos = (stock.current_price - stock.day_low) / day_range
        if close_pos < 0.5:
            spike_score = int(spike_score * 0.5)

    # --- Accumulation score (5-day lookback for swing) ---
    accum_score = calculate_volume_accumulation_score(df, "medium")  # 0-10 pts

    # --- Delivery score (rescaled to swing max) ---
    delivery_available = delivery_pct is not None
    if delivery_available:
        if delivery_zscore is not None:
            # Z-score path: contextual vs stock's own baseline
            if delivery_zscore > config.DELIVERY_ZSCORE_HIGH:
                delivery_score = delivery_max
            elif delivery_zscore > config.DELIVERY_ZSCORE_MID:
                delivery_score = int(delivery_max * 0.60)
            elif delivery_zscore > config.DELIVERY_ZSCORE_LOW:
                delivery_score = int(delivery_max * 0.30)
            else:
                delivery_score = 0
        else:
            # Fixed absolute threshold fallback
            if delivery_pct >= config.DELIVERY_HIGH_THRESHOLD:
                delivery_score = delivery_max
            elif delivery_pct >= config.DELIVERY_MID_THRESHOLD:
                delivery_score = int(delivery_max * 0.67)
            elif delivery_pct >= config.DELIVERY_LOW_THRESHOLD:
                delivery_score = int(delivery_max * 0.33)
            else:
                delivery_score = 0
    else:
        delivery_score = 0

    total = min(spike_score + accum_score + delivery_score, config.SWING_VOLUME_WEIGHT)
    return SwingVolumeBreakdown(total, spike_score, accum_score, delivery_score, delivery_available)


# ---------------------------------------------------------------------------
# Momentum scoring  (max = SWING_MOMENTUM_WEIGHT = 25)
# ---------------------------------------------------------------------------

def calculate_swing_momentum_score(
    stock: Stock,
    indicators_data: pd.Series,
    df: pd.DataFrame = None,
    rs_value: Optional[float] = None,
    consolidation_breakout: bool = False,
    regime: str = "unknown",
) -> SwingMomentumBreakdown:
    """Momentum score for swing mode (momentum continuation thesis).

    60d high proximity is PRIMARY (40% of max) — breakout needs price near new highs.
    5-day trend is secondary (35% of max) — needs positive momentum behind entry.
    1-day ATR move: strong moves (>1.5× ATR) = GOOD for breakout (not overextended).
    Returns SwingMomentumBreakdown(total, atr_pts, trend5d_pts, high60_pts, cb_pts, rs_pts).
    """
    score = 0
    atr_pts = trend5d_pts = high60_pts = cb_pts = rs_pts = 0
    change_percent = stock.change_percent
    current_price  = stock.current_price

    # --- 60d high proximity: PRIMARY signal for breakout thesis ---
    # Stock at/near 60d high = breakout candidate; far below = no catalyst
    if df is not None and len(df) >= 60:
        high_60d = float(df['High'].rolling(60).max().iloc[-1])
        if high_60d > 0:
            pct_from_high = (current_price - high_60d) / high_60d * 100
            if pct_from_high >= -1.0:
                high60_pts = int(config.SWING_MOMENTUM_WEIGHT * 0.40)   # at/above 60d high
            elif pct_from_high >= -3.0:
                high60_pts = int(config.SWING_MOMENTUM_WEIGHT * 0.28)   # approaching
            elif pct_from_high >= -7.0:
                high60_pts = int(config.SWING_MOMENTUM_WEIGHT * 0.10)   # in range
            elif pct_from_high < -15.0:
                high60_pts = -int(config.SWING_MOMENTUM_WEIGHT * 0.10)  # too far — no catalyst
        score += high60_pts

    # --- 5-day trend: momentum must be behind the entry ---
    # Breakout needs positive 5d trend. Flat or negative = entry too early.
    if df is not None and len(df) >= 6:
        five_day_return = (
            float(df['Close'].iloc[-1]) - float(df['Close'].iloc[-6])
        ) / float(df['Close'].iloc[-6]) * 100
        if five_day_return > 4.0:
            trend5d_pts = int(config.SWING_MOMENTUM_WEIGHT * 0.35)   # strong momentum
        elif five_day_return > 2.0:
            trend5d_pts = int(config.SWING_MOMENTUM_WEIGHT * 0.25)   # healthy
        elif five_day_return > 0.5:
            trend5d_pts = int(config.SWING_MOMENTUM_WEIGHT * 0.12)   # mild positive
        elif -1.0 <= five_day_return <= 0.5:
            trend5d_pts = 0                                            # flat — wait
        elif five_day_return < -1.0:
            trend5d_pts = -int(config.SWING_MOMENTUM_WEIGHT * 0.25)  # downtrend — wrong direction
        score += trend5d_pts

    # --- 1-day ATR-normalized move: strong move = good for breakout ---
    # For breakout thesis, >1.5× ATR is a STRONG signal (not overextended).
    _atr_val = indicators_data.get('ATR')
    atr_val  = None if (_atr_val is None or pd.isna(_atr_val)) else float(_atr_val)

    if atr_val and current_price and current_price > 0:
        atr_pct    = (atr_val / current_price) * 100
        move_ratio = change_percent / atr_pct if atr_pct > 0 else 0
        if move_ratio > 1.5:
            atr_pts = int(config.SWING_MOMENTUM_WEIGHT * 0.25)   # strong breakout move
        elif move_ratio >= 0.5:
            atr_pts = int(config.SWING_MOMENTUM_WEIGHT * 0.15)   # healthy move
        elif move_ratio >= 0.0:
            atr_pts = int(config.SWING_MOMENTUM_WEIGHT * 0.05)   # flat — weak
        elif move_ratio >= -0.5:
            atr_pts = -int(config.SWING_MOMENTUM_WEIGHT * 0.08)  # small red
        else:
            atr_pts = -int(config.SWING_MOMENTUM_WEIGHT * 0.15)  # significant red day
    else:
        if change_percent > 2.0:
            atr_pts = int(config.SWING_MOMENTUM_WEIGHT * 0.25)
        elif change_percent >= 0.5:
            atr_pts = int(config.SWING_MOMENTUM_WEIGHT * 0.15)
        elif change_percent < -1.0:
            atr_pts = -int(config.SWING_MOMENTUM_WEIGHT * 0.15)
    score += atr_pts

    # Consolidation breakout bonus — computed once by caller, passed in
    # Gate: CB only fires when NOT already at 60d high (same event, double-count otherwise)
    at_60d_high = high60_pts > 0
    if consolidation_breakout and not at_60d_high:
        cb_pts = config.CONSOLIDATION_BREAKOUT_BONUS
        score += cb_pts

    # RSI slope bonus: rising RSI in sideways/bear = genuine stock-level momentum
    if regime in ("sideways", "bear"):
        _rsi_slope = indicators_data.get("RSI_Slope")
        if _rsi_slope is not None and not pd.isna(_rsi_slope) and float(_rsi_slope) > 3.0:
            score += 3

    # RS vs Nifty adjustment
    if rs_value is not None:
        if rs_value > 3.0:    rs_pts = config.RS_SCORE_T3
        elif rs_value > 2.0:  rs_pts = config.RS_SCORE_T2
        elif rs_value > 1.0:  rs_pts = config.RS_SCORE_T1
        elif rs_value > 0.0:  rs_pts = config.RS_SCORE_T0
        elif rs_value < -2.0: rs_pts = config.RS_SCORE_NEG2
        elif rs_value < -1.0: rs_pts = config.RS_SCORE_NEG1
        score += rs_pts

    total = max(0, min(score, config.SWING_MOMENTUM_WEIGHT))
    return SwingMomentumBreakdown(total, atr_pts, trend5d_pts, high60_pts, cb_pts, rs_pts)


# ---------------------------------------------------------------------------
# Technical scoring  (max = SWING_TECHNICAL_WEIGHT = 40)
# ---------------------------------------------------------------------------

def calculate_swing_technical_score(
    indicators_data: pd.Series,
    support: float,
    resistance: float,
    period_rsi: float = None,
    df: pd.DataFrame = None,
) -> SwingTechnicalBreakdown:
    """Technical score for swing mode (momentum continuation thesis).

    Primary signals:
    1. RSI 55-70 — stock already trending, not deep pullback
    2. SMA50 rising + price well above it — medium-term uptrend confirmed
    3. SMA200 slope positive — structural bull trend
    4. MACD histogram positive + rising — momentum confirming

    ADX < 20 gates the whole score (no trend = no breakout setup).
    Returns SwingTechnicalBreakdown(total, rsi_pts, macd_pts, ema_pts, bb50_pts).
    """
    score = 0
    rsi_pts = macd_pts = ema_pts = bb50_pts = 0
    current_price = float(indicators_data['Close'])

    # --- RSI: 55-70 = trending zone ideal for momentum continuation ---
    # >75 = overbought (too extended for entry); <50 = not trending (wrong setup)
    _rsi_raw = period_rsi if period_rsi is not None else indicators_data.get('RSI')
    rsi = None if (_rsi_raw is None or pd.isna(_rsi_raw)) else float(_rsi_raw)

    if rsi is not None:
        if 55 <= rsi <= 65:
            rsi_pts = int(config.SWING_TECHNICAL_WEIGHT * 0.45)   # ideal trending zone
        elif 65 < rsi <= 75:
            rsi_pts = int(config.SWING_TECHNICAL_WEIGHT * 0.25)   # extended but trending
        elif 50 <= rsi < 55:
            rsi_pts = int(config.SWING_TECHNICAL_WEIGHT * 0.15)   # just entering trend
        elif rsi > 75:
            rsi_pts = -int(config.SWING_TECHNICAL_WEIGHT * 0.15)  # overbought — risk of reversal
        elif 40 <= rsi < 50:
            rsi_pts = -int(config.SWING_TECHNICAL_WEIGHT * 0.15)  # not trending — wrong setup
        elif rsi < 40:
            rsi_pts = -int(config.SWING_TECHNICAL_WEIGHT * 0.25)  # downtrend — hard pass
        score += rsi_pts

    # --- MACD histogram: positive + rising confirms momentum ---
    _macd_raw     = indicators_data.get('MACD')
    _macd_sig_raw = indicators_data.get('MACD_Signal')
    macd          = None if (_macd_raw is None or pd.isna(_macd_raw)) else float(_macd_raw)
    macd_sig      = None if (_macd_sig_raw is None or pd.isna(_macd_sig_raw)) else float(_macd_sig_raw)

    if macd is not None and macd_sig is not None:
        histogram_positive = macd > macd_sig
        hist_rising_3 = hist_rising_2 = hist_falling = False
        if df is not None and 'MACD_Hist' in df.columns:
            _hist = df['MACD_Hist'].dropna()
            if len(_hist) >= 3:
                h0, h1, h2 = float(_hist.iloc[-1]), float(_hist.iloc[-2]), float(_hist.iloc[-3])
                hist_rising_3 = h0 > h1 > h2
                hist_rising_2 = h0 > h1
                hist_falling  = h0 < h1 < h2 and h0 < 0

        if histogram_positive:
            if hist_rising_3:
                macd_pts = int(config.SWING_TECHNICAL_WEIGHT * 0.30)   # positive and accelerating
            elif hist_rising_2:
                macd_pts = int(config.SWING_TECHNICAL_WEIGHT * 0.25)
            else:
                macd_pts = int(config.SWING_TECHNICAL_WEIGHT * 0.18)   # positive but flat
        else:
            if hist_rising_3:
                macd_pts = int(config.SWING_TECHNICAL_WEIGHT * 0.08)   # negative but improving
            elif hist_falling:
                macd_pts = -int(config.SWING_TECHNICAL_WEIGHT * 0.15)  # deteriorating
        score += macd_pts

    # --- SMA50 rising + price well above it (momentum continuation requires uptrend) ---
    # Price must be meaningfully above SMA50 (>2%), and SMA50 itself must be rising.
    _s50 = indicators_data.get('SMA_50')
    sma_50 = None if (_s50 is None or pd.isna(_s50)) else float(_s50)

    if sma_50 is not None and sma_50 > 0:
        pct_above_sma50 = (current_price - sma_50) / sma_50 * 100

        # Check SMA50 slope (rising = uptrend intact)
        sma50_rising = False
        if df is not None and len(df) >= 61:
            sma50_series = df['Close'].rolling(50).mean()
            _s50_10ago = sma50_series.iloc[-11]
            if not pd.isna(_s50_10ago):
                sma50_rising = sma_50 > float(_s50_10ago)

        if pct_above_sma50 > 5.0 and sma50_rising:
            ema_pts = int(config.SWING_TECHNICAL_WEIGHT * 0.35)   # strong uptrend — ideal
        elif pct_above_sma50 > 2.0 and sma50_rising:
            ema_pts = int(config.SWING_TECHNICAL_WEIGHT * 0.22)   # uptrend confirmed
        elif pct_above_sma50 > 0 and sma50_rising:
            ema_pts = int(config.SWING_TECHNICAL_WEIGHT * 0.10)   # above but marginal
        elif pct_above_sma50 > 0 and not sma50_rising:
            ema_pts = int(config.SWING_TECHNICAL_WEIGHT * 0.05)   # above but SMA50 flat/falling
        else:
            ema_pts = -int(config.SWING_TECHNICAL_WEIGHT * 0.25)  # below SMA50 — broken trend
        score += ema_pts

    # --- SMA200 slope: structural bull trend gate ---
    # Rising SMA200 = long-term bull; flat = neutral; falling = structural bear
    if df is not None and len(df) >= 220:
        sma200_series = df['Close'].rolling(200).mean()
        sma200_now = sma200_series.iloc[-1]
        sma200_20ago = sma200_series.iloc[-21] if len(sma200_series) >= 21 else None
        if sma200_now is not None and not pd.isna(sma200_now):
            sma200_now_f = float(sma200_now)
            if sma200_20ago is not None and not pd.isna(sma200_20ago):
                slope_pct = (sma200_now_f - float(sma200_20ago)) / float(sma200_20ago) * 100
                if slope_pct > 1.0:
                    bb50_pts = int(config.SWING_TECHNICAL_WEIGHT * 0.20)   # strong structural bull
                elif slope_pct > 0.2:
                    bb50_pts = int(config.SWING_TECHNICAL_WEIGHT * 0.12)   # gentle upslope
                elif slope_pct > -0.2:
                    bb50_pts = 0                                             # flat — neutral
                elif slope_pct > -1.0:
                    bb50_pts = -int(config.SWING_TECHNICAL_WEIGHT * 0.10)  # declining
                else:
                    bb50_pts = -int(config.SWING_TECHNICAL_WEIGHT * 0.20)  # structural bear
            elif current_price > sma200_now_f:
                bb50_pts = int(config.SWING_TECHNICAL_WEIGHT * 0.10)       # above SMA200, no slope data
            else:
                bb50_pts = -int(config.SWING_TECHNICAL_WEIGHT * 0.15)      # below SMA200
            score += bb50_pts

    # --- ADX gate: no trend = no breakout setup ---
    _adx_raw = indicators_data.get('ADX')
    adx = None if (_adx_raw is None or pd.isna(_adx_raw)) else float(_adx_raw)
    if adx is not None:
        if adx < 20:
            return SwingTechnicalBreakdown(0, rsi_pts, macd_pts, ema_pts, bb50_pts)
        if df is not None and "ADX" in df.columns and len(df) >= 6:
            adx_5ago = float(df["ADX"].iloc[-6])
            if adx_5ago < 20 and (adx - adx_5ago) > 2:
                # ADX just crossed 20 — trend freshly confirmed, breakout entry sweet spot
                score += 3
                ema_pts += 3

    # --- ADX slope: trend exhaustion penalty ---
    # Falling ADX from strong peak = distribution phase risk on 7-15d hold
    if adx is not None and adx > 20 and df is not None and "ADX" in df.columns:
        adx_series = df["ADX"].dropna()
        if len(adx_series) >= 10:
            recent_peak = float(adx_series.iloc[-10:].max())
            if recent_peak >= 35 and (recent_peak - adx) >= 10:
                score -= 3

    total = max(0, min(score, config.SWING_TECHNICAL_WEIGHT))
    return SwingTechnicalBreakdown(total, rsi_pts, macd_pts, ema_pts, bb50_pts)


# ---------------------------------------------------------------------------
# Pattern scoring  (max = SWING_PATTERN_WEIGHT = 15)
# ---------------------------------------------------------------------------

def _detect_swing_candlestick(df: pd.DataFrame) -> Tuple[int, Optional[str]]:
    """Detect swing-specific candlestick patterns.

    Inside bar and ascending flag are the highest-value swing setups.
    Also detects bullish engulfing and hammer (same as BTST but with swing context).
    """
    if df is None or len(df) < 3:
        return 0, None

    c0 = df.iloc[-1]
    c1 = df.iloc[-2]

    o0, h0, l0, cl0 = float(c0['Open']), float(c0['High']), float(c0['Low']), float(c0['Close'])
    o1, h1, l1, cl1 = float(c1['Open']), float(c1['High']), float(c1['Low']), float(c1['Close'])

    range0 = h0 - l0
    body0  = abs(cl0 - o0)
    lower_wick0 = min(o0, cl0) - l0

    candidates = []

    # Inside bar — tight consolidation with bullish bias
    # Direction filter: close must be in top half of inside bar range
    # (buyers winning the tight battle = likely bullish breakout)
    if h0 <= h1 and l0 >= l1 and range0 > 0 and cl0 > (h0 + l0) / 2:
        candidates.append((3, "Inside bar"))

    # Bullish engulfing
    if cl1 < o1 and cl0 > o0 and o0 <= cl1 and cl0 >= o1:
        candidates.append((3, "Bullish engulfing"))

    # Hammer (rejection of lower prices)
    if range0 > 0 and lower_wick0 / range0 > 0.6 and body0 / range0 < 0.3 and cl0 >= o0:
        candidates.append((2, "Hammer"))

    # Ascending flag detection moved to screener.py (detect_ascending_flag) —
    # multi-bar structural pattern needs full df + regime context, not candlestick scope.

    if not candidates:
        return 0, None

    candidates.sort(key=lambda x: x[0], reverse=True)
    return candidates[0]


def calculate_swing_pattern_score(
    stock: Stock,
    indicators_data: pd.Series,
    support: float,
    resistance: float,
    df: pd.DataFrame = None,
) -> Tuple[int, float, Optional[str]]:
    """Pattern/setup score for swing mode (0-SWING_PATTERN_WEIGHT = 15).

    Split: 6 pts close position + 6 pts SMA50/EMA20 trend alignment + 3 pts candle bonus.
    SMA50 alignment carries more weight than in BTST (structural trend matters more).

    Returns:
        (score, close_position_value, detected_pattern_name)
    """
    current_price = stock.current_price
    close_max = 6
    trend_max = 6

    # --- Close position (6 pts) ---
    if df is not None and not df.empty:
        close_pos = calculate_close_position(df)
    else:
        day_range = stock.day_high - stock.day_low
        close_pos = (current_price - stock.day_low) / day_range if day_range > 0 else 0.5

    if close_pos >= 0.75:
        close_score = close_max
    elif close_pos >= 0.5:
        close_score = int(close_max * 0.67)
    elif close_pos >= 0.3:
        close_score = int(close_max * 0.33)
    else:
        close_score = 0

    # --- Trend alignment (6 pts): SMA50 primary, EMA20 secondary ---
    _s50 = indicators_data.get('SMA_50')
    _e20 = indicators_data.get('EMA_20')
    sma_50 = None if (_s50 is None or pd.isna(_s50)) else float(_s50)
    ema_20 = None if (_e20 is None or pd.isna(_e20)) else float(_e20)

    trend_score = 0
    if sma_50 is not None:
        if current_price > sma_50:
            trend_score += 4
        else:
            trend_score -= 3   # below SMA50 = broken medium-term trend
    if ema_20 is not None and current_price > ema_20:
        trend_score += 2

    # --- Candlestick bonus (up to 3 pts) ---
    candle_bonus, detected_pattern = _detect_swing_candlestick(df)

    # --- Bearish reversal penalty ---
    bearish_pts, bearish_name = _detect_bearish_pattern(
        df, current_price, resistance, volume_spike=getattr(stock, 'volume_spike', 0.0)
    )
    if bearish_pts < 0:
        candle_bonus += bearish_pts
        detected_pattern = bearish_name

    total = max(0, close_score + trend_score + candle_bonus)
    return min(total, config.SWING_PATTERN_WEIGHT), close_pos, detected_pattern
