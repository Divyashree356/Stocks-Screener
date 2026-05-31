# Swing 2y Sim — v25 (spike+accum tracked separately)

**Date**: 2026-05-30  
**Period**: 2024-05-30 → 2026-05-29  
**SCORING_VERSION**: 25  
**Indices**: nifty50, niftybank, niftyit, niftynext50 (109 symbols)

## Changes vs v24
- Pure observability: swing now stores spike_score + accum_score separately for correlation analysis
- No scoring changes → identical WR to v24 2y (47.7%)

## Results

| Metric | Value |
|--------|-------|
| Total Trades | 65 |
| Wins / Losses | 31 / 34 |
| Win Rate | **47.7%** |
| Avg Return | -0.02% |
| Avg Win | +4.88% |
| Avg Loss | -4.49% |
| Net P&L | +₹642 |

## Component Correlation

| Component | Max | Wins avg | Losses avg | Signal |
|-----------|-----|----------|------------|--------|
| Volume | 20 | 12.0 | 13.7 | ↓ losses higher |
| ↳ spike | 10 | 2.3 | 4.4 | **↓ STRONG inverted** |
| ↳ accum | 10 | 6.4 | 6.3 | → neutral |
| ↳ delivery | 10 | 3.3 | 3.1 | → neutral |
| Momentum | 25 | 24.2 | 22.9 | ↑ |
| ↳ breakout | 7 | 7.9 | 7.9 | → neutral |
| ↳ rs | 5 | 12.1 | 9.9 | ↑ |
| ↳ rs delta | 0 | 4.9 | 4.9 | → neutral |
| Technical | 40 | 28.8 | 26.4 | ↑ |
| ↳ sma50 slope | 14 | 15.2 | 14.0 | ↑ |
| ↳ sma200 slope | 12 | 6.0 | 5.1 | ↑ |
| ↳ range pos% | 100 | 92.7 | 90.4 | ↑ |
| Pattern | 15 | 11.4 | 11.9 | → neutral |

## Key Finding

**Spike is the entire volume problem.** Gap = 2.1pts (2.3 wins vs 4.4 losses) — nearly 2× difference.  
Accum (6.4/6.3) and delivery (3.3/3.1) are both neutral. Safe to keep.

**Next**: v26 — zero spike_score, redistribute weight to accum or keep max 10pts total volume.
