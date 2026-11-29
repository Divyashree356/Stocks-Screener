"""Configuration settings for the BTST Stock Screener."""

import os
from dotenv import load_dotenv

load_dotenv()

# Scoring version — bump this whenever scoring logic changes in scoring_*.py / scoring_long.py /
# scoring_swing.py. Included in signal cache hash so stale caches are never silently loaded.
SCORING_VERSION = int(os.getenv("SCORING_VERSION", "44"))  # 44: removed v43 RSI-slope>3 pullback bonus — A/B'd on nifty100 3y walk-forward (2026-08-03), came back INERT (identical trade counts 228 TRAIN/79 HOLDOUT, ₹ diff = rounding noise). Never fires: pullback_uptrend_guard requires rising SMA50+SMA200+RS>0, which almost never coincides with sideways/bear regime classification — the guard that makes pullback safe also starves this bonus of any chance to trigger. Removed as dead code rather than kept unvalidated. 43: wire RSI-slope>3 bonus (+3, sideways/bear) into pullback momentum scorer — was breakout-only; shipped UNVALIDATED (see v44). 33: RS off completed candle (not today's partial bar); 34: live delivery from bhavcopy DB (last completed day) not flaky per-symbol fetch → deterministic scans, matches sim path; 37: swing pullback entry (flag SWING_PULLBACK_ENABLED, default OFF) — pullback scorer + falling-knife guard + SMA50-anchored stop + pullback technical branches (pieces 2-4 + option 1), all flag-gated; 39: revert untested ADX 15-20 graduation that had leaked into the breakout/baseline path — restored v34 hard adx<20→0 gate (OFF-path = true HEAD baseline); 40: pullback entry now DEFAULT for swing (validated nifty100 3y walk-forward — beats breakout on WR/per-trade/total P&L + generalizes); default swing universe nifty50→nifty100; 41: bug 9 fix — get_dynamic_target callers (screener/paper_trader/position_tracker) now pass market_cap_category so mid/small-caps get their wider target+SL caps (was defaulting large_cap → mid/small winners capped short, SLs too tight). Validated nifty100 3y: HOLDOUT 60.3% WR / ₹+7,536, TRAIN 199 trades @ 59.3% — clean baseline. (Pullback trend-RS gate experiment tried + REJECTED here, not shipped: +26% dip signals but −3.8pp HOLDOUT WR — 5d RS filters correctly.); 42: confidence determinism fix — partial-candle detection now market-hours-aware. During market hours today's bar is ALWAYS partial (score off yesterday's locked candle); v33 anchored RS but confidence still flipped when intraday volume crossed 60% of 20d avg → mid-session bar (BSE seen swinging 57→76 across same-day runs). Volume heuristic kept as closed-market fallback. EOD scans unchanged.

# Screener Settings
MIN_CONFIDENCE_THRESHOLD = int(os.getenv("MIN_CONFIDENCE_THRESHOLD", "75"))
MIN_CONFIDENCE_BULL = int(os.getenv("MIN_CONFIDENCE_BULL", "65"))  # lower threshold in confirmed bull (ADX>25 + above EMA50&200)
MIN_CONFIDENCE_SWING = int(os.getenv("MIN_CONFIDENCE_SWING", "80"))  # data-confirmed optimal (May-02 sweep + 2y backtest: 80-90 band 36.3% WR vs 70-80 at 25%); re-checked on pullback 2026-11-16: 70 → HOLDOUT 54.5% vs 56.5% @80, keep 80
# P3-2 (2026-11-28): swing hold period, ONE value for live tiers + sim default.
# 3y nifty100 A/B: 7d HOLDOUT ₹+2,226 · 10d ₹+2,538 (60.7% WR) · 15d ₹−42 (50.8% WR).
# Live used to try 7/10/15 and picked 15d on 37/40 stocks (bigger target → bigger R:R → won the rank).
SWING_HOLD_DAYS = int(os.getenv("SWING_HOLD_DAYS", "10"))

