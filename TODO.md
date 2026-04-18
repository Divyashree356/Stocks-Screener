# BTST Screener — TODO

Last updated: 2026-04-18

---

## Signal Quality Fixes (backtest-driven, priority order)

Backtest on Nifty50/100 over 6mo revealed 3 structural issues. Fix in order.

- [x] **Block signals in sideways regime** — sideways win rate 27-33% (worse than random). Scan now returns early with clear message in sideways market. `btst analyze` still works (single-stock research). (`src/cli/scanning.py`)

- [x] **Cap holding period at 5 days (BTST mode)** — BTST smart tiers changed to [1, 3, 5]. `--mode btst|swing|long` flag added. Swing = [7,10,15], Long = [20,25,30]. (`src/core/screener.py`, `src/cli/scanning.py`)

- [x] **Lower threshold to 65 in bull regime** — `MIN_CONFIDENCE_BULL = 65` added to config. `_determine_signal_type()` uses it for bull regime. Sideways/bear thresholds unchanged. (`src/core/screener.py`, `config.py`)

- [x] **R:R improvement** — BTST branch extended to `holding_days <= 5`. SL floor 1.0%, cap 3.5%, target multiplier 2.0×. R:R now 2.0 — clears `MIN_RISK_REWARD = 1.8`. Also fixed: NaN row drop at top of `get_dynamic_target` (weekend/holiday partial candles). (`src/core/indicators/signals.py`)

- [x] **Backtest Phase 1** — ran nifty50 + nifty100 6mo. Signal count ✅ (60/112). R:R ✅ nifty100 (1.35). Bull win rate ❌ 51% vs 55% target.

- [ ] 🔴 **Backtest gap — bull win rate 51% vs 55% target** — scoring doesn't differentiate setups well enough. Bear regime signals (clearing threshold 85+) have 0–13% win rate and drag down 80-90 confidence band. Two sub-issues: (1) scoring weights need tuning so high-confidence = genuinely better setup, not just "everything fired"; (2) consider blocking bear regime entirely in backtest (and live scan) since threshold +25 almost blocks it anyway. Phase 2 may improve this by tightening signal conditions — re-run backtest after Phase 2 to see if gap closes. If still below 55% after Phase 2, needs dedicated scoring research (component correlation via `btst outcomes`, weight retuning).

- [ ] 🟡 **Phase 2 — Swing mode signal logic** — *(after Phase 1 backtest passes)*. New scoring weights: Technical 40%, Momentum 25%, Volume 20%, Pattern 15%. Entry: EMA20 pullback within EMA50 uptrend, MACD histogram positive, RSI 40-50. Threshold 65 in bull. New file: `src/core/scoring_swing.py`, routed by mode in `screener.py`.

- [ ] 🟡 **Phase 3 — Long mode signal logic** — *(after Phase 2 backtest)*. New scoring weights: Technical 35%, Fundamentals 30%, Momentum 20%, Volume 15%. Entry: breakout above SMA200 or 52w high, ADX >30, RSI 50-70. Threshold 70 in bull only. New file: `src/core/scoring_long.py`.

- [ ] 🟢 **Phase 4 — ATR-based position thresholds** — *(after Phase 3 backtest)*. Replace hardcoded % in `position_tracker.py` with ATR multiples: breakeven SL ≥ 1.0×ATR, trailing stop ≥ 1.5×ATR, pyramid ≥ 2.0×ATR, noise floor > -0.8×ATR.

---

## Bugs to Fix

- [x] **MACD double-counted in technical score** — unified crossover + histogram slope into single if/elif chain. (`scoring.py`)

- [x] **S/R resistance penalty fires on breakouts** — now only penalizes when `current_price < resistance` and within `sr_tight` band. (`scoring.py`)

- [x] **Delivery mid/low scores hardcoded** — replaced `return 10, True` / `return 5, True` with `int(max_pts * 0.67)` / `int(max_pts * 0.33)`. (`scoring.py`)

- [x] **Entry/SL/Target returning ₹nan** — `current_price` NaN (stale data) bypassed ATR fallback; synthetic ATR used stale price, cascading NaN to entry/target/SL. Fixed: early return when `current_price` is NaN/0. Also added ATR NaN guard to `calculate_trailing_stop`. (`src/core/indicators/signals.py`)

---

## To Discuss Before Changing

- [x] **Backfill component scores for early positions** — added `btst backfill-scores` command; fetches historical OHLCV at entry date, re-runs scoring engine. All 5 positions (TITAN/HDFCLIFE/WIPRO/LT/PERSISTENT) backfilled. New positions capture scores automatically at `position-add` time.

- [x] **Momentum bonuses unreachable for ideal setups** — replaced fixed % brackets with ATR-normalized scoring (`move_ratio = change% / ATR%`). Sweet spot 1–1.5x ATR = 70% of max; >2x ATR penalized (gap-fill risk). Bonuses (20d high, momentum indicator) now reachable across the full range.

