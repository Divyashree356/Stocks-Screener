"""Long/positional mode scoring functions (20-30d holds).

Entry thesis: breakout above SMA200 or 52-week high, strong confirmed trend
(ADX > 30), RSI in 50-70 range. Fundamentals quality matters for 20-30d holds;
institutional accumulation is more important than single-day volume spikes.

Weights: Momentum 40%, Technical 30%, Volume 20%, Fundamentals 10% (config.py is source of truth).
"""

from typing import Optional, NamedTuple

import pandas as pd

from src.core.models import Stock
from src.core.scoring import calculate_volume_accumulation_score
import config


class LongVolumeBreakdown(NamedTuple):
    total: int
    accum_pts: int
    delivery_pts: int


class LongTechnicalBreakdown(NamedTuple):
    total: int
    sma200_pts: int   # SMA200 zone score
    sma50_pts: int    # SMA50 trend confirmation


class LongMomentumBreakdown(NamedTuple):
    total: int
    rsi_pts: int      # RSI zone score
    ret60d_pts: int   # 60-day return trend
    prox52w_pts: int  # 52w high proximity
    rs_pts: int       # RS vs Nifty adjustment


# ---------------------------------------------------------------------------
# Volume scoring  (max = LONG_VOLUME_WEIGHT = 15)
# ---------------------------------------------------------------------------

def calculate_long_volume_score(
    stock: Stock,
    indicators_data: pd.Series,
    df: pd.DataFrame,
    delivery_trend_score: Optional[int] = None,
    delivery_zscore: Optional[float] = None,
) -> LongVolumeBreakdown:
    """Volume score for long mode.

    Institutional accumulation (20d up/down volume ratio) is the primary signal.
    Single-day spike is irrelevant for 20-30d holds — excluded.
    Delivery pts (max 3) = sustained trend bonus + single-day zscore bonus, combined.

    Scoring: accumulation 0-12 pts (80%), delivery 0-3 pts (20%).
    Returns LongVolumeBreakdown(total, accum_pts, delivery_pts).
    """
    accum_max = round(config.LONG_VOLUME_WEIGHT * 0.80)    # 80% of weight
    delivery_max = config.LONG_VOLUME_WEIGHT - accum_max   # 20% of weight

    accum_raw = calculate_volume_accumulation_score(df, "long")
    accum_pts = round(accum_raw * accum_max / 10)

    trend_pts = min(delivery_trend_score, delivery_max) if delivery_trend_score is not None else 0

    if delivery_zscore is not None and delivery_zscore >= 2.0:
        zscore_pts = 2
    elif delivery_zscore is not None and delivery_zscore >= 1.0:
        zscore_pts = 1
    else:
        zscore_pts = 0

    delivery_pts = min(trend_pts + zscore_pts, delivery_max)

    total = min(accum_pts + delivery_pts, config.LONG_VOLUME_WEIGHT)
    return LongVolumeBreakdown(total=total, accum_pts=accum_pts, delivery_pts=delivery_pts)


# ---------------------------------------------------------------------------
# Momentum scoring  (max = LONG_MOMENTUM_WEIGHT = 20)
# ---------------------------------------------------------------------------