# Holding Period Settings (in days)
DEFAULT_HOLDING_PERIOD = int(os.getenv("DEFAULT_HOLDING_PERIOD", "30"))  # 1 = BTST, 2-30 = short term

# Portfolio lookback — positions older than this are treated as long-term and skipped
# in portfolio scan and avg-candidates
PORTFOLIO_LOOKBACK_DAYS = int(os.getenv("PORTFOLIO_LOOKBACK_DAYS", "45"))

# ATR-Based Target Settings (stock-specific, data-driven)
ATR_TARGET_MULTIPLIER = float(os.getenv("ATR_TARGET_MULTIPLIER", "0.15"))  # More conservative per-day multiplier

# Legacy single caps — used by screener.py and paper_trader.py (tiered caps below are defined but unused).
# Deprecation: migrate callers to tiered caps once holding_days is threaded through to dynamic_target.
MAX_TARGET_LARGE_CAP = float(os.getenv("MAX_TARGET_LARGE_CAP", "7.0"))      # simulation confirmed: 7% → better R:R vs 4%
MAX_TARGET_MIDSMALL_CAP = float(os.getenv("MAX_TARGET_MIDSMALL_CAP", "10.0"))  # simulation confirmed: 10% → better R:R vs 6%

# Target caps by holding period (tiered for better R:R on longer holds) — NOT YET WIRED UP
MAX_TARGET_LARGE_CAP_SHORT = float(os.getenv("MAX_TARGET_LARGE_CAP_SHORT", "4.0"))   # 1-5 days
MAX_TARGET_LARGE_CAP_MID = float(os.getenv("MAX_TARGET_LARGE_CAP_MID", "8.0"))      # 6-15 days
MAX_TARGET_LARGE_CAP_LONG = float(os.getenv("MAX_TARGET_LARGE_CAP_LONG", "15.0"))   # 16-30 days

MAX_TARGET_MIDSMALL_CAP_SHORT = float(os.getenv("MAX_TARGET_MIDSMALL_CAP_SHORT", "6.0"))
MAX_TARGET_MIDSMALL_CAP_MID = float(os.getenv("MAX_TARGET_MIDSMALL_CAP_MID", "12.0"))
MAX_TARGET_MIDSMALL_CAP_LONG = float(os.getenv("MAX_TARGET_MIDSMALL_CAP_LONG", "20.0"))

# ATR Stop Loss (replaces fixed STOP_LOSS_PERCENT in screener)
ATR_STOP_LOSS_MULTIPLIER = float(os.getenv("ATR_STOP_LOSS_MULTIPLIER", "1.5"))
# Long mode uses wider SL — 1.5× ATR triggers on normal noise for 25d holds (sim: 54% SL hit rate at 1.5×)
ATR_STOP_LOSS_MULTIPLIER_LONG = float(os.getenv("ATR_STOP_LOSS_MULTIPLIER_LONG", "2.0"))
MAX_STOP_LOSS_LARGE_CAP = float(os.getenv("MAX_STOP_LOSS_LARGE_CAP", "2.5"))        # BTST/swing (1-15d)
MAX_STOP_LOSS_MIDSMALL_CAP = float(os.getenv("MAX_STOP_LOSS_MIDSMALL_CAP", "4.0"))  # BTST/swing (1-15d)
# Wider caps for long mode (20-30d) — 2.5% is hit by normal noise over 30 days
MAX_STOP_LOSS_LARGE_CAP_LONG = float(os.getenv("MAX_STOP_LOSS_LARGE_CAP_LONG", "5.0"))
MAX_STOP_LOSS_MIDSMALL_CAP_LONG = float(os.getenv("MAX_STOP_LOSS_MIDSMALL_CAP_LONG", "7.0"))
# SL floors by holding tier — backtest-derived: 100% SL hit rate at 2.5% for 20-25d holds
SL_FLOOR_MID_TIER  = float(os.getenv("SL_FLOOR_MID_TIER",  "3.5"))  # 6-15d: absorb normal 2-3% dips
SL_FLOOR_LONG_TIER = float(os.getenv("SL_FLOOR_LONG_TIER", "4.0"))  # 16-30d: avg loss was 3.87% at SL