- [x] **Regime ADX asymmetric thresholds** — Unified to ADX > 25 for both bull and bear. ADX 25 = standard "confirmed trend" threshold; ADX 20–24 = forming, stays sideways. Bear at ADX > 20 was too loose (weak downtrend falsely confirmed). (`src/analysis/market_regime.py`)

- [x] **RSI implementation — Wilder's confirmed correct** — `ewm(alpha=1/period, adjust=False)` is exact Wilder's smoothing. No change needed.

- [x] **Delivery available flag when score is 0** — `return 0, True` when delivery < LOW_THRESHOLD is correct. `True` = data exists, score just weak. `False` only when `delivery_pct is None`. Working as intended.

---

## Scoring Improvements

- [x] **ADX — binary gate** — removed score multiplier. ADX < 20 now zeros the technical score (choppy = no signal); ADX ≥ 20 passes through unchanged. No bonus for ADX > 40.

- [x] **PCR (Put-Call Ratio) as regime filter** — `src/market/pcr.py`; OI-based PCR from NSE option chain. PCR > 1.2 → -5 threshold (favorable), PCR < 0.8 → +5 threshold (cautious), 0.8–1.2 → neutral. Cached daily to `data/cache/pcr.json`. Shown in scan regime header.

- [x] **Backtest reweighted model** — backtester now uses config weights (proportional tier scaling). `btst backtest --compare-weights` runs new (35/28/25/12) vs old (25/25/25/25) side-by-side and shows delta table.

---

## Feature Enhancements

- [x] **Paper trading feedback loop** — `btst outcomes` command shows closed trades with component breakdown (V/M/T/P scores) and win rate by confidence tier. Component correlation analysis unlocks after 10 scored trades. Positions past their holding window are flagged in `btst positions` — no auto-exit, user always closes manually via `btst position-close`.

- [ ] 🟢 **Outcome weight retuning** — after 20–30 logged trades with component scores, use `btst outcomes` component correlation to decide if scoring weights (35/28/25/12) need rebalancing.

- [x] **Scan rank stability — percentile ranking** — replace raw score sort with percentile rank within the scanned universe. A stock at 90th percentile stays stable even if its raw score moves 2 points.

- [x] **Scan rank stability — signal persistence** — require a stock to appear in the previous scan's top candidates before confirming it. Store last-run results; only surface if appeared in both current and prior run.

---

## Known Weak Spots (revisit after 20-30 logged trades)

Each item below is a hypothesis. Pick it only if outcome data confirms the pattern.

- [ ] **Relative strength vs Nifty** — stock +2% when Nifty is -0.5% is a completely different
  signal from stock +2% when Nifty is +2%. Currently not measured at all. Add
  `stock_change - nifty_change` as a momentum input. *Pick if: wins cluster on days where
  relative strength is positive.*

- [ ] **Delivery % as stock-specific z-score** — fixed thresholds (20/40/60%) ignore that a
  normally 70%-delivery stock at 45% is bearish, not bullish. Replace with rolling 20-day
  average delivery per symbol; score the deviation. *Pick if: delivery score correlates weakly
  with outcomes at current fixed thresholds.*

- [ ] **Futures premium for BTST tier** — futures trading at premium to spot = market expects
  overnight move up. Best BTST-specific edge we don't currently use. NSE futures data is
  available via `nse` library. *Pick if: BTST win rate is below 55% on short-tier signals.*

- [ ] **Momentum scoring hard cliffs** — a +5.1% move is penalised vs +4.9%. A +1% breakout
  from a 3-week consolidation scores lower than a random +3% gap-up. Add consolidation
  detection (low ATR over last 10d + breakout today). *Pick if: losses cluster on gap-up days
  with no prior consolidation.*

- [ ] **Support/resistance quality** — current S/R uses simple recent highs/lows, not swing
  points or volume nodes. SL placed just below a real support level is more accurate than
  ATR × 1.5 alone. *Pick if: stop losses are hit within 1 ATR of entry (too tight).*

- [ ] **Smart-days misses 1d and 3d tiers** — tier representatives are 5d/15d/25d. Pure BTST
  (1d) and 3d setups are never scored. *Pick if: manual 1d analysis consistently outperforms
  the 5d smart-days pick.*


# IGNORE

# add parameters to doc, whatever we are updating in our algo
# remove 👀 WATCH 
# does todo list go away if we close claude
# simplify addition of stocks to watchlist
# add stop loss
# hwo does accuracy tracker works currenlty
# if we are adding anything to buy, can we also do an fundamental analysis of that stock s
# do not auto exit any stocks
# what is postions exactly doing to my portfolio
# show current p/l as well in scan or psotions
# add a module to convert short term things to long term 
# show total invetsment amout in positions as wll
# are we updating days bought everyday ?
# how is book profit calculated
# do we analyze/predict how is nifty going to move in upcoming days 
# postions should always be manually closed
# throw a command which can help me compare two stocks 
# can we add a testing module where i will give me agent some amount and give me a profit from thet in some span of timeyes
