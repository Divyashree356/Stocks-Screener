"""Configuration settings for the BTST Stock Screener."""

import os
from dotenv import load_dotenv

load_dotenv()

# API Settings
DEFAULT_EXCHANGE = os.getenv("DEFAULT_EXCHANGE", "NSE")
DEFAULT_PERIOD = os.getenv("DEFAULT_PERIOD", "3mo")
CACHE_TTL = int(os.getenv("CACHE_TTL", "300"))

# Screener Settings
MIN_CONFIDENCE_THRESHOLD = int(os.getenv("MIN_CONFIDENCE_THRESHOLD", "75"))
VOLUME_SPIKE_THRESHOLD = float(os.getenv("VOLUME_SPIKE_THRESHOLD", "1.5"))
MAX_POSITIONS_PER_DAY = int(os.getenv("MAX_POSITIONS_PER_DAY", "5"))

# Holding Period Settings (in days)
DEFAULT_HOLDING_PERIOD = int(os.getenv("DEFAULT_HOLDING_PERIOD", "30"))  # 1 = BTST, 2-30 = short term

# ATR-Based Target Settings (stock-specific, data-driven)
ATR_TARGET_MULTIPLIER = float(os.getenv("ATR_TARGET_MULTIPLIER", "0.15"))  # More conservative per-day multiplier

# Legacy single caps (kept for backward compatibility)
MAX_TARGET_LARGE_CAP = float(os.getenv("MAX_TARGET_LARGE_CAP", "4.0"))
MAX_TARGET_MIDSMALL_CAP = float(os.getenv("MAX_TARGET_MIDSMALL_CAP", "6.0"))

# Target caps by holding period (tiered for better R:R on longer holds)
MAX_TARGET_LARGE_CAP_SHORT = float(os.getenv("MAX_TARGET_LARGE_CAP_SHORT", "4.0"))   # 1-5 days
MAX_TARGET_LARGE_CAP_MID = float(os.getenv("MAX_TARGET_LARGE_CAP_MID", "8.0"))      # 6-15 days
MAX_TARGET_LARGE_CAP_LONG = float(os.getenv("MAX_TARGET_LARGE_CAP_LONG", "15.0"))   # 16-30 days

MAX_TARGET_MIDSMALL_CAP_SHORT = float(os.getenv("MAX_TARGET_MIDSMALL_CAP_SHORT", "6.0"))
MAX_TARGET_MIDSMALL_CAP_MID = float(os.getenv("MAX_TARGET_MIDSMALL_CAP_MID", "12.0"))
MAX_TARGET_MIDSMALL_CAP_LONG = float(os.getenv("MAX_TARGET_MIDSMALL_CAP_LONG", "20.0"))

# ATR Stop Loss (replaces fixed STOP_LOSS_PERCENT in screener)
ATR_STOP_LOSS_MULTIPLIER = float(os.getenv("ATR_STOP_LOSS_MULTIPLIER", "1.5"))  # Wider SL for normal volatility
MAX_STOP_LOSS_LARGE_CAP = float(os.getenv("MAX_STOP_LOSS_LARGE_CAP", "2.5"))   # Wider SL for normal volatility
MAX_STOP_LOSS_MIDSMALL_CAP = float(os.getenv("MAX_STOP_LOSS_MIDSMALL_CAP", "4.0"))  # Wider SL for normal volatility

# Legacy fixed settings (kept as fallback only)
STOP_LOSS_PERCENT = float(os.getenv("STOP_LOSS_PERCENT", "2.0"))  # Legacy fallback SL %

# RSI Settings
RSI_PERIOD = int(os.getenv("RSI_PERIOD", "14"))
RSI_OVERBOUGHT = int(os.getenv("RSI_OVERBOUGHT", "70"))
RSI_OVERSOLD = int(os.getenv("RSI_OVERSOLD", "30"))

# Scoring Weights (must sum to 100)
VOLUME_WEIGHT = int(os.getenv("VOLUME_WEIGHT", "30"))
MOMENTUM_WEIGHT = int(os.getenv("MOMENTUM_WEIGHT", "25"))
TECHNICAL_WEIGHT = int(os.getenv("TECHNICAL_WEIGHT", "25"))
PATTERN_WEIGHT = int(os.getenv("PATTERN_WEIGHT", "20"))