# Minimum Risk:Reward ratio — mode-specific floors
MIN_RISK_REWARD        = float(os.getenv("MIN_RISK_REWARD",       "1.8"))  # btst default
MIN_RISK_REWARD_SWING  = float(os.getenv("MIN_RISK_REWARD_SWING", "1.5"))  # swing: shorter hold, lower floor
MIN_RISK_REWARD_LONG   = float(os.getenv("MIN_RISK_REWARD_LONG",  "2.0"))  # long: wider reward needed

# Support-anchored SL (medium/long tier): place SL just below nearest swing support
# instead of capping at MAX_STOP_LOSS_*. Only applies when support is within range.
SUPPORT_SL_BUFFER_PCT = float(os.getenv("SUPPORT_SL_BUFFER_PCT", "0.3"))      # % gap below support level
SUPPORT_SL_MAX_MULTIPLIER = float(os.getenv("SUPPORT_SL_MAX_MULTIPLIER", "1.5"))  # cap = ATR_cap × this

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

# FII activity thresholds for swing mode
FII_SELL_STREAK_MILD   = int(os.getenv("FII_SELL_STREAK_MILD",   "2"))   # 2d selling → -5pts
FII_SELL_STREAK_STRONG = int(os.getenv("FII_SELL_STREAK_STRONG", "4"))   # 4d selling → -10pts

# India VIX thresholds for overnight risk assessment (BTST/Swing only)
VIX_LOW      = float(os.getenv("VIX_LOW",      "15"))   # below = calm, full size
VIX_MODERATE = float(os.getenv("VIX_MODERATE", "22"))   # above = reduce size 50%
VIX_HIGH     = float(os.getenv("VIX_HIGH",     "25"))   # above = high risk warning
VIX_LONG_GATE = float(os.getenv("VIX_LONG_GATE", "20")) # long mode suppressed above this (20-30d holds need calm market)
VIX_HALVE_POSITION_THRESHOLD = float(os.getenv("VIX_HALVE_POSITION_THRESHOLD", "20"))  # halve position size above this
REGIME_EXIT_MIN_DAYS     = int(os.getenv("REGIME_EXIT_MIN_DAYS", "10"))         # earliest day for regime-aware early exit
REGIME_EXIT_FLOAT_BAND   = float(os.getenv("REGIME_EXIT_FLOAT_BAND", "1.0"))   # exit if return within ±this% in sideways/bear

# Partial candle threshold — today's candle treated as incomplete below this fraction of 20d avg volume.
# 0.6 = candle only used after ~60% of avg volume traded (typically mid-afternoon).
# Below threshold → use yesterday's complete candle for scoring.
PARTIAL_CANDLE_VOLUME_THRESHOLD = float(os.getenv("PARTIAL_CANDLE_VOLUME_THRESHOLD", "0.6"))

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
SWING_VOLUME_WEIGHT    = int(os.getenv("SWING_VOLUME_WEIGHT",    "10"))   # delivery only (spike+accum zeroed v26-v29)
SWING_MOMENTUM_WEIGHT  = int(os.getenv("SWING_MOMENTUM_WEIGHT",  "35"))   # +10 from volume; RS is strongest predictor
SWING_TECHNICAL_WEIGHT = int(os.getenv("SWING_TECHNICAL_WEIGHT", "40"))   # reverted (v30 ceiling effect confirmed)
SWING_PATTERN_WEIGHT   = int(os.getenv("SWING_PATTERN_WEIGHT",   "15"))

if SWING_VOLUME_WEIGHT + SWING_MOMENTUM_WEIGHT + SWING_TECHNICAL_WEIGHT + SWING_PATTERN_WEIGHT != 100:
    raise ValueError("Swing scoring weights must sum to 100")

