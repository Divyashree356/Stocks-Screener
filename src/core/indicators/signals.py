"""Signal generation and composite indicators."""

import logging
import pandas as pd
import config

from src.core.indicators.momentum import calculate_rsi, calculate_macd
from src.core.indicators.trend import calculate_sma
from src.core.indicators.volatility import calculate_atr, calculate_bollinger_bands

logger = logging.getLogger(__name__)


def calculate_close_position(df: pd.DataFrame) -> float:
    """Measures where price closed within the day's range.

    Returns 0.0 to 1.0:
      1.0 = closed exactly at day high (strongest BTST signal)
      0.0 = closed exactly at day low (weakest)
      0.5 = closed at midpoint
    """
    latest = df.iloc[-1]
    day_range = latest["High"] - latest["Low"]
    if day_range == 0:
        return 0.5
    return (latest["Close"] - latest["Low"]) / day_range


def _empty_risk_metrics() -> dict:
    return {
        "target_pct": 2.0,
        "stop_loss_pct": 1.5,
        "entry": 0,
        "target_price": 0,
        "stop_loss_price": 0,
        "atr": 0,
        "daily_move_pct": 0,
        "risk_reward": 1.33,
    }


def get_dynamic_target(
    historical_df: pd.DataFrame,
    holding_days: int = 1,
    atr_period: int = 14,
    multiplier_per_day: float = 0.3,
    max_target_large_cap: float = 3.0,
    max_target_midsmall_cap: float = 5.0,
    market_cap_category: str = "large_cap",
    atr_stop_loss_multiplier: float = 1.5,
    max_stop_loss_large_cap: float = 3.0,
    max_stop_loss_midsmall_cap: float = 5.0,
    support_level: float | None = None,
    pullback_mode: bool = False,
) -> dict:
    """Calculate dynamic target and stop loss based on stock's own ATR."""
    # Drop NaN rows from tail (e.g. weekend/holiday partial candles from yfinance)
    historical_df = historical_df.dropna(subset=["Close", "Low", "High"])
    if historical_df.empty or len(historical_df) < atr_period + 1:
        return _empty_risk_metrics()

    atr_series = calculate_atr(
        historical_df["High"],
        historical_df["Low"],
        historical_df["Close"],
        period=atr_period,
    )
    atr = atr_series.iloc[-1]
    current_price = historical_df["Close"].iloc[-1]

    if pd.isna(current_price) or current_price == 0:
        return _empty_risk_metrics()

    if atr is None or pd.isna(atr) or atr == 0:
        logger.debug(f"ATR unavailable, using 1.5% fallback")
        daily_move_pct = 1.5
        atr = current_price * daily_move_pct / 100   # synthetic ATR so downstream calcs don't NaN
    else:
        daily_move_pct = (atr / current_price) * 100

    if holding_days <= 5:
        tier = "short"
    elif holding_days <= 15:
        tier = "mid"
    else:
        tier = "long"

    try:
        import config as _cfg

        if market_cap_category == "large_cap":
            cap_map = {
                "short": _cfg.MAX_TARGET_LARGE_CAP_SHORT,
                "mid": _cfg.MAX_TARGET_LARGE_CAP_MID,
                "long": _cfg.MAX_TARGET_LARGE_CAP_LONG,
            }
        else:
            cap_map = {
                "short": _cfg.MAX_TARGET_MIDSMALL_CAP_SHORT,
                "mid": _cfg.MAX_TARGET_MIDSMALL_CAP_MID,
                "long": _cfg.MAX_TARGET_MIDSMALL_CAP_LONG,
            }
        max_target = cap_map[tier]
    except (ImportError, AttributeError):
        max_target = (
            max_target_large_cap
            if market_cap_category == "large_cap"
            else max_target_midsmall_cap
        )

    # --- Stop loss calculation ---
    # BTST (1d): anchor SL to day's low — the natural price-action support level.
    # If price goes below today's low tomorrow, the bullish thesis is invalidated.
    # This makes SL stock-specific instead of a uniform ATR cap.
    #
    # Multi-day: ATR-based SL with a floor of 0.8× ATR so the SL is never
    # tighter than normal daily noise (prevents premature stop-outs).
    if holding_days <= 5:
        day_low = float(historical_df["Low"].iloc[-1])
        sl_from_low_pct = max((current_price - day_low) / current_price * 100, 0.0)
        buffer = 0.3 * min(holding_days, 2)            # scales with gap risk: 0.3 (1d) → 0.6 (2d+)
        stop_loss_pct = sl_from_low_pct + buffer
        stop_loss_pct = max(stop_loss_pct, 1.0)        # floor: never tighter than 1.0%
        stop_loss_pct = min(stop_loss_pct, 3.5)        # cap: never wider than 3.5%
        # Target = SL × 1.5 — more achievable in 3d sideways market; break-even WR = 40%
        target_pct = min(stop_loss_pct * 1.5, max_target)
    else:
        target_pct = daily_move_pct * holding_days * multiplier_per_day
        target_pct = min(target_pct, max_target)
        raw_stop_loss_pct = (atr * atr_stop_loss_multiplier / current_price) * 100
        # Floor: SL must be wide enough to survive normal dips for the hold period.
        # Backtest shows 100% SL hit rate at 2.5% for 20-25d large cap holds — SL
        # was firing on noise, not genuine reversals. Tier-aware floors fix this.
        if tier == "long":
            _pct_floor = config.SL_FLOOR_LONG_TIER
        elif tier == "mid":
            _pct_floor = config.SL_FLOOR_MID_TIER
        else:
            _pct_floor = 0.0
        sl_floor = max(daily_move_pct * 1.0, _pct_floor)
        if market_cap_category == "large_cap":
            atr_cap = max_stop_loss_large_cap
        else:
            atr_cap = max_stop_loss_midsmall_cap
        stop_loss_pct = max(min(raw_stop_loss_pct, atr_cap), sl_floor)

        # Pullback stop (piece 4): for swing pullback entries (mid tier, 7-15d) the
        # rising 50-day average IS the support — price has dipped toward it. Anchor the
        # SL just below the SMA50 instead of a generic ATR distance. Because price sits
        # near the average, this stop is tighter → better reward-for-risk. If price
        # breaks the 50-day, the uptrend thesis is dead (clean exit reason).
        # Floor at 1×ATR (never tighter than normal daily noise); skip the mid-tier %
        # floor on purpose — that floor would erase the tight-stop benefit. Cap unchanged
        # (deep dips already rejected by the pullback guard at SWING_PULLBACK_MAX_DEPTH_PCT).
        if pullback_mode and tier == "mid" and len(historical_df) >= 50:
            sma50 = historical_df["Close"].rolling(50).mean().iloc[-1]
            if pd.notna(sma50) and 0 < sma50 < current_price:
                try:
                    _pb_buf = config.SWING_PULLBACK_SL_BUFFER_PCT
                except (NameError, AttributeError):
                    _pb_buf = 0.3
                pb_sl_pct = (current_price - sma50) / current_price * 100 + _pb_buf
                pb_sl_pct = max(pb_sl_pct, daily_move_pct * 1.0)   # floor: 1×ATR noise guard
                pb_sl_pct = min(pb_sl_pct, atr_cap)                # cap unchanged
                stop_loss_pct = pb_sl_pct

        # Support-anchored SL: when swing support is below entry, place SL just
        # below it. This avoids tight caps causing SL < 1×ATR (H2 root cause).
        # Only applies when support gives a wider (safer) SL, up to cap×multiplier.
        # Skipped in pullback mode — SMA50 is already the anchor; widening to generic
        # S/R support would undo the tight pullback stop.
        if not pullback_mode and support_level is not None and 0 < support_level < current_price:
            try:
                import config as _cfg
                _buf = _cfg.SUPPORT_SL_BUFFER_PCT
                _max_mult = _cfg.SUPPORT_SL_MAX_MULTIPLIER
            except (ImportError, AttributeError):
                _buf = 0.3
                _max_mult = 1.5
            support_sl_pct = (current_price - support_level) / current_price * 100 + _buf
            hard_ceiling = atr_cap * _max_mult
            if stop_loss_pct < support_sl_pct <= hard_ceiling:
                stop_loss_pct = support_sl_pct

        # Minimum R:R guard — target must be at least 1.3× the SL.
        # Prevents scenarios where the SL floor pushes SL above the ATR-based target.
        if target_pct < stop_loss_pct * 1.3:
            target_pct = min(stop_loss_pct * 1.3, max_target)
        # If max_target cap is tighter than SL (mismatched caps), the trade has no
        # viable R:R — signal is invalid. Return None-equivalent so caller skips it.
        if target_pct <= stop_loss_pct:
            return None

    entry = current_price
    target_price = entry * (1 + target_pct / 100)
    stop_loss_price = entry * (1 - stop_loss_pct / 100)

    risk = entry - stop_loss_price
    reward = target_price - entry
    risk_reward = reward / risk if risk > 0 else 0

    return {
        "target_pct": round(target_pct, 2),
        "stop_loss_pct": round(stop_loss_pct, 2),
        "entry": round(entry, 2),
        "target_price": round(target_price, 2),
        "stop_loss_price": round(stop_loss_price, 2),
        "atr": round(atr, 2),
        "daily_move_pct": round(daily_move_pct, 2),
        "risk_reward": round(risk_reward, 2),
    }