# Validate weights sum to 100
if VOLUME_WEIGHT + MOMENTUM_WEIGHT + TECHNICAL_WEIGHT + PATTERN_WEIGHT != 100:
    raise ValueError("Scoring weights must sum to 100")

# Market Regime Settings
REGIME_SIDEWAYS_ADJUSTMENT = int(os.getenv("REGIME_SIDEWAYS_ADJUSTMENT", "10"))
REGIME_BEAR_ADJUSTMENT = int(os.getenv("REGIME_BEAR_ADJUSTMENT", "25"))  # Effectively filters bear market signals
REGIME_CACHE_MINUTES = int(os.getenv("REGIME_CACHE_MINUTES", "60"))

# Events Calendar Settings
EVENTS_LOOKAHEAD_DAYS = int(os.getenv("EVENTS_LOOKAHEAD_DAYS", "3"))

# Backtesting Settings
BACKTEST_DB_PATH = os.getenv("BACKTEST_DB_PATH", "data/backtest.db")
BACKTEST_MIN_PERIOD = os.getenv("BACKTEST_MIN_PERIOD", "6mo")
BACKTEST_MAX_HOLDING_DAYS = int(os.getenv("BACKTEST_MAX_HOLDING_DAYS", "30"))
BACKTEST_MIN_HOLD_DAYS = int(os.getenv("BACKTEST_MIN_HOLD_DAYS", "5"))  # Time-based stop filter — don't check SL for first N days
CATASTROPHIC_DROP_PCT = float(os.getenv("CATASTROPHIC_DROP_PCT", "5.0"))  # Immediate exit if price drops >X% in single day

# Delivery % Thresholds (for volume sub-score, max 15 pts)
DELIVERY_HIGH_THRESHOLD = int(os.getenv("DELIVERY_HIGH_THRESHOLD", "60"))    # 15 pts
DELIVERY_MID_THRESHOLD = int(os.getenv("DELIVERY_MID_THRESHOLD", "40"))      # 10 pts
DELIVERY_LOW_THRESHOLD = int(os.getenv("DELIVERY_LOW_THRESHOLD", "20"))      # 5 pts

# Volume Analysis
VOLUME_AVG_PERIOD = int(os.getenv("VOLUME_AVG_PERIOD", "20"))

# Risk Management
MAX_POSITION_SIZE_PERCENT = int(os.getenv("MAX_POSITION_SIZE_PERCENT", "10"))
MAX_SECTOR_EXPOSURE = int(os.getenv("MAX_SECTOR_EXPOSURE", "30"))

# Position Sizing
MAX_CAPITAL_PER_TRADE_PCT = float(os.getenv("MAX_CAPITAL_PER_TRADE_PCT", "15.0"))   # Max % of capital per single trade
MAX_CAPITAL_DEPLOYED_PCT = float(os.getenv("MAX_CAPITAL_DEPLOYED_PCT", "60.0"))      # Max % of total capital deployed at once
MAX_OPEN_POSITIONS = int(os.getenv("MAX_OPEN_POSITIONS", "8"))                        # Max number of open positions
MIN_POSITION_VALUE = float(os.getenv("MIN_POSITION_VALUE", "10000"))                  # Min ₹ per position

# Pyramid Settings
PYRAMID_TRIGGER_PCT = float(os.getenv("PYRAMID_TRIGGER_PCT", "4.0"))                  # Add to winning position at +4%
PYRAMID_SIZE_PCT = float(os.getenv("PYRAMID_SIZE_PCT", "50.0"))                        # Pyramid = 50% of original position
PYRAMID_MAX_POSITION_PCT = float(os.getenv("PYRAMID_MAX_POSITION_PCT", "25.0"))        # Max % of capital in one stock (incl. pyramid)

# File Paths
DATA_DIR = os.getenv("DATA_DIR", "data")
CACHE_DIR = os.path.join(DATA_DIR, "cache")
WATCHLIST_FILE = os.path.join(DATA_DIR, "watchlist.txt")
POSITIONS_FILE = os.path.join(DATA_DIR, "positions.json")
HISTORY_DIR = os.path.join(DATA_DIR, "history")

# Ensure directories exist
os.makedirs(CACHE_DIR, exist_ok=True)
os.makedirs(HISTORY_DIR, exist_ok=True)