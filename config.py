"""Configuration settings for the BTST Stock Screener."""

import os
from dotenv import load_dotenv

load_dotenv()

# Screener Settings
MIN_CONFIDENCE_THRESHOLD = int(os.getenv("MIN_CONFIDENCE_THRESHOLD", "75"))
MIN_CONFIDENCE_BULL = int(os.getenv("MIN_CONFIDENCE_BULL", "65"))  # lower threshold in confirmed bull (ADX>25 + above EMA50&200)
MIN_CONFIDENCE_SWING = int(os.getenv("MIN_CONFIDENCE_SWING", "70"))  # swing mode threshold (backtest confirmed: 70 → 61.4% win rate)

# Holding Period Settings (in days)
DEFAULT_HOLDING_PERIOD = int(os.getenv("DEFAULT_HOLDING_PERIOD", "30"))  # 1 = BTST, 2-30 = short term

# Portfolio lookback — positions older than this are treated as long-term and skipped
# in portfolio scan and avg-candidates
PORTFOLIO_LOOKBACK_DAYS = int(os.getenv("PORTFOLIO_LOOKBACK_DAYS", "45"))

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
ATR_STOP_LOSS_MULTIPLIER = float(os.getenv("ATR_STOP_LOSS_MULTIPLIER", "1.5"))
MAX_STOP_LOSS_LARGE_CAP = float(os.getenv("MAX_STOP_LOSS_LARGE_CAP", "2.5"))        # BTST/swing (1-15d)
MAX_STOP_LOSS_MIDSMALL_CAP = float(os.getenv("MAX_STOP_LOSS_MIDSMALL_CAP", "4.0"))  # BTST/swing (1-15d)
# Wider caps for long mode (20-30d) — 2.5% is hit by normal noise over 30 days
MAX_STOP_LOSS_LARGE_CAP_LONG = float(os.getenv("MAX_STOP_LOSS_LARGE_CAP_LONG", "5.0"))
MAX_STOP_LOSS_MIDSMALL_CAP_LONG = float(os.getenv("MAX_STOP_LOSS_MIDSMALL_CAP_LONG", "7.0"))

# Minimum Risk:Reward ratio — BUY signals below this are downgraded to HOLD
MIN_RISK_REWARD = float(os.getenv("MIN_RISK_REWARD", "1.8"))

# ATR Volatility Filter — confidence penalty for excessively volatile stocks
# Thresholds are ATR as % of price (daily_move_pct). Tier-aware defaults:
#   Short (BTST):  warn > 4%, heavy > 5%
#   Medium:        warn > 5%, heavy > 7%
#   Long:          warn > 6%, heavy > 9%
ATR_VOLATILITY_WARN_SHORT  = float(os.getenv("ATR_VOLATILITY_WARN_SHORT",  "4.0"))
ATR_VOLATILITY_HEAVY_SHORT = float(os.getenv("ATR_VOLATILITY_HEAVY_SHORT", "5.0"))
ATR_VOLATILITY_WARN_MED    = float(os.getenv("ATR_VOLATILITY_WARN_MED",    "5.0"))
ATR_VOLATILITY_HEAVY_MED   = float(os.getenv("ATR_VOLATILITY_HEAVY_MED",   "7.0"))
ATR_VOLATILITY_WARN_LONG   = float(os.getenv("ATR_VOLATILITY_WARN_LONG",   "6.0"))
ATR_VOLATILITY_HEAVY_LONG  = float(os.getenv("ATR_VOLATILITY_HEAVY_LONG",  "9.0"))

# RSI Settings
RSI_PERIOD = int(os.getenv("RSI_PERIOD", "14"))

# BTST scoring weights (must sum to 100)
VOLUME_WEIGHT = int(os.getenv("VOLUME_WEIGHT", "35"))
MOMENTUM_WEIGHT = int(os.getenv("MOMENTUM_WEIGHT", "25"))
TECHNICAL_WEIGHT = int(os.getenv("TECHNICAL_WEIGHT", "28"))
PATTERN_WEIGHT = int(os.getenv("PATTERN_WEIGHT", "12"))