def calculate_trailing_stop(
    df: pd.DataFrame, atr_period: int = 14, atr_multiplier: float = 2.0
) -> dict:
    """Calculate ATR-based trailing stop for an open position."""
    if df.empty or len(df) < atr_period + 1:
        return {"trailing_stop_price": 0, "recent_high": 0, "atr": 0, "distance_pct": 0}

    atr_series = calculate_atr(df["High"], df["Low"], df["Close"], period=atr_period)
    atr_raw = atr_series.iloc[-1]
    if pd.isna(atr_raw) or atr_raw == 0:
        return {"trailing_stop_price": 0, "recent_high": 0, "atr": 0, "distance_pct": 0}
    atr = float(atr_raw)
    recent_high = float(df["High"].iloc[-5:].max())
    current_price = float(df["Close"].iloc[-1])

    trailing_stop = recent_high - (atr * atr_multiplier)
    distance_pct = (
        ((current_price - trailing_stop) / current_price) * 100
        if current_price > 0
        else 0
    )

    return {
        "trailing_stop_price": round(trailing_stop, 2),
        "recent_high": round(recent_high, 2),
        "atr": round(atr, 2),
        "distance_pct": round(distance_pct, 2),
    }


def calculate_pyramid_signal(
    df: pd.DataFrame,
    entry_price: float,
    pyramid_level: int = 0,
    trigger_pct: float = 4.0,
) -> dict:
    """Check if a pyramid (add-on) signal should trigger."""
    if df.empty:
        return {
            "should_pyramid": False,
            "current_price": 0,
            "gain_pct": 0,
            "pyramid_level": pyramid_level,
            "reason": "No data",
        }

    current_price = float(df["Close"].iloc[-1])
    gain_pct = (
        ((current_price - entry_price) / entry_price) * 100 if entry_price > 0 else 0
    )

    should_pyramid = False
    reason = ""

    if pyramid_level >= 1:
        reason = f"Max pyramid level reached (level {pyramid_level})"
    elif gain_pct < trigger_pct:
        reason = f"Gain {gain_pct:.1f}% < trigger {trigger_pct:.1f}%"
    else:
        should_pyramid = True
        reason = f"Gain {gain_pct:.1f}% >= trigger {trigger_pct:.1f}% — pyramid recommended"

    return {
        "should_pyramid": should_pyramid,
        "current_price": round(current_price, 2),
        "gain_pct": round(gain_pct, 2),
        "pyramid_level": pyramid_level,
        "reason": reason,
    }