# --- Swing pullback-entry (ROADMAP 6d) — OFF by default ---
# When True, swing momentum/technical reward a healthy DIP in a confirmed uptrend
# (price pulled back near a rising EMA20/SMA50, RSI cooled to ~40-50) instead of the
# default breakout thesis (at the 60d high). VALIDATED 2026-06-08 on nifty100 3y
# walk-forward: pullback HOLDOUT 60.3% WR / +0.64% per trade / ₹+7,397 vs breakout
# 51.5% / +0.09% / ₹+4,433 — wins WR, per-trade, total P&L AND generalizes (Δ+1.6pp
# vs breakout Δ−5.6pp). Robust across both regimes (bull train + bear holdout). Now the
# DEFAULT swing entry. Set SWING_PULLBACK_ENABLED=false to fall back to breakout.
# NOTE: needs a dispersed universe (nifty100) — nifty50 starves it (~22 trades/2y).
SWING_PULLBACK_ENABLED        = os.getenv("SWING_PULLBACK_ENABLED", "true").lower() == "true"
SWING_PULLBACK_MA_ATR_MULT    = float(os.getenv("SWING_PULLBACK_MA_ATR_MULT",    "1.0"))   # within N×ATR of EMA20/SMA50 = "at support"
SWING_PULLBACK_EXTENDED_ATR   = float(os.getenv("SWING_PULLBACK_EXTENDED_ATR",   "2.5"))   # beyond N×ATR above MA = extended (chasing) → penalty
SWING_PULLBACK_RSI_LOW        = float(os.getenv("SWING_PULLBACK_RSI_LOW",        "40"))    # healthy-dip RSI band low
SWING_PULLBACK_RSI_HIGH       = float(os.getenv("SWING_PULLBACK_RSI_HIGH",       "52"))    # healthy-dip RSI band high
SWING_PULLBACK_MAX_DEPTH_PCT  = float(os.getenv("SWING_PULLBACK_MAX_DEPTH_PCT",  "15"))    # dip deeper than N% below 60d high = breakdown, not pullback (falling-knife guard)
SWING_PULLBACK_SL_BUFFER_PCT  = float(os.getenv("SWING_PULLBACK_SL_BUFFER_PCT",  "0.3"))   # SL sits this % below SMA50 anchor (piece 4 — stop under the dip)

MIN_CONFIDENCE_LONG = int(os.getenv("MIN_CONFIDENCE_LONG", "60"))  # bull only, 20-30d positional holds
LONG_FLAT_BASE_BONUS = int(os.getenv("LONG_FLAT_BASE_BONUS", "10"))  # confidence bonus for flat base pattern (was 8; consistently +1.9-2.6pp WR lift)
LONG_FLAT_BASE_MAX_EXTENSION_PCT = float(os.getenv("LONG_FLAT_BASE_MAX_EXTENSION_PCT", "8.0"))  # O'Neil: don't buy >8% above base pivot (late entry)

# Long mode scoring weights (must sum to 100)
# Momentum primary (40%): RS/60d return leaders protect downside in bear markets.
# Technical secondary (30%): SMA200 works as a filter, not a primary selector —
# heavy weighting shifts selection to "above SMA200" stocks that still fall in bear markets.
# Context (sector strength) is scored separately in screener (up to ±10 pts)
LONG_TECHNICAL_WEIGHT    = int(os.getenv("LONG_TECHNICAL_WEIGHT",    "30"))
LONG_MOMENTUM_WEIGHT     = int(os.getenv("LONG_MOMENTUM_WEIGHT",     "40"))
LONG_VOLUME_WEIGHT       = int(os.getenv("LONG_VOLUME_WEIGHT",       "20"))
LONG_FUNDAMENTALS_WEIGHT = int(os.getenv("LONG_FUNDAMENTALS_WEIGHT", "10"))  # context/sector bucket

if LONG_TECHNICAL_WEIGHT + LONG_MOMENTUM_WEIGHT + LONG_VOLUME_WEIGHT + LONG_FUNDAMENTALS_WEIGHT != 100:
    raise ValueError("Long mode scoring weights must sum to 100")

# Minimum confidence for large cap long signals — large caps track index, need stronger setup
LONG_MIN_CONFIDENCE_LARGE_CAP = int(os.getenv("LONG_MIN_CONFIDENCE_LARGE_CAP", "75"))