# Validate BTST weights sum to 100
if VOLUME_WEIGHT + MOMENTUM_WEIGHT + TECHNICAL_WEIGHT + PATTERN_WEIGHT != 100:
    raise ValueError("Scoring weights must sum to 100")

# Swing mode scoring weights (must sum to 100)
# Technical is primary for 7-15d holds; volume matters less than accumulation pattern
SWING_VOLUME_WEIGHT    = int(os.getenv("SWING_VOLUME_WEIGHT",    "20"))
SWING_MOMENTUM_WEIGHT  = int(os.getenv("SWING_MOMENTUM_WEIGHT",  "25"))
SWING_TECHNICAL_WEIGHT = int(os.getenv("SWING_TECHNICAL_WEIGHT", "40"))
SWING_PATTERN_WEIGHT   = int(os.getenv("SWING_PATTERN_WEIGHT",   "15"))

if SWING_VOLUME_WEIGHT + SWING_MOMENTUM_WEIGHT + SWING_TECHNICAL_WEIGHT + SWING_PATTERN_WEIGHT != 100:
    raise ValueError("Swing scoring weights must sum to 100")

MIN_CONFIDENCE_LONG = int(os.getenv("MIN_CONFIDENCE_LONG", "70"))  # bull only, 20-30d positional holds

# Long mode scoring weights (must sum to 100)
# Fundamentals matter for 20-30d holds; institutional accumulation > single-day spikes
LONG_TECHNICAL_WEIGHT    = int(os.getenv("LONG_TECHNICAL_WEIGHT",    "35"))
LONG_FUNDAMENTALS_WEIGHT = int(os.getenv("LONG_FUNDAMENTALS_WEIGHT", "30"))
LONG_MOMENTUM_WEIGHT     = int(os.getenv("LONG_MOMENTUM_WEIGHT",     "20"))
LONG_VOLUME_WEIGHT       = int(os.getenv("LONG_VOLUME_WEIGHT",       "15"))

if LONG_TECHNICAL_WEIGHT + LONG_FUNDAMENTALS_WEIGHT + LONG_MOMENTUM_WEIGHT + LONG_VOLUME_WEIGHT != 100:
    raise ValueError("Long mode scoring weights must sum to 100")

# Market Regime Settings
REGIME_SIDEWAYS_ADJUSTMENT = int(os.getenv("REGIME_SIDEWAYS_ADJUSTMENT", "10"))
REGIME_BEAR_ADJUSTMENT = int(os.getenv("REGIME_BEAR_ADJUSTMENT", "25"))  # Effectively filters bear market signals
REGIME_CACHE_MINUTES = int(os.getenv("REGIME_CACHE_MINUTES", "60"))

# Events Calendar Settings
EVENTS_LOOKAHEAD_DAYS = int(os.getenv("EVENTS_LOOKAHEAD_DAYS", "3"))

# Backtesting Settings
BACKTEST_MIN_HOLD_DAYS = int(os.getenv("BACKTEST_MIN_HOLD_DAYS", "5"))        # Breathing period for swing (6-15d holds)
BACKTEST_MIN_HOLD_DAYS_LONG = int(os.getenv("BACKTEST_MIN_HOLD_DAYS_LONG", "10"))  # Breathing period for long (20-30d holds)

# Delivery % Thresholds (for volume sub-score, max 15 pts)
DELIVERY_HIGH_THRESHOLD = int(os.getenv("DELIVERY_HIGH_THRESHOLD", "60"))    # 15 pts
DELIVERY_MID_THRESHOLD = int(os.getenv("DELIVERY_MID_THRESHOLD", "40"))      # 10 pts
DELIVERY_LOW_THRESHOLD = int(os.getenv("DELIVERY_LOW_THRESHOLD", "20"))      # 5 pts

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
WATCHLIST_FILE = os.path.join(DATA_DIR, "watchlist.txt")