def detect_reversal_signal(df: pd.DataFrame, rsi_period: int = 14) -> dict:
    """Detect potential reversal signals."""
    if df.empty or len(df) < rsi_period + 5:
        return {
            "reversal_detected": False,
            "reversal_type": "none",
            "signals": [],
            "rsi": 0,
            "confidence": 0,
        }

    rsi = calculate_rsi(df["Close"], rsi_period)
    current_rsi = float(rsi.iloc[-1])
    prev_rsi = float(rsi.iloc[-2])

    signals = []
    reversal_type = "none"
    confidence = 0

    latest = df.iloc[-1]
    prev = df.iloc[-2]

    if prev_rsi < 30 and current_rsi >= 30:
        signals.append("RSI oversold bounce (crossed above 30)")
        reversal_type = "bullish"
        confidence += 30

    if prev_rsi > 70 and current_rsi <= 70:
        signals.append("RSI overbought rejection (crossed below 70)")
        reversal_type = "bearish"
        confidence += 30

    body = abs(float(latest["Close"]) - float(latest["Open"]))
    full_range = float(latest["High"]) - float(latest["Low"])
    lower_wick = min(float(latest["Open"]), float(latest["Close"])) - float(latest["Low"])

    if full_range > 0 and lower_wick / full_range > 0.6 and body / full_range < 0.3:
        signals.append("Hammer candlestick pattern")
        if reversal_type != "bearish":
            reversal_type = "bullish"
        confidence += 20

    if (
        float(prev["Close"]) < float(prev["Open"])
        and float(latest["Close"]) > float(latest["Open"])
        and float(latest["Close"]) > float(prev["Open"])
        and float(latest["Open"]) < float(prev["Close"])
    ):
        signals.append("Bullish engulfing pattern")
        reversal_type = "bullish"
        confidence += 25

    if len(df) >= 20:
        _, _, bb_lower = calculate_bollinger_bands(df["Close"], period=20)
        if float(latest["Close"]) <= float(bb_lower.iloc[-1]) * 1.01:
            signals.append("Price at/below lower Bollinger Band")
            if reversal_type != "bearish":
                reversal_type = "bullish"
            confidence += 15

    confidence = min(confidence, 100)
    reversal_detected = len(signals) > 0

    return {
        "reversal_detected": reversal_detected,
        "reversal_type": reversal_type,
        "signals": signals,
        "rsi": round(current_rsi, 2),
        "confidence": confidence,
    }