# ── Investment Mode (Phase 1: fundamentals archive + 2-stage scorer) ──────────────
# 6mo+ long-term investment screener — replaces 20-30d long mode (see
# docs/superpowers/specs/2026-08-04-long-term-investment-screener-design.md).
# Not yet wired to screener.py/CLI — Phase 2. Defaults below are initial values,
# to be tuned via investment_backtester.py once it exists, same workflow as every
# other threshold in this file.

INVESTMENT_DISCLOSURE_LAG_DAYS = int(os.getenv("INVESTMENT_DISCLOSURE_LAG_DAYS", "45"))

# Stage 1 quality gate
INVESTMENT_QUALITY_MIN_SCORE = int(os.getenv("INVESTMENT_QUALITY_MIN_SCORE", "3"))
# out of 7 (was 5 pre-Finding-6; two multi-year checks -- debt trend + earnings
# consistency -- were added but this threshold was deliberately left unchanged.
# 3-of-7 (43%) vs the original 3-of-5 (60%) is untuned -- Phase 1 is not yet wired to
# live scoring, so there's no data to calibrate against yet. Revalidate with a
# backtest before Phase 2 wires this gate live. See scoring_investment.py.
INVESTMENT_SECTOR_PE_TOLERANCE_PCT = float(os.getenv("INVESTMENT_SECTOR_PE_TOLERANCE_PCT", "20.0"))  # PE within +20% of sector avg = acceptable
INVESTMENT_OWN_PE_BAND_MIN_DAYS = int(os.getenv("INVESTMENT_OWN_PE_BAND_MIN_DAYS", "126"))  # ~6mo trading days before own-PE-band check activates (fail-open below this)
INVESTMENT_OWN_PE_BAND_MAX_PERCENTILE = float(os.getenv("INVESTMENT_OWN_PE_BAND_MAX_PERCENTILE", "70.0"))  # current PE must be <= this percentile of its own trailing history

# Stage 2 entry-timing weights (must sum to 100)
INVESTMENT_TECHNICAL_WEIGHT = int(os.getenv("INVESTMENT_TECHNICAL_WEIGHT", "40"))
INVESTMENT_OWNERSHIP_WEIGHT = int(os.getenv("INVESTMENT_OWNERSHIP_WEIGHT", "35"))
INVESTMENT_SECTOR_WEIGHT    = int(os.getenv("INVESTMENT_SECTOR_WEIGHT",    "25"))

if INVESTMENT_TECHNICAL_WEIGHT + INVESTMENT_OWNERSHIP_WEIGHT + INVESTMENT_SECTOR_WEIGHT != 100:
    raise ValueError("Investment Stage 2 weights must sum to 100")

MIN_CONFIDENCE_INVESTMENT = int(os.getenv("MIN_CONFIDENCE_INVESTMENT", "65"))

# Stage 2 percentile ranking is only meaningful with enough candidates -- below this,
# even the best of a tiny eligible universe would score ~100 on relative rank alone.
INVESTMENT_MIN_UNIVERSE_SIZE = int(os.getenv("INVESTMENT_MIN_UNIVERSE_SIZE", "5"))

# Market Regime Settings
REGIME_SIDEWAYS_ADJUSTMENT = int(os.getenv("REGIME_SIDEWAYS_ADJUSTMENT", "10"))
REGIME_BEAR_ADJUSTMENT = int(os.getenv("REGIME_BEAR_ADJUSTMENT", "25"))  # Effectively filters bear market signals
REGIME_CACHE_MINUTES = int(os.getenv("REGIME_CACHE_MINUTES", "60"))
# Regime classifier (shared live + sim, P1-3). Bull needs ADX > BULL_MIN, bear ADX > BEAR_MIN.
# Bear: sim used 20, live 25. A/B 2026-11-16 (nifty100 3y swing): HOLDOUT tie (56.7% ₹3,306 @20
# vs 56.5% ₹3,363 @25), TRAIN 57.4→58.6% → 25 kept (= old live, symmetric with bull).
REGIME_BULL_ADX_MIN = float(os.getenv("REGIME_BULL_ADX_MIN", "25"))
REGIME_BEAR_ADX_MIN = float(os.getenv("REGIME_BEAR_ADX_MIN", "25"))

