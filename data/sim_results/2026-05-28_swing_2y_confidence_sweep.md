# Sim Run: 2026-05-28 — Swing 2y confidence threshold sweep (85/87/90)

## Commands
```bash
MIN_CONFIDENCE_SWING=85 btst simulate --mode swing --indices nifty50,niftybank,niftyit,niftynext50 --period 2y
MIN_CONFIDENCE_SWING=87 btst simulate --mode swing --indices nifty50,niftybank,niftyit,niftynext50 --period 2y
MIN_CONFIDENCE_SWING=90 btst simulate --mode swing --indices nifty50,niftybank,niftyit,niftynext50 --period 2y
```

## Results

| Min Confidence | Trades | Win Rate | Avg Return | Net P&L |
|----------------|--------|----------|------------|---------|
| 80 (baseline) | 105 | 41.9% | −0.35% | ₹−3,828 |
| 85 | 105 | 41.9% | −0.35% | ₹−3,870 |
| 87 | 105 | 41.9% | −0.35% | ₹−3,870 |
| 90 | 105 | 41.9% | −0.35% | ₹−3,870 |

**Identical results across all thresholds.**

## Root Cause

All 105 trades that pass ADX + regime + RR gates already have confidence ≥ 90.
`MIN_CONFIDENCE_SWING` is not the binding constraint — other gates filter first.
Raising threshold from 80 → 90 changes nothing.

## Key Finding

Confidence threshold is irrelevant for swing mode. The real filters are:
1. ADX floor (38.4% of rejections)
2. Regime gates — sideways (29.6%) + bear (15.4%) = 45%

Scoring quality problem: model assigns 90+ confidence to setups that then lose at the same rate as winners. No discrimination.