def calculate_relative_strength(
    stock_df: pd.DataFrame, benchmark_df: pd.DataFrame, period: int = 20
) -> dict:
    """Calculate relative strength of a stock vs a benchmark."""
    if (
        stock_df.empty
        or benchmark_df.empty
        or len(stock_df) < period
        or len(benchmark_df) < period
    ):
        return {
            "rs_ratio": 0,
            "stock_return_pct": 0,
            "benchmark_return_pct": 0,
            "outperforming": False,
            "error": (
                "Benchmark data unavailable"
                if (benchmark_df.empty or len(benchmark_df) < period)
                else "Stock data insufficient"
            ),
        }

    stock_close = stock_df["Close"]
    bench_close = benchmark_df["Close"]

    stock_return = (
        float(stock_close.iloc[-1]) - float(stock_close.iloc[-period])
    ) / float(stock_close.iloc[-period]) * 100
    bench_return = (
        float(bench_close.iloc[-1]) - float(bench_close.iloc[-period])
    ) / float(bench_close.iloc[-period]) * 100

    rs_ratio = (
        (1 + stock_return / 100) / (1 + bench_return / 100)
        if (1 + bench_return / 100) != 0
        else 0
    )

    return {
        "rs_ratio": round(rs_ratio, 4),
        "stock_return_pct": round(stock_return, 2),
        "benchmark_return_pct": round(bench_return, 2),
        "outperforming": rs_ratio > 1.0,
    }