# Relative Strength vs Nifty
RS_LOOKBACK_BTST             = int(os.getenv("RS_LOOKBACK_BTST", "3"))
RS_LOOKBACK_SWING            = int(os.getenv("RS_LOOKBACK_SWING", "5"))
RS_LOOKBACK_LONG             = int(os.getenv("RS_LOOKBACK_LONG", "25"))  # 10→25: short-term RS predicts mean reversion; 25d = sector rotation signal
RS_STRONG_THRESHOLD          = float(os.getenv("RS_STRONG_THRESHOLD", "2.0"))   # % outperformance → BUY gate
RS_WEAK_THRESHOLD            = float(os.getenv("RS_WEAK_THRESHOLD", "0.0"))     # % outperformance → WATCH gate
RS_BULL_DRAG_THRESHOLD       = float(os.getenv("RS_BULL_DRAG_THRESHOLD", "-3.0"))  # underperforming in bull → downgrade
RS_BUY_CONFIDENCE_SIDEWAYS   = int(os.getenv("RS_BUY_CONFIDENCE_SIDEWAYS", "70"))
RS_WATCH_CONFIDENCE_SIDEWAYS = int(os.getenv("RS_WATCH_CONFIDENCE_SIDEWAYS", "75"))
RS_BUY_CONFIDENCE_BEAR       = int(os.getenv("RS_BUY_CONFIDENCE_BEAR", "82"))
RS_WATCH_CONFIDENCE_BEAR     = int(os.getenv("RS_WATCH_CONFIDENCE_BEAR", "88"))
# RS scoring bonus/penalty points (applied to momentum score in all modes)
RS_SCORE_T3                  = int(os.getenv("RS_SCORE_T3",  "5"))   # rs > 3% → +5 pts
RS_SCORE_T2                  = int(os.getenv("RS_SCORE_T2",  "4"))   # rs > 2% → +4 pts
RS_SCORE_T1                  = int(os.getenv("RS_SCORE_T1",  "3"))   # rs > 1% → +3 pts
RS_SCORE_T0                  = int(os.getenv("RS_SCORE_T0",  "2"))   # rs > 0% → +2 pts
RS_SCORE_NEG1                = int(os.getenv("RS_SCORE_NEG1", "-2")) # rs < -1% → -2 pts
RS_SCORE_NEG2                = int(os.getenv("RS_SCORE_NEG2", "-3")) # rs < -2% → -3 pts

# RS delta 1d — today's stock change minus today's Nifty change (BTST short tier only)
RS_DELTA_1D_BONUS_HIGH       = int(os.getenv("RS_DELTA_1D_BONUS_HIGH", "2"))  # delta > +3% → +2 pts
RS_DELTA_1D_BONUS_MID        = int(os.getenv("RS_DELTA_1D_BONUS_MID",  "1"))  # delta > +1% → +1 pt
RS_DELTA_1D_PENALTY          = int(os.getenv("RS_DELTA_1D_PENALTY",    "1"))  # delta < -1% → -1 pt

# Phase 7 — Consolidation Breakout
CONSOLIDATION_BREAKOUT_BONUS  = int(os.getenv("CONSOLIDATION_BREAKOUT_BONUS", "3"))
CONSOLIDATION_ATR_THRESHOLD   = float(os.getenv("CONSOLIDATION_ATR_THRESHOLD", "0.70"))  # BTST only (swing CB removed — ATR never compresses below 0.88 in momentum universe)

# Phase 8 — Swing Point S/R
SWING_SR_PIVOT_N        = int(os.getenv("SWING_SR_PIVOT_N", "3"))
SWING_SR_PROXIMITY_PCT  = float(os.getenv("SWING_SR_PROXIMITY_PCT", "0.05"))

