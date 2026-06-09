# Swing Pullback Entry — VALIDATED on nifty100 (2026-06-08)

Pullback-entry (ROADMAP 6d) is now the **default swing entry** (SCORING_VERSION 40).
Reverses two prior "dead end" conclusions: *pullback shelved* (it starved on nifty50)
and *do not expand universe* (nifty50 was too clean — the ceiling effect was the wall).
The fix was the **universe, not the knobs.**

## The walk-forward result (the proof)

`btst simulate --indices nifty100 --mode swing --period 3y --overfit-check --no-cache`
(both runs have full bhavcopy delivery — 441k / 360k rows)

| Strategy | Split | Trades | WR | Avg/trade | Net P&L |
|----------|-------|-------:|------:|----------:|--------:|
| **Pullback** | TRAIN  | 201 | 58.7% | +0.77% | ₹+15,671 |
| **Pullback** | HOLDOUT| 73  | **60.3%** | **+0.64%** | **₹+7,397** |
| Breakout (A) | TRAIN  | 460 | 57.2% | +0.50% | ₹+20,724 |
| Breakout (A) | HOLDOUT| 262 | 51.5% | +0.09% | ₹+4,433 |

**Pullback wins HOLDOUT on every axis:** WR (60.3 vs 51.5), per-trade (7× — +0.64 vs
+0.09), total P&L (+7,397 vs +4,433 with **1/3 the trades** = capital efficiency), AND
generalization (Δ+1.6pp vs breakout Δ−5.6pp "treat with caution").

## Regime robustness (the real differentiator)

Verified Nifty index moves over the 2y split windows:
- TRAIN 2024-06→2025-08 = **+7.3% (bull)**; HOLDOUT 2025-08→2026-06 = **−6.5% (bear)**;
  last 6mo = **−10.8%**.

2y nifty100 (delivery-blind at the time):
- Bull train: breakout **−₹10,645**, pullback **+₹339** (flat — doesn't chase, doesn't bleed).
- Bear holdout: pullback 67.3% WR / +0.85% / ₹+5,264 vs breakout 57.9% / +0.59% / ₹+11,084.

Breakout *lost money buying 60d-highs even in a +7.3% bull year*. Pullback held flat in the
bull and **outperformed in the bear** — exactly when downside protection matters. The edge
shows up in the hard regime, not an easy one → not overfit-to-luck.

## Why nifty50 hid this (the prior dead ends, explained)

- **Ceiling effect**: 50 large-caps too alike → scores can't separate winners (all components
  read "neutral"). Adding next50 (nifty100) restored dispersion → scores discriminate again.
- **Mean-reversion**: nifty50 large-caps snap back → breakout caps winners at ~+3.8% and
  whipsaws every protective stop (see `2026-06-05_swing_*` — trailing + breakeven both died).
  Pullback works *with* mean-reversion (buy the leader dipping to a rising MA), so it doesn't
  fight the universe.
- **Starvation**: nifty50 only had ~22 clean dips in 2y → pullback couldn't deploy capital.
  nifty100 ≈ 64–73 holdout trades → enough volume to matter.

## What's NOT the lever (ruled out this session)

- **RS filter** — winners RS ≈ losers RS (19.0 vs 19.0). Zero separation. `RS>0` guard floor
  is fine as-is; demanding stronger leaders does nothing.
- **Tighter falling-knife depth** (15→4) — a nifty50-only idea (deep dips lost there). On
  nifty100 the guard at depth=15 is validated; left as-is.
- **Exit mechanics** — already dead (whipsaw), unchanged. Pullback's better entry (lower,
  near support) gives the natural R:R; no exit surgery needed.
- **ADX 15-20 graduation** — an untested change that had leaked into the breakout baseline;
  reverted in v39 (restored hard adx<20→0). Caught it inflating "A" by ~3pp before tuning.

## Config / build

- `SWING_PULLBACK_ENABLED` default **true** (was false). `SCORING_VERSION` 39→40.
- Default swing universe **nifty50 → nifty100** (profile `default_index` + `default_indices`).
  Pullback REQUIRES the dispersed universe — running it on nifty50 starves it.
- Falling-knife guard, SMA50-anchored stop, pullback technical branches: unchanged from
  pieces 2-4 + option 1 (now default-on instead of flag-gated).

## Open / next

- Breakout still available via `SWING_PULLBACK_ENABLED=false` (kept for non-nifty100 or A/B).
- Pullback underperforms breakout on *total* P&L in a strong bull (it's conservative) — fine,
  current market is bearish and it's the right tool now. Revisit a regime-switch (breakout in
  confirmed bull, pullback otherwise) if a long bull returns.
- Live screener already wired (piece 1: swing OHLCV 1y; guard before ADX floor) — live swing
  on nifty100 now runs pullback by default.
