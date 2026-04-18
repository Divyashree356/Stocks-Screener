# BTST Screener — TODO

Last updated: 2026-04-18

---

## Signal Quality Fixes (backtest-driven, priority order)

Backtest on Nifty50/100 over 6mo revealed 3 structural issues. Fix in order.

- [ ] 🔴 **Backtest gap — BTST bull win rate 51% vs 55% target** — Phase 2 did NOT close this gap (swing is separate mode). BTST-specific: scoring doesn't differentiate setups well enough in 80-90 confidence band. Needs dedicated scoring research via `btst outcomes` component correlation after 20-30 logged trades. *(Revisit after Phase 3 or with outcome data.)*

- [x] **Phase 3 — Long mode signal logic** — Backtest passed: nifty100 66.7% win rate ✅, R:R 1.38 ✅, 45 signals ✅. Weights: T=35%, F=30%, M=20%, V=15%. Threshold `MIN_CONFIDENCE_LONG=70` (bull only). Entry: SMA200 position + 52w high breakout + ADX gate >30. `src/core/scoring_long.py` + routed in `screener.py` + `backtester.py`. Fundamentals 24h cache in `fundamentals_fetcher.py`. SL widened for long mode: 5% large cap, 7% mid/small. Breathing period 10d (vs 5d for swing).

- [x] **Phase 3 backlog — mid-hold stop-outs** — scaled breathing to `holding_days // 2` (30d→15d, 25d→12d, 20d→10d). Win rate improved 66.7% → 71.1%, mid-hold stops reduced 12→8. Remaining 8 stop-outs are genuine losses (TECHM -7.5% genuine drop). Fundamentals=0 in backtest is unfixable (no historical data) — by design.

- [x] **Phase 4 — ATR-based position thresholds** — replaced hardcoded % in `position_tracker.py:_refresh_single`. Breakeven 1.0×ATR (floor 1.5%), trailing 1.5×ATR (floor 3%), pyramid 2.0×ATR (floor 3%), noise floor -0.8×ATR. Fallback to hardcoded defaults when ATR unavailable.

---

## Bugs to Fix

---

## To Discuss Before Changing

---

## Scoring Improvements

---

## Feature Enhancements

- [ ] 🟢 **Unit tests for scoring functions** — no test suite exists; validation is CLI-only. Add pytest unit tests for `scoring_long.py`, `scoring_swing.py`, `scoring.py` core functions. Cover: edge cases (empty df, missing indicators), weight sum invariants, score bounds (0 ≤ score ≤ max_weight).

- [ ] 🟢 **Outcome weight retuning** — after 20–30 logged trades with component scores, use `btst outcomes` component correlation to decide if scoring weights (35/28/25/12) need rebalancing.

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