# ADX floor for swing entries — weak trend stocks get stopped out during corrections
# Data from backtest_signals (2702 swing trades): ADX 25-30 → 56.4% WR (best bucket).
# Floor=25 still too high for nifty50 in sideways/bear periods (ADX rarely exceeds 25).
# Lowered to 20 — internal scoring_swing.py already penalizes ADX 20-25 (graduated reduction).
SWING_ADX_FLOOR = int(os.getenv("SWING_ADX_FLOOR", "20"))
# P5-10 (A/B switch): skip swing entry when buy price is within N×ATR of the stop. 0 = off.
NEAR_STOP_GATE_ATR = float(os.getenv("NEAR_STOP_GATE_ATR", "0"))

# Phase 9 — Futures Premium (BTST only)
FUTURES_PREMIUM_HIGH          = float(os.getenv("FUTURES_PREMIUM_HIGH", "0.3"))   # >0.3% → +FUTURES_PREMIUM_BONUS_HIGH pts
FUTURES_PREMIUM_MID           = float(os.getenv("FUTURES_PREMIUM_MID",  "0.1"))   # >0.1% → +FUTURES_PREMIUM_BONUS_MID pt
FUTURES_DISCOUNT_THRESHOLD    = float(os.getenv("FUTURES_DISCOUNT_THRESHOLD", "-0.2"))  # <-0.2% → -FUTURES_DISCOUNT_PENALTY pts
FUTURES_PREMIUM_BONUS_HIGH    = int(os.getenv("FUTURES_PREMIUM_BONUS_HIGH", "3"))
FUTURES_PREMIUM_BONUS_MID     = int(os.getenv("FUTURES_PREMIUM_BONUS_MID",  "1"))
FUTURES_DISCOUNT_PENALTY      = int(os.getenv("FUTURES_DISCOUNT_PENALTY",   "3"))

# Fundamentals weak-stock filter (btst/swing modes)
FUNDAMENTALS_WEAK_THRESHOLD   = int(os.getenv("FUNDAMENTALS_WEAK_THRESHOLD", "1"))   # score ≤ 1/5 = weak
FUNDAMENTALS_WEAK_PENALTY     = int(os.getenv("FUNDAMENTALS_WEAK_PENALTY",   "10"))  # confidence pts deducted

# Re-entry cooldown after SL exit (live scan + sim). OFF (P3-4, 2026-11-28): 3y nifty100 A/B
# 0d TRAIN ₹+3,838 / HOLDOUT ₹+2,919 · 5d ₹+3,646 / ₹+2,578 · 10d ₹+1,984 / ₹+2,458. Fires 1–2×/3y.
# Live version also needed logged positions and wrongly counted trailing/breakeven profit exits.
SL_REENTRY_COOLDOWN_DAYS      = int(os.getenv("SL_REENTRY_COOLDOWN_DAYS", "0"))
SL_REENTRY_STOP_TOLERANCE     = float(os.getenv("SL_REENTRY_STOP_TOLERANCE", "0.02"))  # exit within 2% of hard stop = SL hit

# Phase 6 — Delivery Z-Score
DELIVERY_ZSCORE_HIGH    = float(os.getenv("DELIVERY_ZSCORE_HIGH", "1.5"))   # z > 1.5 → max pts
DELIVERY_ZSCORE_MID     = float(os.getenv("DELIVERY_ZSCORE_MID",  "0.5"))   # z > 0.5 → 60%
DELIVERY_ZSCORE_LOW     = float(os.getenv("DELIVERY_ZSCORE_LOW",  "-0.5"))  # z > -0.5 → 30%, else 0
DELIVERY_MIN_HISTORY    = int(os.getenv("DELIVERY_MIN_HISTORY", "10"))       # days needed for valid z-score
DELIVERY_MIN_NONZERO_DAYS = int(os.getenv("DELIVERY_MIN_NONZERO_DAYS", "20")) # min non-zero delivery days for valid z-score

# Events Calendar Settings
EVENTS_LOOKAHEAD_DAYS = int(os.getenv("EVENTS_LOOKAHEAD_DAYS", "3"))

