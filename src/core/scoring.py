"""Pure scoring functions for the BTST screener.

All functions here are stateless — they take inputs and return scores.
No external calls, no side effects. Imported by BTSTScreener.
"""

from typing import Optional
import pandas as pd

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
            score = int(score * 0.4)        # closed in lower half — volume without price confirmation

    return min(score, max_pts)


def calculate_volume_accumulation_score(df: pd.DataFrame, tier: str) -> int:
    """Detect multi-day volume accumulation pattern (0-10 pts).

    Compares average volume on up-days vs down-days over the last N candles
    (lookback is tier-dependent). Strong accumulation = heavy buying on up-days,
    light selling on down-days — a sign of institutional interest.

    Lookback: short=3d, medium=5d, long=10d.
    This score is additive to spike score, but total volume_score is still
    capped at VOLUME_WEIGHT (30) in the caller.
    """
    if df is None or len(df) < 4:
        return 0

    lookback = 3 if tier == "short" else (5 if tier == "medium" else 10)
    window = df.iloc[-min(lookback + 1, len(df)):-1]  # exclude latest candle

    if len(window) < 2:
        return 0

    up_vols   = window.loc[window['Close'] >= window['Open'], 'Volume'].astype(float)
    down_vols = window.loc[window['Close'] <  window['Open'], 'Volume'].astype(float)

    # Need at least one up-day to measure accumulation
    if len(up_vols) == 0:
        return 0

    up_avg   = up_vols.mean()
    down_avg = down_vols.mean() if len(down_vols) > 0 else up_avg * 0.5  # assume low if no down days

    ratio = up_avg / down_avg if down_avg > 0 else 2.0

    if ratio >= 1.5:    # heavy accumulation — up-day vol 50%+ more than down-day
        return 10
    elif ratio >= 1.2:  # moderate accumulation
        return 6
    elif ratio >= 1.0:  # mild — up and down vol roughly equal
        return 3
    else:               # distribution — down-day vol heavier
        return 0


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
) -> int:
    """Calculate momentum-based score (0-MOMENTUM_WEIGHT).

    Scoring adapts to holding period tier:
    - short  (1-5d):  daily % change is the primary signal
    - medium (6-15d): daily % change + 5-day trend bonus
    - long   (16-30d): daily % change + 20-day trend bonus (sustained move)
    """
    score = 0
    change_percent = stock.change_percent

    if tier == "short":
        # Short: score today's move relative to the stock's own ATR (20-day).
        # A +3% move on a stock that normally moves 0.5%/day is far stronger
        # than +3% on a stock that moves 3%/day. Fixed brackets can't capture this.
        #
        # move_ratio = today's % change / ATR%(20)
        # Sweet spot: 1–1.5x ATR. Penalise >2x ATR (overextended, gap-fill risk).
        _atr_val = indicators_data.get('ATR')
        atr_val = None if (_atr_val is None or pd.isna(_atr_val)) else float(_atr_val)
        current_price = stock.current_price

        if atr_val and current_price and current_price > 0:
            atr_pct = (atr_val / current_price) * 100
            move_ratio = change_percent / atr_pct if atr_pct > 0 else 0
        else:
            # Fallback: ATR unavailable — use legacy fixed brackets
            move_ratio = None

        if move_ratio is not None:
            if move_ratio >= 2.0:
                score = int(config.MOMENTUM_WEIGHT * 0.6)   # overextended — gap-fill risk
            elif move_ratio >= 1.5:
                score = int(config.MOMENTUM_WEIGHT * 0.9)   # very strong
            elif move_ratio >= 1.0:
                score = int(config.MOMENTUM_WEIGHT * 0.7)   # sweet spot
            elif move_ratio >= 0.5:
                score = int(config.MOMENTUM_WEIGHT * 0.4)   # moderate
            elif move_ratio >= 0.0:
                score = int(config.MOMENTUM_WEIGHT * 0.2)   # weak
            elif move_ratio >= -0.5:
                score = int(config.MOMENTUM_WEIGHT * 0.08)  # slight red
        else:
            # Legacy fallback (no ATR data)
            if 2 <= change_percent <= 5:
                score = config.MOMENTUM_WEIGHT
            elif 1.5 <= change_percent < 2:
                score = int(config.MOMENTUM_WEIGHT * 0.8)
            elif 1 <= change_percent < 1.5:
                score = int(config.MOMENTUM_WEIGHT * 0.6)
            elif 0.5 <= change_percent < 1:
                score = int(config.MOMENTUM_WEIGHT * 0.4)
            elif 0 <= change_percent < 0.5:
                score = int(config.MOMENTUM_WEIGHT * 0.2)
            elif -1 <= change_percent < 0:
                score = int(config.MOMENTUM_WEIGHT * 0.08)

        # Bonus for momentum indicator alignment
        _mom = indicators_data.get('Momentum')
        momentum = None if (_mom is None or pd.isna(_mom)) else float(_mom)
        if momentum is not None and momentum > 2:
            score += int(config.MOMENTUM_WEIGHT * 0.2)
        # 20-day high breakout bonus — price at/near 1-month high signals
        # momentum continuation; a breakout with volume is high-probability BTST
        if df is not None and len(df) >= 20:
            high_20d = float(df['High'].rolling(20).max().iloc[-1])
            current   = stock.current_price
            pct_from_high = (current - high_20d) / high_20d * 100
            if pct_from_high >= -1.0:                          # within 1% of 20d high — breakout
                score += int(config.MOMENTUM_WEIGHT * 0.3)
            elif pct_from_high >= -3.0:                        # within 3% — approaching breakout
                score += int(config.MOMENTUM_WEIGHT * 0.15)
        # Consolidation breakout bonus — computed once by caller, passed in
        if consolidation_breakout:
            score += config.CONSOLIDATION_BREAKOUT_BONUS
        # Futures premium — BTST-specific overnight edge (market hours only)
        if futures_premium is not None:
            if futures_premium > config.FUTURES_PREMIUM_HIGH:
                score += config.FUTURES_PREMIUM_BONUS_HIGH
            elif futures_premium > config.FUTURES_PREMIUM_MID:
                score += config.FUTURES_PREMIUM_BONUS_MID
            elif futures_premium < config.FUTURES_DISCOUNT_THRESHOLD:
                score -= config.FUTURES_DISCOUNT_PENALTY
        # RS delta 1d: today's alpha vs Nifty — differentiates genuine buying from beta riding
        if rs_delta_1d is not None:
            if rs_delta_1d > 3.0:
                score += config.RS_DELTA_1D_BONUS_HIGH
            elif rs_delta_1d > 1.0:
                score += config.RS_DELTA_1D_BONUS_MID
            elif rs_delta_1d < -1.0:
                score -= config.RS_DELTA_1D_PENALTY

    elif tier == "medium":
        # Medium: daily change still matters but 5-day trend is key
        if 1.5 <= change_percent <= 5:
            score = int(config.MOMENTUM_WEIGHT * 0.7)
        elif 0.5 <= change_percent < 1.5:
            score = int(config.MOMENTUM_WEIGHT * 0.5)
        elif 0 <= change_percent < 0.5:
            score = int(config.MOMENTUM_WEIGHT * 0.2)
        elif -1 <= change_percent < 0:
            score = int(config.MOMENTUM_WEIGHT * 0.08)
        # 5-day trend bonus: use 5-period return if df available
        if df is not None and len(df) >= 6:
            five_day_return = (
                float(df['Close'].iloc[-1]) - float(df['Close'].iloc[-6])
            ) / float(df['Close'].iloc[-6]) * 100
            if five_day_return > 3:
                score += int(config.MOMENTUM_WEIGHT * 0.3)
            elif five_day_return > 1:
                score += int(config.MOMENTUM_WEIGHT * 0.15)
        # 60-day high breakout bonus — price at 3-month high is strong medium-term signal
        if df is not None and len(df) >= 60:
            high_60d = float(df['High'].rolling(60).max().iloc[-1])
            current   = stock.current_price
            pct_from_high = (current - high_60d) / high_60d * 100
            if pct_from_high >= -1.5:                          # within 1.5% of 3-month high
                score += int(config.MOMENTUM_WEIGHT * 0.3)
            elif pct_from_high >= -5.0:                        # within 5% — building momentum
                score += int(config.MOMENTUM_WEIGHT * 0.15)

    else:  # long
        # Long: daily move is less important; sustained multi-week trend matters
        if change_percent > 0:
            score = int(config.MOMENTUM_WEIGHT * 0.3)
        # 20-day trend bonus: price above where it was 20 days ago (sustained uptrend)
        if df is not None and len(df) >= 21:
            twenty_day_return = (
                float(df['Close'].iloc[-1]) - float(df['Close'].iloc[-21])
            ) / float(df['Close'].iloc[-21]) * 100
            if twenty_day_return > 5:
                score += int(config.MOMENTUM_WEIGHT * 0.7)
            elif twenty_day_return > 2:
                score += int(config.MOMENTUM_WEIGHT * 0.4)
            elif twenty_day_return > 0:
                score += int(config.MOMENTUM_WEIGHT * 0.2)

    # RS vs Nifty adjustment — applies to all tiers, all regimes
    if rs_value is not None:
        if rs_value > 3.0:    score += config.RS_SCORE_T3
        elif rs_value > 2.0:  score += config.RS_SCORE_T2
        elif rs_value > 1.0:  score += config.RS_SCORE_T1
        elif rs_value > 0.0:  score += config.RS_SCORE_T0
        elif rs_value < -2.0: score += config.RS_SCORE_NEG2
        elif rs_value < -1.0: score += config.RS_SCORE_NEG1

    return max(0, min(score, config.MOMENTUM_WEIGHT))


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
) -> int:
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
    score = 0
    current_price = float(indicators_data['Close'])

    # Use period-appropriate RSI; fall back to RSI14 from calculate_all_indicators.
    # Normalize NaN → None so `if rsi is not None` guards work correctly.
    _rsi_raw = period_rsi if period_rsi is not None else indicators_data.get('RSI')
    rsi = None if (_rsi_raw is None or pd.isna(_rsi_raw)) else float(_rsi_raw)

    # --- RSI scoring ---
    if tier == "short":
        if rsi is not None:
            if 50 <= rsi <= 65:                         # momentum building, not exhausted — ideal BTST
                score += int(config.TECHNICAL_WEIGHT * 0.5)
            elif 40 <= rsi < 50:                        # recovering / neutral — some room
                score += int(config.TECHNICAL_WEIGHT * 0.3)
            elif 65 < rsi <= 70:                        # getting extended — caution
                score += int(config.TECHNICAL_WEIGHT * 0.15)
            elif rsi > 70:                              # overbought — mean-reversion risk for BTST
                score -= int(config.TECHNICAL_WEIGHT * 0.2)
            elif rsi < 30:                              # oversold bounce potential
                score += int(config.TECHNICAL_WEIGHT * 0.1)
        sr_tight, sr_wide = 0.02, 0.05

    elif tier == "medium":
        if rsi is not None:
            if 50 <= rsi <= 65:                         # trending, not yet extended
                score += int(config.TECHNICAL_WEIGHT * 0.5)
            elif 40 <= rsi < 50:                        # recovering / neutral
                score += int(config.TECHNICAL_WEIGHT * 0.3)
            elif rsi > 70:
                score -= int(config.TECHNICAL_WEIGHT * 0.15)
            elif rsi < 35:
                score += int(config.TECHNICAL_WEIGHT * 0.1)
        sr_tight, sr_wide = 0.03, 0.07

    else:  # long
        if rsi is not None:
            if 45 <= rsi <= 65:                         # healthy bull trend
                score += int(config.TECHNICAL_WEIGHT * 0.5)
            elif 35 <= rsi < 45:                        # needs conviction
                score += int(config.TECHNICAL_WEIGHT * 0.25)
            elif rsi > 70:                              # very overbought — reversal risk
                score -= int(config.TECHNICAL_WEIGHT * 0.2)
        sr_tight, sr_wide = 0.05, 0.10

    # --- MACD: unified crossover + slope scoring ---
    # Previously crossover and histogram slope were scored separately, causing
    # double-counting: a zero-cross fires MACD > Signal (+0.3×TW) AND
    # histogram-just-turned-positive (+0.12×TW) for the same event.
    # Fix: single if/elif chain that scores histogram position + slope together.
    _macd_raw = indicators_data.get('MACD')
    _macd_sig_raw = indicators_data.get('MACD_Signal')
    macd = None if (_macd_raw is None or pd.isna(_macd_raw)) else float(_macd_raw)
    macd_signal_val = None if (_macd_sig_raw is None or pd.isna(_macd_sig_raw)) else float(_macd_sig_raw)
    if macd is not None and macd_signal_val is not None:
        histogram_positive = macd > macd_signal_val

        # Derive slope flags from df if available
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
            if zero_cross:
                score += int(config.TECHNICAL_WEIGHT * 0.38)  # just crossed — peak signal
            elif hist_rising_3:
                score += int(config.TECHNICAL_WEIGHT * 0.35)  # positive + building
            elif hist_rising_2:
                score += int(config.TECHNICAL_WEIGHT * 0.32)  # positive + slight build
            else:
                score += int(config.TECHNICAL_WEIGHT * 0.30)  # positive, flat/declining
        else:
            if hist_rising_3:
                score += int(config.TECHNICAL_WEIGHT * 0.15)  # negative but improving fast — early signal
            elif hist_rising_2:
                score += int(config.TECHNICAL_WEIGHT * 0.08)  # negative but improving
            elif hist_falling:
                score -= int(config.TECHNICAL_WEIGHT * 0.08)  # accelerating down — bearish
            else:
                score += int(config.TECHNICAL_WEIGHT * 0.05)  # negative, neutral

    # --- Support / Resistance proximity (tolerances widen with tier) ---
    if support > 0:
        dist = abs(current_price - support) / support
        if dist < sr_tight:
            score += int(config.TECHNICAL_WEIGHT * 0.3)
        elif dist < sr_wide:
            score += int(config.TECHNICAL_WEIGHT * 0.15)
    if resistance > 0 and current_price < resistance:
        dist = (resistance - current_price) / current_price
        if dist < sr_tight:
            score -= int(config.TECHNICAL_WEIGHT * 0.2)

    # --- VWAP (volume-weighted cost basis) ---
    # Price above 20-day VWAP = institutional support, below = resistance.
    # Used as an additional S/R confirmation — not a standalone gate.
    _vwap = indicators_data.get('VWAP')
    vwap = None if (_vwap is None or pd.isna(_vwap)) else float(_vwap)
    if vwap is not None and vwap > 0:
        dist_from_vwap = (current_price - vwap) / vwap
        if dist_from_vwap > 0.01:                          # clearly above VWAP — bullish
            score += int(config.TECHNICAL_WEIGHT * 0.1)
        elif dist_from_vwap >= -0.005:                     # at VWAP ± 0.5% — potential support
            score += int(config.TECHNICAL_WEIGHT * 0.05)
        else:                                               # below VWAP — bearish weight
            score -= int(config.TECHNICAL_WEIGHT * 0.08)

    # --- Bollinger Bands (multi-timeframe) ---
    # Normalize to None when NaN — pandas returns NaN (not None) for missing
    # rolling values (e.g. < 20 candles), so `is not None` guards would pass
    # incorrectly without this step.
    _bb_u = indicators_data.get('BB_Upper')
    _bb_m = indicators_data.get('BB_Middle')
    _bb_l = indicators_data.get('BB_Lower')
    bb_upper  = None if (_bb_u is None or pd.isna(_bb_u)) else float(_bb_u)
    bb_middle = None if (_bb_m is None or pd.isna(_bb_m)) else float(_bb_m)
    bb_lower  = None if (_bb_l is None or pd.isna(_bb_l)) else float(_bb_l)

    # Compute BB(50) for medium/long tiers from raw df
    bb50_middle = None
    if df is not None and len(df) >= 52 and tier in ("medium", "long"):
        _, bb50_mid_series, _ = indicators.calculate_bollinger_bands(df['Close'], period=50)
        val = bb50_mid_series.iloc[-1]
        if val is not None and not pd.isna(val):
            bb50_middle = float(val)

    if tier == "short":
        # BB(20) — want stock in upper zone (trending) but not extended past upper band
        if bb_upper is not None and bb_middle is not None and bb_lower is not None:
            bb_range = bb_upper - bb_lower
            if bb_range > 0:
                pos = (current_price - bb_lower) / bb_range         # 0 = at lower, 1 = at upper
                if current_price <= bb_lower * 1.005:               # at/below lower — oversold bounce
                    score += int(config.TECHNICAL_WEIGHT * 0.35)
                elif pos < 0.3:                                      # lower zone — weak
                    score += int(config.TECHNICAL_WEIGHT * 0.05)
                elif 0.3 <= pos < 0.5:                              # mid-lower zone — neutral
                    score += int(config.TECHNICAL_WEIGHT * 0.15)
                elif 0.5 <= pos < 0.85:                             # upper zone — trending, ideal BTST
                    score += int(config.TECHNICAL_WEIGHT * 0.35)
                else:                                                # pos >= 0.85, near/above upper BB — extended
                    score -= int(config.TECHNICAL_WEIGHT * 0.2)

    elif tier == "medium":
        # BB(20) position + BB(50) midline as trend gate
        if bb_upper is not None and bb_middle is not None and bb_lower is not None:
            bb_range = bb_upper - bb_lower
            if bb_range > 0:
                pos = (current_price - bb_lower) / bb_range
                if pos >= 0.5:                                       # above BB20 midline — trending
                    score += int(config.TECHNICAL_WEIGHT * 0.15)
                elif pos < 0.25:                                     # deep lower zone — weak
                    score -= int(config.TECHNICAL_WEIGHT * 0.1)
                if current_price >= bb_upper * 0.98:                # near/at BB20 upper — extended for 2 weeks
                    score -= int(config.TECHNICAL_WEIGHT * 0.1)
        # BB(50) midline: primary trend gate for medium holds
        if bb50_middle is not None:
            if current_price > bb50_middle * 1.01:                  # clearly above BB50 midline
                score += int(config.TECHNICAL_WEIGHT * 0.35)
            elif current_price > bb50_middle:                        # barely above
                score += int(config.TECHNICAL_WEIGHT * 0.2)
            else:                                                    # below BB50 midline — medium trend weak
                score -= int(config.TECHNICAL_WEIGHT * 0.2)

    else:  # long
        # BB(50) is the primary filter — being below it penalises heavily
        if bb50_middle is not None:
            if current_price > bb50_middle * 1.02:                  # clearly above — strong positional trend
                score += int(config.TECHNICAL_WEIGHT * 0.4)
            elif current_price > bb50_middle:                        # marginally above
                score += int(config.TECHNICAL_WEIGHT * 0.2)
            else:                                                    # below BB50 midline — avoid for long hold
                score -= int(config.TECHNICAL_WEIGHT * 0.25)
        # BB(20) for long: only penalise if in extreme lower zone
        if bb_upper is not None and bb_lower is not None and bb_middle is not None:
            bb_range = bb_upper - bb_lower
            if bb_range > 0:
                pos = (current_price - bb_lower) / bb_range
                if pos < 0.2:                                        # deep lower zone — serious weakness
                    score -= int(config.TECHNICAL_WEIGHT * 0.15)

    # --- ADX: regime-aware choppiness filter ---
    # Sideways: binary gate — backtest confirmed it correctly filters ranging stocks.
    # Bull/Bear/Unknown: linear penalty — early trend entries are valid; Phase 7 + volume + RS validate.
    _adx_raw = indicators_data.get('ADX')
    adx = None if (_adx_raw is None or pd.isna(_adx_raw)) else float(_adx_raw)
    if adx is not None:
        if regime == "sideways":
            if adx < 20:
                return 0
        else:
            capped = max(0, min(score, config.TECHNICAL_WEIGHT))
            if adx < 20:
                adx_rising = (
                    tier == "short"
                    and df is not None
                    and "ADX" in df.columns
                    and len(df) >= 6
                    and (float(df["ADX"].iloc[-1]) - float(df["ADX"].iloc[-6])) > 2
                )
                multiplier = 0.5 if adx_rising else 1.0
                if adx < 15:
                    capped -= int(config.TECHNICAL_WEIGHT * (0.90 if tier == "long" else 0.75) * multiplier)
                else:
                    capped -= int(config.TECHNICAL_WEIGHT * (0.65 if tier == "long" else 0.40) * multiplier)
            return max(0, capped)
    return max(0, min(score, config.TECHNICAL_WEIGHT))


