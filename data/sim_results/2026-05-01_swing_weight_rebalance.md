# Sim Run: 2026-05-01 — swing weight rebalance (50/15/20/15)

## Hypothesis

Baseline sim showed Volume is the only component correlated with wins. Reduce Technical (40%→20%), boost Volume (20%→50%).

## Config changes vs baseline

| Param | Baseline | This run |
|-------|----------|----------|
| SWING_VOLUME_WEIGHT | 20 | 50 |
| SWING_MOMENTUM_WEIGHT | 25 | 15 |
| SWING_TECHNICAL_WEIGHT | 40 | 20 |
| SWING_PATTERN_WEIGHT | 15 | 15 |
| All other params | same | same |

## Results vs baseline

| Metric | Baseline (20/25/40/15) | Rebalanced (50/15/20/15) | Delta |
|--------|----------------------|--------------------------|-------|
| Win rate | 55.2% | 45.2% | **-10pp** |
| Total trades | 154 | 126 | -28 |
| Net P&L | ₹+97,659 | ₹+45,276 | -₹52,383 |
| Avg win | +5.18% | +5.51% | +0.33% |
| Avg loss | -2.43% | -2.54% | -0.11% |

## Verdict: REVERTED

Rebalance significantly hurt performance.

## Why it failed

1. **Technical filters, not just scores**: Technical at 40% was providing quality filtering (removing extended/weak setups) even though its avg score doesn't differ between wins/losses. Cutting it let marginal trades through.

2. **Threshold miscalibration**: `MIN_CONFIDENCE_SWING=80` was calibrated for old weight distribution. With new weights, score distribution shifts — 80 is no longer the right cutoff.

3. **Correlation ≠ filtering**: Raw component→win correlation shows which components *differentiate* outcomes, not which ones are necessary for quality filtering. These are different roles.

## Learning

Do not use component→win correlation as a direct guide for weight rebalancing without also recalibrating the confidence threshold. If rebalancing is attempted again, run a threshold sweep alongside.

## Component correlation in this run

| Component | Max | Wins avg | Losses avg | Signal |
|-----------|-----|----------|------------|--------|
| Volume | 50 | 36.3 | 35.0 | ↑ still predictive |
| Momentum | 15 | 14.5 | 14.7 | → neutral |
| Technical | 20 | 11.6 | 11.2 | → neutral |
| Pattern | 15 | 12.0 | 12.1 | → neutral |
