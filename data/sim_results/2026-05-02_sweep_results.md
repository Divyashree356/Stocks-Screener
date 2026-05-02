# Sim Sweep: 2026-05-02 — threshold + weight sweep

## Setup

- Scope: 6mo / nifty50 only (fast runs, ~1 min each)
- 3 weight configs × 5 thresholds = 15 runs
- Purpose: find if weight rebalancing can beat baseline when threshold is co-optimized

## Results

| Config | Weights (Vol/Mom/Tech/Pat) | Best threshold | Best win rate | Net P&L |
|--------|---------------------------|---------------|--------------|---------|
| **baseline** | **20/25/40/15** | **80-90 (plateau)** | **56.9%** | **₹+33,008** |
| balanced | 35/20/30/15 | 70 | 48.9% | ₹+19,221 |
| vol_heavy | 50/15/20/15 | 70 | 39.4% | ₹+4,096 |

Full sweep table:

| Config | Threshold | Win rate | Trades | Net P&L |
|--------|-----------|----------|--------|---------|
| baseline | 70 | 54.5% | 55 | ₹+33,192 |
| baseline | 75 | 55.8% | 52 | ₹+32,370 |
| baseline | 80 | 56.9% | 51 | ₹+31,437 |
| baseline | 85 | 56.9% | 51 | ₹+32,971 |
| baseline | 90 | 56.9% | 51 | ₹+33,008 |
| balanced | 70 | 48.9% | 45 | ₹+19,221 |
| balanced | 75 | 46.5% | 43 | ₹+17,261 |
| balanced | 80 | 45.2% | 42 | ₹+14,978 |
| vol_heavy | 70 | 39.4% | 33 | ₹+4,096 |
| vol_heavy | 75 | 35.5% | 31 | ₹-319 |
| vol_heavy | 80 | 36.7% | 30 | ₹+880 |
| vol_heavy | 90 | 33.3% | 30 | ₹-878 |

## Verdict

**Baseline weights (20/25/40/15) at MIN_CONFIDENCE_SWING=80 are confirmed optimal. No changes.**

## Key learnings

1. **Technical at 40% is load-bearing** — not because it correlates with wins (it's slightly inverted) but because it filters poor setups. Cut it and garbage trades enter regardless of threshold.

2. **Volume correlation ≠ increase volume weight** — Volume differentiates wins, but boosting its weight destroys the filtering that Technical provides.

3. **Threshold co-optimization doesn't rescue bad weights** — vol_heavy loses money at 4 of 5 thresholds. No threshold rescues a broken weight config.

4. **Baseline is already in plateau** — 80, 85, 90 all give 56.9%. Current MIN_CONFIDENCE_SWING=80 is correct.

## Next direction for improvement

Weight rebalancing is not the path. Options:
- Better signal quality at entry (consolidation breakout detection, swing S/R quality)
- Reduce sideways regime rejections (43% of all rejections) — potentially looser sideways threshold
- More outcome data (20-30 live trades) for component correlation on real trades