# ---------------------------------------------------------------------------
# Pattern scoring
# ---------------------------------------------------------------------------

def detect_candlestick_pattern(df: pd.DataFrame, tier: str) -> tuple[int, Optional[str]]:
    """Detect bullish candlestick patterns and return (bonus_pts, pattern_name).

    Patterns and their bonus points:
    - Bullish engulfing : +4 pts — strongest single-session reversal
    - Hammer            : +3 pts — rejection of lower prices, tail bounce
    - Morning star      : +3 pts — 3-candle reversal (medium/long tiers only)
    - Doji at support   : +2 pts — indecision at key level, potential bounce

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

    # --- Bullish Engulfing ---
    # Previous candle bearish, current candle bullish and body engulfs previous body
    if (cl1 < o1                    # prev bearish
            and cl0 > o0            # curr bullish
            and o0 <= cl1           # curr opens at or below prev close
            and cl0 >= o1):         # curr closes at or above prev open
        candidates.append((4, "Bullish engulfing"))

    # --- Hammer ---
    # Lower wick > 60% of range, small body (< 30%), candle is bullish or neutral
    if (range0 > 0
            and lower_wick0 / range0 > 0.6
            and body0 / range0 < 0.3
            and cl0 >= o0):         # bullish/neutral close (not a hanging man)
        candidates.append((3, "Hammer"))

    # --- Morning Star (3-candle, medium/long tiers only) ---
    # c2 bearish, c1 small body (indecision), c0 bullish and closes > midpoint of c2
    if tier in ("medium", "long"):
        c2_bearish = cl2 < o2
        c1_small   = range1 > 0 and body1 / range1 < 0.3
        c0_bullish = cl0 > o0 and cl0 > (o2 + cl2) / 2
        if c2_bearish and c1_small and c0_bullish:
            candidates.append((3, "Morning star"))

    # --- Doji at support ---
    # Body < 10% of range (indecision) + price near day's low (at support zone)
    if (range0 > 0
            and body0 / range0 < 0.1
            and lower_wick0 / range0 > 0.4):   # significant lower wick = tested support
        candidates.append((2, "Doji at support"))

    if not candidates:
        return 0, None

    # Return only the highest-scoring pattern
    candidates.sort(key=lambda x: x[0], reverse=True)
    return candidates[0]


def calculate_pattern_score(
    stock: Stock,
    indicators_data: pd.Series,
    support: float,
    resistance: float,
    df: pd.DataFrame = None,
    tier: str = "short",
) -> tuple[int, float, Optional[str]]:
    """Calculate pattern/setup score (0-PATTERN_WEIGHT = 20 pts).

    Split: 12 pts close position + 8 pts trend alignment + up to 4 pts
    candlestick pattern bonus (total still capped at PATTERN_WEIGHT).

    Trend alignment adapts to holding tier:
    - short  (1-5d):  SMA20 + EMA20 — daily trend matters
    - medium (6-15d): SMA50 + EMA20 — weekly trend matters more
    - long   (16-30d): SMA50 required (hard gate), EMA20 optional bonus

    Returns:
        Tuple of (score, close_position_value, detected_pattern_name)
    """
    current_price = stock.current_price

    # --- Close position scoring (12 pts of 20) ---
    # Use indicators.calculate_close_position if df available, else fallback to stock data
    if df is not None and not df.empty:
        close_pos = calculate_close_position(df)
    else:
        day_range = stock.day_high - stock.day_low
        if day_range > 0:
            close_pos = (current_price - stock.day_low) / day_range
        else:
            close_pos = 0.5

    if close_pos >= 0.8:
        close_score = 12   # Closed near high — strong BTST
    elif close_pos >= 0.6:
        close_score = 8    # Closed in upper range
    elif close_pos >= 0.4:
        close_score = 4    # Closed at midpoint
    else:
        close_score = 0    # Closed near low — avoid

    # --- Trend alignment scoring (8 pts of 20) ---
    trend_score = 0
    _s20 = indicators_data.get('SMA_20')
    _s50 = indicators_data.get('SMA_50')
    _e20 = indicators_data.get('EMA_20')
    sma_20 = None if (_s20 is None or pd.isna(_s20)) else float(_s20)
    sma_50 = None if (_s50 is None or pd.isna(_s50)) else float(_s50)
    ema_20 = None if (_e20 is None or pd.isna(_e20)) else float(_e20)

    if tier == "short":
        # Short: daily MA alignment — SMA20 + EMA20
        if sma_20 is not None and current_price > sma_20:
            trend_score += 4
        if ema_20 is not None and current_price > ema_20:
            trend_score += 4

    elif tier == "medium":
        # Medium: weekly trend via SMA50 matters more than daily
        if sma_50 is not None and current_price > sma_50:
            trend_score += 5  # SMA50 worth more for medium holds
        if ema_20 is not None and current_price > ema_20:
            trend_score += 3

    else:  # long
        # Long: SMA50 is a hard gate — being below it is a red flag
        if sma_50 is not None:
            if current_price > sma_50:
                trend_score += 6  # Above SMA50 = positional uptrend confirmed
            else:
                trend_score -= 4  # Below SMA50 = avoid for long holds
        if ema_20 is not None and current_price > ema_20:
            trend_score += 2

    # --- Candlestick pattern bonus (up to 4 pts) ---
    candle_bonus, detected_pattern = detect_candlestick_pattern(df, tier)

    total = close_score + max(0, trend_score) + candle_bonus
    return min(total, config.PATTERN_WEIGHT), close_pos, detected_pattern
