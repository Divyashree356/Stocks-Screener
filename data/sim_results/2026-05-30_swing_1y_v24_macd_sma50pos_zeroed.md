# Swing 1y Sim — v24 (MACD + sma50_pos zeroed, range_pos activated)

**Date**: 2026-05-30  
**Period**: 2025-05-30 → 2026-05-29  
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
| Total Trades | 20 |
| Wins / Losses | 15 / 5 |
| Win Rate | **75.0%** |
| Avg Return | +2.55% |
| Avg Win | +4.88% |
| Avg Loss | -4.47% |
| Net P&L | +₹4,512 |
| Starting Capital | ₹123,456 |
| Ending Capital | ₹127,968 |

## Component Correlation

| Component | Max | Wins avg | Losses avg | Signal |
|-----------|-----|----------|------------|--------|
| Volume | 20 | 12.3 | 13.4 | ↓ losses higher |
| Momentum | 25 | 24.3 | 23.8 | → neutral |
| ↳ breakout | 7 | 8.0 | 8.0 | → neutral |
| ↳ rs | 5 | 11.9 | 12.4 | → neutral |
| ↳ rs delta | 0 | 4.9 | 5.0 | → neutral |
| Technical | 40 | 33.1 | 27.0 | ↑ |
| ↳ sma50 slope | 14 | 15.6 | 11.8 | ↑ strong |
| ↳ sma200 slope | 12 | 9.5 | 7.2 | ↑ |
| ↳ range pos% | 100 | 94.3 | 96.0 | ↓ (inverted — noisy with 5 losses) |
| Pattern | 15 | 10.5 | 11.8 | ↓ losses higher |

## Signal Rejection Breakdown (26,405 rejected)

| Reason | Count | % |
|--------|-------|---|
| swing:reject:adx_below_floor | 10,547 | 39.9% |
| signal_gate:hold:sideways | 6,123 | 23.2% |
| swing:reject:sector_weak:sideways | 3,614 | 13.7% |
| signal_gate:hold:bear | 2,511 | 9.5% |
| rr_gate:1.3 | 798 | 3.0% |
| signal_gate:hold:bull | 739 | 2.8% |
| insufficient_data | 645 | 2.4% |
| swing:reject:vix_high | 515 | 2.0% |
| signal_gate:avoid:bear | 463 | 1.8% |
| signal_gate:avoid:sideways | 358 | 1.4% |

## Analysis

**WARNING: 20 trades — too small to trust. Bull-period only (2025-2026).**

1y looks great but 2y (same v24) shows 47.7% WR with 65 trades. The 1y captured a bull-heavy period; the extra year in 2y includes 2024 bear phase where losses concentrate.

**Do not tune on 1y numbers. Use 2y as ground truth.**
