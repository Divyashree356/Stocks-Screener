# Outcome Tracking Pipeline — Research Notes (2026-05-10)

## What We Discovered

### Already Built (no code needed)
- `AccuracyTracker.save_signal()` — saves component scores (V/M/T/P) at signal time to DB
- `update_outcomes()` — auto-resolves win/loss by fetching current price after holding period
- `btst accuracy` — shows win rate, breakdown by tier/regime/confidence band
- `btst simulate` — already computes component → win correlation table (wins avg vs losses avg per component)
- Swing weights sim-validated in `2026-05-01_swing_weight_rebalance.md` — baseline 55.2%, rebalance failed 45.2%

### What's Actually Missing
1. **Component correlation in `btst accuracy`** — simulate has it, live accuracy tracker does not. ~30min work.
2. **Manual `btst outcomes log` command** — for logging only trades you actually placed (not all scan signals). Low priority until enough real trades accumulate.

### What's NOT Needed (already works via simulate)
- `btst outcomes correlate` as separate command — `btst simulate` already does this with historical data

---

## BTST Sim Run (2026-05-10)

```
btst simulate --mode btst --index nifty50 --period 1y --holding-days 3
```

| Metric         | Value  |
|----------------|--------|
| Trades         | 89     |
| Win rate       | 48.3%  |
| Avg win        | +2.45% |
| Avg loss       | −1.41% |
| Net P&L        | +₹3,710 |

### Component Correlation
| Component  | Max | Wins avg | Losses avg | Signal              |
|------------|-----|----------|------------|---------------------|
| Volume     | 35  | 18.2     | 19.2       | ↓ no clear signal   |
| Momentum   | 25  | 18.7     | 17.5       | ↑ winners score higher |
| Technical  | 28  | 23.4     | 24.2       | → neutral           |
| Pattern    | 12  | 11.1     | 11.6       | → neutral           |

### Interpretation
- **Volume (35pts)** has zero predictive power for 3d BTST — losses score HIGHER. But lesson from swing experiment: high weight may still act as quality filter even when correlation is neutral.
- **Momentum** is the only predictive component. Currently only 25pts.
- **Technical/Pattern** neutral — neither predicting nor filtering clearly.

### Why 48.3% (below 55% target)
- 47% of rejections = sideways/bear regime gate — sim window was mostly down market
- 89 trades is borderline sample size (need 150+ for confidence)
- Don't retune weights yet

---

## Next Steps

### Before touching weights — run 2 more sims:
```
btst simulate --mode btst --index nifty50 --period 1y --holding-days 1
btst simulate --mode btst --index nifty50 --period 1y --holding-days 5
```
If Momentum stays ↑ predictive across 1d, 3d, 5d → then consider boosting from 25 → 30, reducing Volume from 35 → 30.

### Long mode sim (pending):
```
btst simulate --mode long --index nifty50 --period 1y --holding-days 25
```
Caveat: 1y data + 25d hold = ~15-20 complete trades. Too small. Ideally need `--period 3y` — paper trader cap is currently 1y.

### Component correlation in `btst accuracy` (code change):
Add `wins_avg vs losses_avg` per component to `AccuracyTracker.get_breakdown()` — same table as simulate output but for live tracked signals. ~30min.

---

## Key Lesson (from swing rebalance experiment)

> Component → win correlation shows which components *differentiate* outcomes, not which ones are necessary for quality *filtering*. These are different roles.

Technical at 40% in swing had neutral correlation but cutting it hurt win rate by 10pp — it was filtering marginal trades out even though it didn't differentiate good vs bad trades. Same risk applies to Volume in BTST before retuning.

**Rule:** Always recalibrate confidence threshold alongside any weight rebalance, then re-sim.
