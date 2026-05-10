"""Swing mode scoring functions (7-15d holds).

Entry thesis: pullback to EMA20 within an EMA50 uptrend, MACD histogram turning
positive, RSI 40-50 (room to move). Technical structure is the primary filter;
volume confirms but single-day spikes matter less than accumulation pattern.

Weights: Technical 40%, Momentum 25%, Volume 20%, Pattern 15%.
"""

from typing import Optional, Tuple

import pandas as pd

from src.core.models import Stock
from src.core import indicators
from src.core.indicators import calculate_close_position
from src.core.scoring import calculate_volume_accumulation_score
import config


# ---------------------------------------------------------------------------
# Volume scoring  (max = SWING_VOLUME_WEIGHT = 20)
# ---------------------------------------------------------------------------

def calculate_swing_volume_score(
    stock: Stock,
    indicators_data: pd.Series,
    df: pd.DataFrame,
    delivery_pct: Optional[float] = None,
    delivery_zscore: Optional[float] = None,
) -> Tuple[int, bool, int]:
    """Volume score for swing mode.

    Accumulation pattern (5-day up/down volume ratio) is primary.
    Single-day spike is secondary confirmation.
    Delivery still valued but max is smaller (SWING_VOLUME_WEIGHT // 2 = 10).

    Returns:
        (total_volume_score, delivery_available, delivery_sub_score)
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
    return total, delivery_available, delivery_score


# ---------------------------------------------------------------------------
# Momentum scoring  (max = SWING_MOMENTUM_WEIGHT = 25)
# ---------------------------------------------------------------------------

def calculate_swing_momentum_score(
    stock: Stock,
    indicators_data: pd.Series,
    df: pd.DataFrame = None,
    rs_value: Optional[float] = None,
    consolidation_breakout: bool = False,
) -> int:
    """Momentum score for swing mode.

    5-day trend is primary (50% of max). Single-day ATR-normalized move is
    secondary (40%). 60d high proximity gives a continuation bonus.
    A negative 5-day trend is penalised — swing entries need momentum behind them.
    """
    score = 0
    change_percent = stock.change_percent
    current_price  = stock.current_price

    # --- 1-day ATR-normalized move (secondary) ---
    _atr_val = indicators_data.get('ATR')
    atr_val  = None if (_atr_val is None or pd.isna(_atr_val)) else float(_atr_val)

    if atr_val and current_price and current_price > 0:
        atr_pct    = (atr_val / current_price) * 100
        move_ratio = change_percent / atr_pct if atr_pct > 0 else 0
        if 0.5 <= move_ratio <= 1.5:
            score += int(config.SWING_MOMENTUM_WEIGHT * 0.40)   # healthy move
        elif move_ratio > 1.5:
            score += int(config.SWING_MOMENTUM_WEIGHT * 0.20)   # overextended
        elif 0.0 <= move_ratio < 0.5:
            score += int(config.SWING_MOMENTUM_WEIGHT * 0.15)   # mild — pullback day is OK
        elif -0.5 <= move_ratio < 0.0:
            score += int(config.SWING_MOMENTUM_WEIGHT * 0.08)   # small red — minor pullback
    else:
        if 1.0 <= change_percent <= 4.0:
            score += int(config.SWING_MOMENTUM_WEIGHT * 0.40)
        elif 0.0 <= change_percent < 1.0:
            score += int(config.SWING_MOMENTUM_WEIGHT * 0.20)
        elif -1.0 <= change_percent < 0.0:
            score += int(config.SWING_MOMENTUM_WEIGHT * 0.08)

    # --- 5-day trend (primary) ---
    if df is not None and len(df) >= 6:
        five_day_return = (
            float(df['Close'].iloc[-1]) - float(df['Close'].iloc[-6])
        ) / float(df['Close'].iloc[-6]) * 100
        if five_day_return > 3.0:
            score += int(config.SWING_MOMENTUM_WEIGHT * 0.50)
        elif five_day_return > 1.5:
            score += int(config.SWING_MOMENTUM_WEIGHT * 0.35)
        elif five_day_return > 0.0:
            score += int(config.SWING_MOMENTUM_WEIGHT * 0.15)
        elif five_day_return < -2.0:
            score -= int(config.SWING_MOMENTUM_WEIGHT * 0.20)   # 5-day downtrend — bad

    # --- 60d high proximity (continuation bonus) ---
    if df is not None and len(df) >= 60:
        high_60d = float(df['High'].rolling(60).max().iloc[-1])
        pct_from_high = (current_price - high_60d) / high_60d * 100
        if pct_from_high >= -2.0:
            score += int(config.SWING_MOMENTUM_WEIGHT * 0.20)
        elif pct_from_high >= -5.0:
            score += int(config.SWING_MOMENTUM_WEIGHT * 0.10)

    # Consolidation breakout bonus — computed once by caller, passed in
    if consolidation_breakout:
        score += config.CONSOLIDATION_BREAKOUT_BONUS

    # RS vs Nifty adjustment
    if rs_value is not None:
        if rs_value > 3.0:    score += config.RS_SCORE_T3
        elif rs_value > 2.0:  score += config.RS_SCORE_T2
        elif rs_value > 1.0:  score += config.RS_SCORE_T1
        elif rs_value > 0.0:  score += config.RS_SCORE_T0
        elif rs_value < -2.0: score += config.RS_SCORE_NEG2
        elif rs_value < -1.0: score += config.RS_SCORE_NEG1

    return max(0, min(score, config.SWING_MOMENTUM_WEIGHT))


# ---------------------------------------------------------------------------
# Technical scoring  (max = SWING_TECHNICAL_WEIGHT = 40)
# ---------------------------------------------------------------------------

def calculate_swing_technical_score(
    indicators_data: pd.Series,
    support: float,
    resistance: float,
    period_rsi: float = None,
    df: pd.DataFrame = None,
) -> int:
    """Technical score for swing mode.

    Primary signals (in order of weight):
    1. EMA20 pullback within EMA50 uptrend — the core swing setup
    2. RSI21 in 40-50 zone — room to move, not oversold or overbought
    3. BB50 midline position — confirms medium-term trend
    4. MACD histogram turning positive — momentum confirming

    ADX < 20 gates the whole score (choppy market = no swing entry).
    """
    score = 0
    current_price = float(indicators_data['Close'])

    # --- RSI21: 40-50 is the ideal pullback zone for swing entry ---
    _rsi_raw = period_rsi if period_rsi is not None else indicators_data.get('RSI')
    rsi = None if (_rsi_raw is None or pd.isna(_rsi_raw)) else float(_rsi_raw)

    if rsi is not None:
        if 40 <= rsi <= 50:
            score += int(config.SWING_TECHNICAL_WEIGHT * 0.45)  # pullback sweet spot
        elif 50 < rsi <= 60:
            score += int(config.SWING_TECHNICAL_WEIGHT * 0.28)  # trending, acceptable
        elif 35 <= rsi < 40:
            score += int(config.SWING_TECHNICAL_WEIGHT * 0.12)  # oversold — too risky
        elif rsi > 65:
            score -= int(config.SWING_TECHNICAL_WEIGHT * 0.20)  # overbought — avoid entry
        elif rsi < 35:
            score -= int(config.SWING_TECHNICAL_WEIGHT * 0.10)  # deep oversold

    # --- MACD histogram: turning positive = momentum confirms pullback end ---
    _macd_raw     = indicators_data.get('MACD')
    _macd_sig_raw = indicators_data.get('MACD_Signal')
    macd          = None if (_macd_raw is None or pd.isna(_macd_raw)) else float(_macd_raw)
    macd_sig      = None if (_macd_sig_raw is None or pd.isna(_macd_sig_raw)) else float(_macd_sig_raw)

    if macd is not None and macd_sig is not None:
        histogram_positive = macd > macd_sig
        zero_cross = hist_rising_3 = hist_rising_2 = hist_falling = False
        if df is not None and 'MACD_Hist' in df.columns:
            _hist = df['MACD_Hist'].dropna()
            if len(_hist) >= 3:
                h0, h1, h2 = float(_hist.iloc[-1]), float(_hist.iloc[-2]), float(_hist.iloc[-3])
                zero_cross    = h2 < 0 and h1 < 0 and h0 >= 0
                hist_rising_3 = h0 > h1 > h2
                hist_rising_2 = h0 > h1
                hist_falling  = h0 < h1 < h2 and h0 < 0

        if histogram_positive:
            if zero_cross:
                score += int(config.SWING_TECHNICAL_WEIGHT * 0.30)   # fresh crossover
            elif hist_rising_3:
                score += int(config.SWING_TECHNICAL_WEIGHT * 0.27)
            elif hist_rising_2:
                score += int(config.SWING_TECHNICAL_WEIGHT * 0.23)
            else:
                score += int(config.SWING_TECHNICAL_WEIGHT * 0.18)
        else:
            if hist_rising_3:
                score += int(config.SWING_TECHNICAL_WEIGHT * 0.12)   # negative but improving
            elif hist_rising_2:
                score += int(config.SWING_TECHNICAL_WEIGHT * 0.06)
            elif hist_falling:
                score -= int(config.SWING_TECHNICAL_WEIGHT * 0.10)   # deteriorating

    # --- EMA20 pullback within EMA50 uptrend (core swing setup) ---
    _e20 = indicators_data.get('EMA_20')
    _s50 = indicators_data.get('SMA_50')
    ema_20 = None if (_e20 is None or pd.isna(_e20)) else float(_e20)
    sma_50 = None if (_s50 is None or pd.isna(_s50)) else float(_s50)

    if ema_20 is not None and sma_50 is not None:
        pct_from_ema20 = abs(current_price - ema_20) / ema_20
        if pct_from_ema20 <= 0.015 and current_price > sma_50:
            # Price pulling back to EMA20 while above EMA50 — textbook swing setup
            score += int(config.SWING_TECHNICAL_WEIGHT * 0.35)
        elif current_price > ema_20 and current_price > sma_50:
            score += int(config.SWING_TECHNICAL_WEIGHT * 0.18)  # trending above both
        elif current_price < ema_20 and current_price > sma_50:
            score += int(config.SWING_TECHNICAL_WEIGHT * 0.05)  # below EMA20, needs watch
        elif current_price < sma_50:
            score -= int(config.SWING_TECHNICAL_WEIGHT * 0.20)  # broken uptrend
    elif sma_50 is not None:
        if current_price > sma_50:
            score += int(config.SWING_TECHNICAL_WEIGHT * 0.15)
        else:
            score -= int(config.SWING_TECHNICAL_WEIGHT * 0.15)

    # --- BB50 midline: medium-term trend confirmation ---
    if df is not None and len(df) >= 52:
        _, bb50_mid_series, _ = indicators.calculate_bollinger_bands(df['Close'], period=50)
        val = bb50_mid_series.iloc[-1]
        if val is not None and not pd.isna(val):
            bb50_middle = float(val)
            if current_price > bb50_middle * 1.01:
                score += int(config.SWING_TECHNICAL_WEIGHT * 0.20)
            elif current_price > bb50_middle:
                score += int(config.SWING_TECHNICAL_WEIGHT * 0.10)
            else:
                score -= int(config.SWING_TECHNICAL_WEIGHT * 0.15)

    # --- ADX gate: choppy market = no swing signals ---
    _adx_raw = indicators_data.get('ADX')
    adx = None if (_adx_raw is None or pd.isna(_adx_raw)) else float(_adx_raw)
    if adx is not None:
        if adx < 20:
            return 0  # binary gate — swing needs confirmed trend
        if df is not None and "ADX" in df.columns and len(df) >= 6:
            adx_5ago = float(df["ADX"].iloc[-6])
            if adx_5ago < 20 and (adx - adx_5ago) > 2:
                # ADX just crossed 20 — trend freshly confirmed, sweet spot swing entry
                score += 3

    return max(0, min(score, config.SWING_TECHNICAL_WEIGHT))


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

    # Inside bar — tight consolidation, often precedes breakout
    if h0 <= h1 and l0 >= l1:
        candidates.append((3, "Inside bar"))

    # Bullish engulfing
    if cl1 < o1 and cl0 > o0 and o0 <= cl1 and cl0 >= o1:
        candidates.append((3, "Bullish engulfing"))

    # Hammer (rejection of lower prices)
    if range0 > 0 and lower_wick0 / range0 > 0.6 and body0 / range0 < 0.3 and cl0 >= o0:
        candidates.append((2, "Hammer"))

    # Ascending flag: 3 consecutive higher lows + higher closes (continuation)
    if len(df) >= 5:
        lows   = [float(df['Low'].iloc[i])   for i in range(-5, 0)]
        closes = [float(df['Close'].iloc[i]) for i in range(-5, 0)]
        if (all(lows[i] < lows[i + 1]   for i in range(len(lows) - 1)) and
                all(closes[i] < closes[i + 1] for i in range(len(closes) - 1))):
            candidates.append((2, "Ascending flag"))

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

    total = close_score + max(0, trend_score) + candle_bonus
    return min(total, config.SWING_PATTERN_WEIGHT), close_pos, detected_pattern