# Transaction Costs (applied to sim returns)
BROKERAGE_PCT = float(os.getenv("BROKERAGE_PCT", "0.0003"))       # 0.03% per order, each side
BROKERAGE_MIN_RS = float(os.getenv("BROKERAGE_MIN_RS", "20.0"))   # ₹20 flat minimum per order
STT_PCT = float(os.getenv("STT_PCT", "0.001"))                     # 0.1% sell side only (Securities Transaction Tax)
SLIPPAGE_PCT = float(os.getenv("SLIPPAGE_PCT", "0.001"))           # 0.1% each side (bid-ask + market impact)

# SL grace period for paper trading — SL ignored for first N days to allow recovery from noise
SL_GRACE_DAYS = int(os.getenv("SL_GRACE_DAYS", "7"))  # simulation confirmed: 7d grace → 55.3% win rate vs 46.5% at 3d
SL_GRACE_SOFT_BREACH = float(os.getenv("SL_GRACE_SOFT_BREACH", "0.015"))  # >1.5% below SL during grace → WATCH (not HOLD)
# P1-7 (2026-11-27): disaster stop during grace. Live tracker EXIT + sim exit (broker order at SL×0.97 on day 1).
# 3y nifty100 A/B (grace 7): off ₹7,555 worst −13.4% | 8% ₹6,195 worst −12.9% (never helped) |
# 5% ₹6,896 worst −11.6% | 3% ₹6,299 worst −8.9%, HOLDOUT ₹2,975 vs off ₹2,993. Chosen 3% (risk-first).
SL_GRACE_HARD_BREACH = float(os.getenv("SL_GRACE_HARD_BREACH", "0.03"))  # >3% below SL during grace → EXIT

# Trailing stop — activates once position is up TRAILING_ACTIVATE_PCT%, trails TRAILING_STOP_PCT% below peak
TRAILING_ACTIVATE_PCT = float(os.getenv("TRAILING_ACTIVATE_PCT", "6.0"))
TRAILING_STOP_PCT = float(os.getenv("TRAILING_STOP_PCT", "4.0"))

# Delivery % Thresholds (for volume sub-score, max 15 pts)
DELIVERY_HIGH_THRESHOLD = int(os.getenv("DELIVERY_HIGH_THRESHOLD", "60"))    # 15 pts
DELIVERY_MID_THRESHOLD = int(os.getenv("DELIVERY_MID_THRESHOLD", "40"))      # 10 pts
DELIVERY_LOW_THRESHOLD = int(os.getenv("DELIVERY_LOW_THRESHOLD", "20"))      # 5 pts

# Position Sizing
MAX_CAPITAL_PER_TRADE_PCT = float(os.getenv("MAX_CAPITAL_PER_TRADE_PCT", "8.0"))    # simulation confirmed: 8% → better capital utilization vs 15%
MAX_CAPITAL_DEPLOYED_PCT = float(os.getenv("MAX_CAPITAL_DEPLOYED_PCT", "60.0"))      # Max % of total capital deployed at once
MAX_OPEN_POSITIONS = int(os.getenv("MAX_OPEN_POSITIONS", "8"))                        # Max number of open positions
MIN_POSITION_VALUE = float(os.getenv("MIN_POSITION_VALUE", "10000"))                  # Min ₹ per position

# Pyramid Settings
PYRAMID_TRIGGER_PCT = float(os.getenv("PYRAMID_TRIGGER_PCT", "4.0"))                  # Add to winning position at +4%
PYRAMID_SIZE_PCT = float(os.getenv("PYRAMID_SIZE_PCT", "50.0"))                        # Pyramid = 50% of original position
PYRAMID_MAX_POSITION_PCT = float(os.getenv("PYRAMID_MAX_POSITION_PCT", "25.0"))        # Max % of capital in one stock (incl. pyramid)

# Groq LLM (btst explain command)
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
GROQ_MODEL = os.getenv("GROQ_MODEL", "qwen/qwen3-32b")
GROQ_MAX_TOKENS = int(os.getenv("GROQ_MAX_TOKENS", "800"))

# File Paths
DATA_DIR = os.getenv("DATA_DIR", "data")
WATCHLIST_FILE = os.path.join(DATA_DIR, "watchlist.txt")