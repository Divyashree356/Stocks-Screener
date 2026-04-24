"""Technical indicators split by category."""

# Re-export all indicator functions for clean imports
from src.core.indicators.momentum import (
    calculate_rsi,
    calculate_macd,
    calculate_momentum,
    get_rsi_signal,
    get_macd_signal,
)
from src.core.indicators.trend import (
    calculate_sma,
    calculate_ema,
    calculate_adx,
    calculate_support_resistance,
    calculate_swing_support_resistance,
    is_near_support,
    is_near_resistance,
)
from src.core.indicators.volatility import (
    calculate_atr,
    calculate_bollinger_bands,
    calculate_volume_spike,
    calculate_volatility,
    detect_consolidation_breakout,
)
from src.core.indicators.signals import (
    calculate_close_position,
    get_dynamic_target,
    calculate_trailing_stop,
    calculate_pyramid_signal,
    detect_reversal_signal,
    calculate_relative_strength,
    calculate_all_indicators,
    debug_all_indicators,
)

__all__ = [
    # Momentum
    "calculate_rsi", "calculate_macd", "calculate_momentum",
    "get_rsi_signal", "get_macd_signal",
    # Trend
    "calculate_sma", "calculate_ema", "calculate_adx",
    "calculate_support_resistance", "calculate_swing_support_resistance",
    "is_near_support", "is_near_resistance",
    # Volatility
    "calculate_atr", "calculate_bollinger_bands",
    "calculate_volume_spike", "calculate_volatility",
    "detect_consolidation_breakout",
    # Signals
    "calculate_close_position", "get_dynamic_target",
    "calculate_trailing_stop", "calculate_pyramid_signal",
    "detect_reversal_signal", "calculate_relative_strength",
    "calculate_all_indicators", "debug_all_indicators",
]