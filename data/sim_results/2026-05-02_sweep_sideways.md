# Sim Sweep: 2026-05-02 — sideways adj sweep

## Hypothesis

43% of sim rejections are `signal_gate:hold:sideways`. Loosening sideways threshold might capture missed wins.

## Config

- Baseline weights (20/25/40/15), MIN_CONFIDENCE_SWING=80, threshold=80
- Sweep: sideways_adj = 0 / 5 / 10 / 15
- Effective sideways thresholds: 65 / 70 / 75 / 80
- Scope: 6mo / nifty50

## Results

| sideways_adj | threshold | win_rate | trades | net_pnl |
|-------------|-----------|----------|--------|---------|
| 10 (current) | 75 | **56.9%** | 51 | ₹+31,437 |
| 15 | 80 | 56.9% | 51 | ₹+31,437 |
| 5 | 70 | 53.7% | 54 | ₹+27,488 |
| 0 | 65 | 51.6% | 62 | ₹+28,368 |

## Verdict

**Current sideways_adj=10 is optimal. No change.**

Plateau at adj=10 and adj=15 — threshold=75 already filters all bad sideways trades. Loosening below 75 consistently hurts win rate and P&L.

The 43% sideways rejections are correct rejections. Those stocks should not be traded in sideways market at swing timeframe.

## Learning

High rejection rate does not mean the filter is too strict. It means the regime is genuinely unfavorable for the strategy. Sideways path is closed — do not revisit without fundamental change to sideways detection logic (e.g. ADX-based subclassification into transitional vs ranging).
