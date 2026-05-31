# Swing 1Y — v8 RSI Reweight (2026-05-29)

## Config
- Indices: nifty50, niftybank, niftyit, niftynext50
- Symbols: 109 | Period: 2025-05-29 → 2026-05-28
- Mode: swing | Holding: 10d | Min confidence: 80
- SCORING_VERSION: 8

## Changes vs v6 baseline
- RSI sub-weight: 0.45 → 0.15 (ideal zone: 18pts → 6pts)
- MACD accelerating: 0.30 → 0.38 (12pts → 15pts)
- SMA200 strong bull: 0.20 → 0.30 (8pts → 12pts)

## Results

| Metric | Value |
|--------|-------|
| Total Trades | 30 |
| Wins / Losses | 20 / 10 |
| Win Rate | **66.7%** |
| Avg Return | +1.87% |
| Avg Win | +4.70% |
| Avg Loss | -3.79% |
| Net P&L | +₹4,969 |
| Starting Capital | ₹123,456 |
| Ending Capital | ₹128,425 |

## vs v6 baseline (55 trades, 56.8% WR, +1.12% avg)
- Trades: 55 → 30 (quality filter working — fewer marginal entries)
- Win Rate: 56.8% → 66.7% (+9.9pp)
- Avg Return: +1.12% → +1.87%

## Component Correlations

| Component | Max | Wins avg | Losses avg | Signal |
|-----------|-----|----------|------------|--------|
| Volume | 35 | 11.9 | 9.4 | ↑ positive |
| Momentum | 25 | 23.4 | 22.9 | → neutral |
| ↳ price | 22 | 2.6 | 3.7 | ↓ |
| ↳ breakout | 7 | 8.0 | 7.8 | → |
| ↳ rs | 5 | 7.0 | 6.0 | ↑ |
| ↳ rs delta | 2 | 5.0 | 5.0 | → |
| Technical | 28 | 33.0 | 33.3 | → neutral |
| ↳ rsi | 14 | -1.9 | 1.5 | ↓ still inverted |
| ↳ macd | 10 | 12.8 | 13.5 | ↓ mild inversion |
| ↳ sma200 slope | 9 | 13.7 | 11.9 | ↑ weight raise paying off |
| ↳ sr | 8 | 8.5 | 6.7 | ↑ |
| Pattern | 12 | 10.9 | 12.0 | ↓ |

## Top Rejection Reasons (26,432 rejected)
- adx_below_floor: 10,581 (40.0%)
- signal_gate:hold:sideways: 9,192 (34.8%)
- signal_gate:hold:bear: 2,499 (9.5%)
- rr_gate:1.3: 1,014 (3.8%)
- swing:reject:vix_high: 515 (1.9%)

## Key Observations
1. RSI zone still inverted at reduced weight (-1.9 wins vs 1.5 losses) — positive RSI pts may add more noise than signal
2. MACD mildly inverted (12.8 vs 13.5) — worth monitoring
3. Volume strongest positive discriminator
4. SMA200 slope weight raise confirmed beneficial (13.7 vs 11.9)

## Next Hypothesis
- Zero out positive RSI cases entirely, keep only negative penalties (overbought/downtrend)
- Low-risk: max 6pts either way at current weight
