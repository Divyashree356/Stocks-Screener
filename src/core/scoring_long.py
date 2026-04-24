"""Long/positional mode scoring functions (20-30d holds).

Entry thesis: breakout above SMA200 or 52-week high, strong confirmed trend
(ADX > 30), RSI in 50-70 range. Fundamentals quality matters for 20-30d holds;
institutional accumulation is more important than single-day volume spikes.

Weights: Technical 35%, Fundamentals 30%, Momentum 20%, Volume 15%.
"""

from typing import Optional, Tuple

import pandas as pd

from src.core.models import Stock
from src.core.scoring import calculate_volume_accumulation_score
import config


# ---------------------------------------------------------------------------
# Volume scoring  (max = LONG_VOLUME_WEIGHT = 15)
# ---------------------------------------------------------------------------

def calculate_long_volume_score(
    stock: Stock,
    indicators_data: pd.Series,
    df: pd.DataFrame,
) -> int:
    """Volume score for long mode.

    Institutional accumulation (5-day up/down volume ratio) is primary.
    Single-day spike is secondary — positional trades need sustained buying, not spikes.
    """
    accum_max = int(config.LONG_VOLUME_WEIGHT * 0.67)          # 10 pts
    spike_max = config.LONG_VOLUME_WEIGHT - accum_max           # 5 pts

    accum_score = min(calculate_volume_accumulation_score(df, "long"), accum_max)

    _vs = indicators_data.get('Volume_Spike')
    vol_spike = float(_vs) if _vs is not None and not pd.isna(_vs) else 1.0

    if vol_spike > 2.0:
        spike_score = spike_max
    elif vol_spike > 1.5:
        spike_score = int(spike_max * 0.6)
    elif vol_spike > 1.0:
        spike_score = int(spike_max * 0.3)
    else:
        spike_score = 0

    return min(accum_score + spike_score, config.LONG_VOLUME_WEIGHT)


# ---------------------------------------------------------------------------
# Momentum scoring  (max = LONG_MOMENTUM_WEIGHT = 20)
# ---------------------------------------------------------------------------

def calculate_long_momentum_score(
    stock: Stock,
    indicators_data: pd.Series,
    df: pd.DataFrame = None,
    period_rsi: float = None,
    rs_value: Optional[float] = None,
) -> int:
    """Momentum score for long mode.

    RSI 50-70 zone (trending, not overbought) is primary.
    20-day return is secondary. 52w high proximity signals breakout continuation.
    """
    score = 0
    current_price = stock.current_price

    # --- RSI: 50-70 ideal zone for positional entry ---
    rsi = None
    if period_rsi is not None and not pd.isna(period_rsi):
        rsi = float(period_rsi)
    else:
        _r = indicators_data.get('RSI')
        if _r is not None and not pd.isna(_r):
            rsi = float(_r)

    if rsi is not None:
        if 50 <= rsi <= 65:
            score += int(config.LONG_MOMENTUM_WEIGHT * 0.50)   # ideal: trending, room to move
        elif 65 < rsi <= 70:
            score += int(config.LONG_MOMENTUM_WEIGHT * 0.30)   # extended but acceptable
        elif 45 <= rsi < 50:
            score += int(config.LONG_MOMENTUM_WEIGHT * 0.15)   # borderline — watch
        elif rsi > 70:
            score += int(config.LONG_MOMENTUM_WEIGHT * 0.10)   # overbought — risky entry
        elif rsi < 40:
            score -= int(config.LONG_MOMENTUM_WEIGHT * 0.20)   # downtrend — avoid

    # --- 20-day trend ---
    if df is not None and len(df) >= 21:
        ret_20d = (
            float(df['Close'].iloc[-1]) - float(df['Close'].iloc[-21])
        ) / float(df['Close'].iloc[-21]) * 100
        if ret_20d > 5.0:
            score += int(config.LONG_MOMENTUM_WEIGHT * 0.30)
        elif ret_20d > 2.0:
            score += int(config.LONG_MOMENTUM_WEIGHT * 0.20)
        elif ret_20d > 0.0:
            score += int(config.LONG_MOMENTUM_WEIGHT * 0.10)
        elif ret_20d < -5.0:
            score -= int(config.LONG_MOMENTUM_WEIGHT * 0.20)   # 20-day downtrend — bad

    # --- 52w high proximity (breakout continuation bonus) ---
    if df is not None and len(df) >= 100:
        window = min(252, len(df))
        high_52w = float(df['High'].rolling(window).max().iloc[-1])
        if not pd.isna(high_52w) and high_52w > 0 and current_price > 0:
            pct_from_52w = (current_price - high_52w) / high_52w * 100
            if pct_from_52w >= -2.0:
                score += int(config.LONG_MOMENTUM_WEIGHT * 0.20)   # near/at 52w high
            elif pct_from_52w >= -5.0:
                score += int(config.LONG_MOMENTUM_WEIGHT * 0.10)

    # RS vs Nifty adjustment
    if rs_value is not None:
        if rs_value > 3.0:    score += config.RS_SCORE_T3
        elif rs_value > 2.0:  score += config.RS_SCORE_T2
        elif rs_value > 1.0:  score += config.RS_SCORE_T1
        elif rs_value > 0.0:  score += config.RS_SCORE_T0
        elif rs_value < -2.0: score += config.RS_SCORE_NEG2
        elif rs_value < -1.0: score += config.RS_SCORE_NEG1

    return max(0, min(score, config.LONG_MOMENTUM_WEIGHT))


