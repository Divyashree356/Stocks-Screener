# Swing Flow Review — 2026-07-13

Full trace of the swing (7–15d) path: `scoring_swing.py`, `screener.py` gates,
`pullback_uptrend_guard`, SL/target in `indicators/signals.py`, both signal
pipelines (live screener + paper trader). Pullback entry is the DEFAULT
(`SWING_PULLBACK_ENABLED=true`); breakout is the flag-off fallback.

Grouped by fix-cost. A + B + robustness item 5 change no scoring **output** →
no `SCORING_VERSION` bump, no sim cache bust. C-group hypotheses need sim
validation before any threshold/weight/target change (data-driven rule).

---

## A. Correctness / drift (cheap, no sim, no scoring-output change)

### A1 — Module + function docstrings are stale/wrong
- `scoring_swing.py:1-9` module docstring still describes the **breakout**
  thesis as active and lists weights `Technical 40 / Momentum 25 / Volume 20 /
  Pattern 15`. Wrong on both counts: config is **Vol 10 / Mom 35 / Tech 40 /
  Pattern 15**, and **pullback is the default entry**, not breakout.
- `calculate_swing_volume_score` docstring (`scoring_swing.py:60-68`) says
  "max = SWING_VOLUME_WEIGHT = 20" and "delivery max = SWING_VOLUME_WEIGHT // 2
  = 10". Both stale: `SWING_VOLUME_WEIGHT = 10` and the code uses the **full**
  weight as the delivery max (`scoring_swing.py:69`), not half.
- Fix: rewrite both docstrings to the pullback thesis + correct weights. Cite
  config as source of truth.

### A2 — SwingMomentumBreakdown field overloading (footgun)
- Pullback path reuses breakout field names with different meaning:
  `high60_pts` holds pullback-proximity (`scoring_swing.py:154`),
  `trend5d_pts` holds uptrend + RSI-turn-up (`:170,179`).
- Latent today (accuracy tracker persists component **totals**, and signals are
  `SCORING_VERSION`-stamped) — but any future sub-score correlation that pools
  breakout + pullback records reads mixed semantics. Same failure class as the
  version-mixing DB trap.
- Fix: add a `scorer` discriminator to the breakdown, or give pullback its own
  named fields (`proximity_pts`, `uptrend_pts`).

### A3 — Dead `regime` param in `_calculate_pullback_momentum`
- Signature takes `regime` (`scoring_swing.py:116`) but never reads it. The
  breakout scorer uses `regime` for the sideways/bear RSI-slope +3 bonus
  (`:301-304`). Pullback silently drops that bonus.
- Decide: intentional (then remove param + add a comment) or an omission (then
  wire the bonus in). Currently undocumented.

---

## B. Efficiency (violates CLAUDE.md precompute principle #2)

### B1 — SMA50 / SMA200 rolling means recomputed 4× per stock per tier
- `df["Close"].rolling(50/200).mean()` is recomputed independently in:
  - pullback momentum (`scoring_swing.py:162,166`)
  - swing technical (`:406,424`)
  - `pullback_uptrend_guard` (`:212-213`)
  - `get_dynamic_target` (`indicators/signals.py:156`)
- Auto mode = 9 tiers reuse the same indicators → up to **36 redundant
  rolling(200)** per stock. Precompute SMA50/SMA200 + their slopes once
  alongside the other indicators and thread through. Pure win, no behavior
  change.

---

## Robustness

### 5 — Distribution gate can silently no-op
- `detect_swing_distribution_pattern(completed_df, price, resistance or 0.0)`
  (`screener.py:884`). If resistance is 0/None, `near_resistance` is always
  false → the hanging-man / doji / evening-star hard gate is disabled with no
  warning.
- Verify S/R is always populated for dipping (pullback) stocks; if it can be
  None, log/skip explicitly instead of passing 0.0.

---

## C. Additions worth testing (need sim; ranked by upside)

### H1 (highest) — Pullback target is generic ATR while entry is a structural dip
- SL is smartly SMA50-anchored (`indicators/signals.py:155-165`), but the target
  stays `ATR × 0.15 × hold_days` — an arbitrary distance unrelated to structure.
- The R:R gate (`screener.py:794-803`) and tier ranking
  `(confidence / threshold) × R:R` are therefore fed a noisy target.
- Hypothesis: target the retest/break of the 60d high (or band resistance) for
  pullback entries. Likely improves both R:R quality and winner capture.
- Test: implement structure-based target behind a flag, fresh `SCORING_VERSION`,
  `simulate --overfit-check` on nifty100 3y, compare HOLDOUT WR / per-trade /
  net P&L vs current ATR target.

### H2 — Volume is delivery-only; the classic pullback tell is unused
- Spike + accumulation were **zeroed** because they were loss predictors *for
  breakout* (`scoring_swing.py:71-75`). Pullback is the opposite thesis: volume
  **dry-up on the dip** (sellers exhausted) + **expansion on the turn-up** is
  textbook accumulation.
- Never tested under pullback. Cheap A/B: reintroduce a pullback-specific volume
  signal (dry-up during the dip, pickup on the RSI turn-up bar), sim as H1.

### H3 — EMA20 vs SMA50 dip not differentiated
- Proximity check uses the same band for both MAs (`scoring_swing.py:144-145`).
  A shallow dip-to-EMA20 vs a deeper dip-to-SMA50 are different risk/reward
  setups. Could tier the reward (or the SL anchor) by which MA is being tested.

---

## D. Do NOT re-attempt (CLAUDE.md validated-dead)
- RS-loosening on pullback gates (falling-knife guard / signal-type RS): tried
  2026-06-15, −3.8pp HOLDOUT WR. Short RS earns its keep.
- Exit mechanics — trailing / breakeven / exit surgery: dead (whipsaw), see
  `data/sim_results/2026-06-05_*`.
- ADX floor 20→25: worsened WR.
- Breakout universe expansion to midcap: degraded WR (pullback+nifty100 is the
  validated combo, not breakout).
- Consolidation-breakout recalibration: never fires in the momentum universe
  (ATR expansion; 0.70 threshold unreachable, min observed ~0.76).

---

## Suggested order
1. A1, A2, A3, B1, robustness-5 as one cleanup batch (no version bump).
2. H1 as the real edge hunt (structure-based pullback target).
3. H2 if H1 lands or as an independent A/B.
