# Swing 2y — v32 Midcap150 Only (post evening-star near_resistance fix)

**Date**: 2026-05-31  
**Scoring version**: 32  
**Universe**: niftymidcap150 (150 stocks)  
**Period**: 2024-05-31 → 2026-05-30  
**Mode**: swing | **Holding**: 10d | **Min confidence**: 80

## Results

| Metric | Value |
|--------|-------|
| Total Trades | 179 |
| Wins / Losses | 95 / 84 |
| Win Rate | 53.1% |
| Avg Win | +5.28% |
| Avg Loss | -4.30% |
| Avg Return | +0.79% |
| Net P&L | ₹+18,934 |

## vs Pre-fix Evening Star Run

| Metric | Before fix | After fix | Delta |
|--------|-----------|-----------|-------|
| Trades | 179 | 179 | 0 |
| WR | 53.1% | 53.1% | 0 |
| Evening star rejections | 338 | 203 | −135 |

Evening star `near_resistance` guard reduced false fires by 40% (338→203). Zero behavioral impact — freed trades blocked by other gates (ADX floor, signal_gate). Fix was correctness-only.

## Correlation Table

| Component | Max | Wins avg | Losses avg | Signal |
|-----------|-----|----------|------------|--------|
| Volume | 10 | 0.7 | 0.2 | → neutral |
| ↳ delivery | 10 | 0.7 | 0.2 | → |
| Momentum | 35 | 33.3 | 33.9 | → neutral |
| ↳ rs | 7 | 16.4 | 16.5 | → flat |
| Technical | 40 | 28.4 | 27.7 | → neutral |
| ↳ sma50 slope | 14 | 14.2 | 14.3 | → flat |
| ↳ sma200 slope | 12 | 6.7 | 6.3 | → |
| ↳ range pos% | 100 | 92.1 | 87.1 | ↑ only predictor |
| Pattern | 15 | 12.3 | 12.5 | → neutral |

## Verdict

**Midcap-only WR (53.1%) < Large-cap-only WR (57.1%). Do not expand universe.**

Scoring tuned on large caps. Midcaps: higher ATR, thinner liquidity, faster sector rotation. All signals flat except `range_pos%`. No path to improvement without midcap-specific threshold tuning (separate project).