# ---------------------------------------------------------------------------
# Technical scoring  (max = LONG_TECHNICAL_WEIGHT = 35)
# ---------------------------------------------------------------------------

def calculate_long_technical_score(
    indicators_data: pd.Series,
    df: pd.DataFrame = None,
) -> int:
    """Technical score for long mode.

    Primary signals:
    1. SMA200 position — above = long-term bull structure
    2. 52w high breakout quality — momentum confirms structural shift
    3. SMA50 trend confirmation — medium-term alignment

    ADX gate: < 20 → return 0 (choppy). 20-30 → 50% penalty (forming).
    ADX > 30 required for full score (plan spec: strong confirmed trend).
    """
    score = 0
    current_price = float(indicators_data['Close'])

    # --- SMA200 (primary — structural trend) ---
    if df is not None and len(df) >= 200:
        sma_200_series = df['Close'].rolling(200).mean()
        sma_200_val = sma_200_series.iloc[-1]
        if not pd.isna(sma_200_val):
            sma_200 = float(sma_200_val)
            pct_above_200 = (current_price - sma_200) / sma_200 * 100
            if pct_above_200 >= 5.0:
                score += int(config.LONG_TECHNICAL_WEIGHT * 0.40)   # comfortably above
            elif pct_above_200 >= 1.0:
                score += int(config.LONG_TECHNICAL_WEIGHT * 0.28)   # just above
            elif pct_above_200 >= -2.0:
                score += int(config.LONG_TECHNICAL_WEIGHT * 0.10)   # near SMA200 (testing)
            else:
                score -= int(config.LONG_TECHNICAL_WEIGHT * 0.30)   # below SMA200

    # --- 52w high breakout quality ---
    if df is not None and len(df) >= 100:
        window = min(252, len(df))
        high_52w = float(df['High'].rolling(window).max().iloc[-1])
        if not pd.isna(high_52w) and high_52w > 0:
            pct_from_52w = (current_price - high_52w) / high_52w * 100
            if pct_from_52w >= 0:
                score += int(config.LONG_TECHNICAL_WEIGHT * 0.30)   # at/above 52w high
            elif pct_from_52w >= -3.0:
                score += int(config.LONG_TECHNICAL_WEIGHT * 0.18)   # near 52w high
            elif pct_from_52w >= -8.0:
                score += int(config.LONG_TECHNICAL_WEIGHT * 0.08)   # approaching

    # --- SMA50 trend confirmation ---
    _s50 = indicators_data.get('SMA_50')
    sma_50 = None if (_s50 is None or pd.isna(_s50)) else float(_s50)
    if sma_50 is not None:
        if current_price > sma_50:
            score += int(config.LONG_TECHNICAL_WEIGHT * 0.15)
        else:
            score -= int(config.LONG_TECHNICAL_WEIGHT * 0.15)

    # --- ADX gate: must be >= 20 for any score; 20-30 = forming (50% penalty) ---
    _adx = indicators_data.get('ADX')
    adx = None if (_adx is None or pd.isna(_adx)) else float(_adx)

    if adx is not None:
        if adx < 20:
            return 0                        # choppy — no long signal
        elif adx < 30:
            score = int(score * 0.5)        # forming trend — penalize 50%
        # adx >= 30: full score (plan spec)

    return max(0, min(score, config.LONG_TECHNICAL_WEIGHT))


# ---------------------------------------------------------------------------
# Fundamentals scoring  (max = LONG_FUNDAMENTALS_WEIGHT = 30)
# ---------------------------------------------------------------------------

def calculate_long_fundamentals_score(fund_result) -> int:
    """Map FundamentalsResult (0-5 score) → 0-LONG_FUNDAMENTALS_WEIGHT pts.

    Linear mapping: score/5 × LONG_FUNDAMENTALS_WEIGHT.
    None score (unavailable data) → 0 pts.
    """
    if fund_result is None or fund_result.score is None:
        return 0
    return int((fund_result.score / 5) * config.LONG_FUNDAMENTALS_WEIGHT)