def calculate_long_momentum_score(
    stock: Stock,
    indicators_data: pd.Series,
    df: pd.DataFrame = None,
    period_rsi: float = None,
    rs_value: Optional[float] = None,
    regime: str = "unknown",
) -> LongMomentumBreakdown:
    """Momentum score for long mode (max = LONG_MOMENTUM_WEIGHT = 20).

    Measures position quality for a 25d hold — not current momentum intensity.

    RSI 50-60 = trending with room left (tighter than BTST).
    60d return = sustained trend, not short-term noise (8pts — primary).
    52w high: 5-15% below is best zone — approaching breakout, room to run.
    Returns LongMomentumBreakdown(total, rsi_pts, ret60d_pts, prox52w_pts, rs_pts).
    """
    score = 0
    rsi_pts = ret60d_pts = prox52w_pts = rs_pts = 0
    current_price = stock.current_price

    rsi_max  = int(config.LONG_MOMENTUM_WEIGHT * 0.70)  # RSI is best momentum predictor (0.40→0.60→0.70)
    ret_max  = int(config.LONG_MOMENTUM_WEIGHT * 0.00)  # 60d return: consistently inverted across all runs — removed
    prox_max = int(config.LONG_MOMENTUM_WEIGHT * 0.30)  # 52w proximity: mild positive signal (0.20→0.30)

    # --- RSI: 50-60 ideal for positional entry (not overbought) ---
    rsi = None
    if period_rsi is not None and not pd.isna(period_rsi):
        rsi = float(period_rsi)
    else:
        _r = indicators_data.get('RSI')
        if _r is not None and not pd.isna(_r):
            rsi = float(_r)

    if rsi is not None:
        if 50 <= rsi <= 62:
            rsi_pts = rsi_max                        # ideal — trending, room to move
        elif 62 < rsi <= 67:
            rsi_pts = int(rsi_max * 0.40)            # extended — reduced reward (was 75%)
        elif 45 <= rsi < 50:
            rsi_pts = int(rsi_max * 0.40)            # borderline — watch
        elif rsi > 67:
            rsi_pts = 0                              # overbought — no reward (was 15%)
        elif rsi < 40:
            rsi_pts = -int(rsi_max * 0.50)           # downtrend — avoid
        score += rsi_pts

    # --- 60-day trend — DISABLED (ret_max=0) ---
    # Inverted signal across all sim runs: stocks up more in 60d lose more on 25d holds.
    # Even with capping (>20%→60%, >30%→30%), still slightly inverted. Removed entirely.
    if df is not None and len(df) >= 61 and ret_max > 0:
        ret_60d = (
            float(df['Close'].iloc[-1]) - float(df['Close'].iloc[-61])
        ) / float(df['Close'].iloc[-61]) * 100
        if 5.0 <= ret_60d <= 20.0:
            ret60d_pts = ret_max                     # ideal zone — trending, not extended
        elif 20.0 < ret_60d <= 30.0:
            ret60d_pts = int(ret_max * 0.60)         # getting extended — partial credit
        elif ret_60d > 30.0:
            ret60d_pts = int(ret_max * 0.30)         # overbought, mean-revert risk
        elif ret_60d > 0.0:
            ret60d_pts = int(ret_max * 0.35)         # weak trend — early stage
        elif ret_60d < -5.0:
            ret60d_pts = -int(ret_max * 0.50)        # sustained downtrend — avoid
        score += ret60d_pts

    # --- 52w high: 5-15% below is best zone (approaching breakout, room to run) ---
    # At 52w high = potential rejection at resistance; far below = no catalyst
    if df is not None and len(df) >= 100:
        window = min(252, len(df))
        high_52w = float(df['High'].rolling(window).max().iloc[-1])
        if not pd.isna(high_52w) and high_52w > 0 and current_price > 0:
            pct_below = (high_52w - current_price) / high_52w * 100  # positive = below 52w high
            if 5.0 <= pct_below <= 15.0:
                prox52w_pts = prox_max               # best zone — approaching, room to run
            elif 15.0 < pct_below <= 25.0:
                prox52w_pts = int(prox_max * 0.50)   # earlier stage, more uncertainty
            # 0-5%: at/above resistance → 0 pts (rejection risk)
            # >25%: too far, no near-term catalyst → 0 pts
            score += prox52w_pts

    # RSI slope bonus removed from long mode — 25d holds need structural trend, not
    # short-term RSI momentum. In sideways regime, bonus was pushing borderline signals
    # past the RS gate confidence threshold, adding low-WR sideways BUYs (2y sim confirmed).

    # RS vs Nifty adjustment
    if rs_value is not None:
        if rs_value > 3.0:    rs_pts = config.RS_SCORE_T3
        elif rs_value > 2.0:  rs_pts = config.RS_SCORE_T2
        elif rs_value > 1.0:  rs_pts = config.RS_SCORE_T1
        elif rs_value > 0.0:  rs_pts = config.RS_SCORE_T0
        elif rs_value < -2.0: rs_pts = config.RS_SCORE_NEG2
        elif rs_value < -1.0: rs_pts = config.RS_SCORE_NEG1
        score += rs_pts

    total = max(0, min(score, config.LONG_MOMENTUM_WEIGHT))
    return LongMomentumBreakdown(total, rsi_pts, ret60d_pts, prox52w_pts, rs_pts)


# ---------------------------------------------------------------------------
# Technical scoring  (max = LONG_TECHNICAL_WEIGHT = 35)
# ---------------------------------------------------------------------------