def calculate_all_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """Calculate all technical indicators for a dataframe."""
    from src.core.indicators.momentum import calculate_macd
    from src.core.indicators.trend import calculate_sma, calculate_ema, calculate_adx
    from src.core.indicators.volatility import (
        calculate_volume_spike,
        calculate_atr,
        calculate_volatility,
        calculate_vwap,
    )

    df = df.copy()

    df["RSI"] = calculate_rsi(df["Close"])
    macd, signal, hist = calculate_macd(df["Close"])
    df["MACD"] = macd
    df["MACD_Signal"] = signal
    df["MACD_Hist"] = hist

    df["SMA_20"] = calculate_sma(df["Close"], 20)
    df["SMA_50"] = calculate_sma(df["Close"], 50)
    df["EMA_20"] = calculate_ema(df["Close"], 20)

    bb_upper, bb_middle, bb_lower = calculate_bollinger_bands(df["Close"])
    df["BB_Upper"] = bb_upper
    df["BB_Middle"] = bb_middle
    df["BB_Lower"] = bb_lower

    df["Volume_Spike"] = calculate_volume_spike(df["Volume"])
    df["ATR"] = calculate_atr(df["High"], df["Low"], df["Close"])
    df["ADX"] = calculate_adx(df)
    df["RSI_Slope"] = df["RSI"] - df["RSI"].shift(5)
    df["Volatility"] = calculate_volatility(df["Close"])
    df["VWAP"] = calculate_vwap(df)

    return df


def debug_all_indicators(df: pd.DataFrame, symbol: str):
    """Print full debug info for all indicators."""
    from src.core.indicators.momentum import calculate_macd
    from src.core.indicators.trend import calculate_sma
    from src.core.indicators.volatility import (
        calculate_atr,
        calculate_volume_spike,
    )

    logger.info(f"\n{'='*60}")
    logger.info(f"FULL INDICATOR DEBUG — {symbol}")
    logger.info(f"{'='*60}")

    logger.info(f"\nLast 10 candles:")
    logger.info(df[["Open", "High", "Low", "Close", "Volume"]].tail(10).to_string())
    logger.info(f"\nData range: {df.index[0]} → {df.index[-1]}")
    logger.info(f"Total candles: {len(df)}")

    close = df["Close"]
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1 / 14, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / 14, adjust=False).mean()
    rs = avg_gain / avg_loss
    rsi = 100 - (100 / (1 + rs))
    logger.info(f"\nRSI (14) last 5 values:")
    logger.info(rsi.tail(5).to_string())
    logger.info(f"Current RSI: {rsi.iloc[-1]:.2f}")

    ema12 = close.ewm(span=12, adjust=False).mean()
    ema26 = close.ewm(span=26, adjust=False).mean()
    macd_line = ema12 - ema26
    signal_line = macd_line.ewm(span=9, adjust=False).mean()
    logger.info(f"\nMACD: {macd_line.iloc[-1]:.3f}")
    logger.info(f"Signal: {signal_line.iloc[-1]:.3f}")
    logger.info(f"Histogram: {(macd_line - signal_line).iloc[-1]:.3f}")

    avg_vol = df["Volume"].tail(20).mean()
    current_vol = df["Volume"].iloc[-1]
    logger.info(f"\nVolume: {current_vol:,.0f}")
    logger.info(f"20-day avg volume: {avg_vol:,.0f}")
    logger.info(f"Volume spike ratio: {current_vol/avg_vol:.2f}x")

    latest = df.iloc[-1]
    day_range = latest["High"] - latest["Low"]
    close_pos = (
        (latest["Close"] - latest["Low"]) / day_range if day_range > 0 else 0.5
    )
    logger.info(f"\nClose position: {close_pos:.3f}")
    logger.info(
        f"  High: {latest['High']}, Low: {latest['Low']}, Close: {latest['Close']}"
    )

    atr = calculate_atr(df["High"], df["Low"], df["Close"])
    logger.info(f"\nATR (14): {atr.iloc[-1]:.2f}")
    logger.info(f"Daily move %: {(atr.iloc[-1]/close.iloc[-1]*100):.2f}%")

    sma20 = calculate_sma(close, 20).iloc[-1]
    ema20 = close.ewm(span=20, adjust=False).mean().iloc[-1]
    logger.info(f"\nSMA20: {sma20:.2f}")
    logger.info(f"EMA20: {ema20:.2f}")
    logger.info(f"Price vs SMA20: {'ABOVE' if close.iloc[-1] > sma20 else 'BELOW'}")
    logger.info(f"Price vs EMA20: {'ABOVE' if close.iloc[-1] > ema20 else 'BELOW'}")

    logger.info(f"\n{'='*60}")


