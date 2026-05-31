# Swing 2y Sim — v24 (MACD + sma50_pos zeroed, range_pos activated)

**Date**: 2026-05-30  
**Period**: 2024-05-30 → 2026-05-29  
**SCORING_VERSION**: 24  
**Indices**: nifty50, niftybank, niftyit, niftynext50 (109 symbols)

## Changes vs v23
- MACD positive scoring zeroed (only -6 deteriorating penalty kept)
- sma50_pos positive scoring zeroed (only -10 below-SMA50 penalty kept)
- sma50_slope max doubled: 7 → 14
- range_pos% activated: 8pts at ≥80%, 4pts at ≥60%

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
| Starting Capital | ₹123,456 |
| Ending Capital | ₹124,098 |

## Component Correlation

| Component | Max | Wins avg | Losses avg | Signal |
|-----------|-----|----------|------------|--------|
| Volume | 20 | 12.0 | 13.7 | ↓ losses higher |
| Momentum | 25 | 24.2 | 22.9 | ↑ |
| ↳ breakout | 7 | 7.9 | 7.9 | → neutral |
| ↳ rs | 5 | 12.1 | 9.9 | ↑ |
| ↳ rs delta | 0 | 4.9 | 4.9 | → neutral |
| Technical | 40 | 28.8 | 26.4 | ↑ |
| ↳ sma50 slope | 14 | 15.2 | 14.0 | ↑ |
| ↳ sma200 slope | 12 | 6.0 | 5.1 | ↑ |
| ↳ range pos% | 100 | 92.7 | 90.4 | ↑ |
| Pattern | 15 | 11.4 | 11.9 | → neutral |

## Signal Rejection Breakdown (53,227 rejected)

| Reason | Count | % |
|--------|-------|---|
| swing:reject:adx_below_floor | 20,402 | 38.3% |
| signal_gate:hold:sideways | 11,002 | 20.7% |
| signal_gate:hold:bear | 7,758 | 14.6% |
| swing:reject:sector_weak:sideways | 6,023 | 11.3% |
| insufficient_data | 2,044 | 3.8% |
| signal_gate:avoid:bear | 1,669 | 3.1% |
| rr_gate:1.3 | 1,581 | 3.0% |
| signal_gate:hold:bull | 1,291 | 2.4% |
| signal_gate:avoid:sideways | 692 | 1.3% |
| swing:reject:vix_high | 581 | 1.1% |

## Analysis

**1y vs 2y divergence**: 1y showed 75% WR (20 trades — bull period only, noisy). 2y shows 47.7% — near coin flip with no edge. Extra year captures 2024 bear phase where losses concentrated.

**Root causes**:
1. **Volume (persistent ↓)**: 12.0/13.7 — inverted across every sim run v18→v24. Spike score rewards "high volume on entry day" = chasing = mean reversion. Need to zero spike or invert.
2. **Bear regime leakage**: bear hold/avoid = 17.7% of rejections, but trades that leak through in bear periods lose. Current -25pt penalty insufficient.

**What worked**: sma50 slope (15.2/14.0), sma200 slope (6.0/5.1), rs (12.1/9.9) — all positive in both 1y and 2y.

## Next Steps
- Zero volume spike score (keep accumulation only)
- Heavier bear regime penalty or hard gate
- Run 2y to validate