def calculate_long_technical_score(
    indicators_data: pd.Series,
    df: pd.DataFrame = None,
) -> LongTechnicalBreakdown:
    """Technical score for long mode.

    Primary signals:
    1. SMA200 position — above = long-term bull structure
    2. SMA50 trend confirmation — medium-term alignment

    ADX gate: < 15 → 0 (no trend). 15-20 → 30% penalty (weak). 20-30 → 20% penalty (forming).
    ADX ≥ 30 = full score (confirmed trend).
    Returns LongTechnicalBreakdown(total, sma200_pts, sma50_pts).
    """
    score = 0
    sma200_pts = sma50_pts = 0
    current_price = float(indicators_data['Close'])

    # --- SMA200 (primary — structural trend) ---
    # 10-20% above = confirmed breakout (best). 1-10% = fresh cross, still risky.
    # >20% = extended move, less room left.
    if df is not None and len(df) >= 200:
        sma_200_series = df['Close'].rolling(200).mean()
        sma_200_val = sma_200_series.iloc[-1]
        if not pd.isna(sma_200_val):
            sma_200 = float(sma_200_val)
            pct_above_200 = (current_price - sma_200) / sma_200 * 100
            if 10.0 < pct_above_200 <= 20.0:
                sma200_pts = int(config.LONG_TECHNICAL_WEIGHT * 0.65)   # confirmed breakout — best zone (0.55→0.65)
            elif 1.0 <= pct_above_200 <= 10.0:
                sma200_pts = int(config.LONG_TECHNICAL_WEIGHT * 0.50)   # fresh cross — still risky (0.40→0.50)
            elif pct_above_200 > 20.0:
                sma200_pts = int(config.LONG_TECHNICAL_WEIGHT * 0.25)   # extended — less room (0.20→0.25)
            elif pct_above_200 >= -2.0:
                sma200_pts = int(config.LONG_TECHNICAL_WEIGHT * 0.10)   # near SMA200 (testing) — unchanged
            else:
                sma200_pts = -int(config.LONG_TECHNICAL_WEIGHT * 0.35)  # below SMA200 — harder penalty (0.30→0.35)
            score += sma200_pts

    # --- SMA50 trend confirmation ---
    _s50 = indicators_data.get('SMA_50')
    sma_50 = None if (_s50 is None or pd.isna(_s50)) else float(_s50)
    if sma_50 is not None:
        if current_price > sma_50:
            sma50_pts = int(config.LONG_TECHNICAL_WEIGHT * 0.15)
        else:
            sma50_pts = -int(config.LONG_TECHNICAL_WEIGHT * 0.15)
        score += sma50_pts

    # --- ADX gate: graduated penalty, not hard cutoff ---
    # < 15: no trend → 0; 15-20: weak → 30% penalty;
    # 20-30: forming → 20% penalty; ≥ 30: confirmed → full score
    _adx = indicators_data.get('ADX')
    adx = None if (_adx is None or pd.isna(_adx)) else float(_adx)

    if adx is not None:
        if adx < 15:
            return LongTechnicalBreakdown(0, sma200_pts, sma50_pts)
        elif adx < 20:
            score = int(score * 0.70)       # weak trend forming — 30% penalty
        elif adx < 30:
            score = int(score * 0.80)       # early trend — 20% penalty
        else:
            # High ADX (≥30): penalize only if slope is falling (exhaustion), not for being high
            if df is not None and 'ADX' in df.columns:
                adx_series = df['ADX'].dropna()
                if len(adx_series) >= 6:
                    adx_slope = adx - float(adx_series.iloc[-6])
                    if adx_slope < -5:
                        score = int(score * 0.80)   # falling fast — exhaustion
                    elif adx_slope < -2:
                        score = int(score * 0.90)   # declining — some caution

    # --- +DI / -DI direction filter ---
    # ADX measures strength, not direction. A confirmed downtrend (adx≥30, -DI>+DI)
    # should penalize even when ADX is high — we're scoring into a falling trend.
    if adx is not None and adx >= 20 and df is not None and len(df) >= 15:
        import numpy as np
        h, l, c = df['High'].values, df['Low'].values, df['Close'].values
        alpha = 1.0 / 14
        up_move = pd.Series(h[1:] - h[:-1], index=df.index[1:])
        dn_move = pd.Series(l[:-1] - l[1:], index=df.index[1:])
        tr_vals = pd.Series(
            [max(h[i] - l[i], abs(h[i] - c[i-1]), abs(l[i] - c[i-1])) for i in range(1, len(c))],
            index=df.index[1:]
        )
        plus_dm = up_move.where((up_move > dn_move) & (up_move > 0), 0.0)
        minus_dm = dn_move.where((dn_move > up_move) & (dn_move > 0), 0.0)
        atr_s = tr_vals.ewm(alpha=alpha, adjust=False).mean()
        pdi = float((100 * plus_dm.ewm(alpha=alpha, adjust=False).mean() / atr_s).iloc[-1])
        mdi = float((100 * minus_dm.ewm(alpha=alpha, adjust=False).mean() / atr_s).iloc[-1])
        if mdi > pdi:
            # Confirmed downtrend direction — penalize proportional to gap
            gap_ratio = (mdi - pdi) / (mdi + pdi + 1e-9)   # 0→1 scale
            penalty = 0.25 if gap_ratio > 0.15 else 0.15    # strong gap=25%, mild=15%
            score = int(score * (1 - penalty))

    total = max(0, min(score, config.LONG_TECHNICAL_WEIGHT))
    return LongTechnicalBreakdown(total, sma200_pts, sma50_pts)


# ---------------------------------------------------------------------------
# Fundamentals scoring  (max = LONG_FUNDAMENTALS_WEIGHT = 30)
# ---------------------------------------------------------------------------

def long_large_cap_gate(confidence: int, mcap_cat: str) -> bool:
    """Return True if signal should be suppressed (large cap, confidence below threshold).

    Single source of truth — call from screener and backtester alike.
    """
    return mcap_cat == "large_cap" and confidence < config.LONG_MIN_CONFIDENCE_LARGE_CAP


def calculate_long_fundamentals_score(fund_result) -> int:
    """Map FundamentalsResult (0-5 score) → 0-LONG_FUNDAMENTALS_WEIGHT pts.

    Linear mapping: score/5 × LONG_FUNDAMENTALS_WEIGHT.
    None score (unavailable data) → 0 pts.
    """
    if fund_result is None or fund_result.score is None:
        return 0
    return int((fund_result.score / 5) * config.LONG_FUNDAMENTALS_WEIGHT)
