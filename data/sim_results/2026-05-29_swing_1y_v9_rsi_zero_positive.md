# Swing 1Y — v9 RSI Zero Positive (2026-05-29)

## Config
- Indices: nifty50, niftybank, niftyit, niftynext50
- Symbols: 109 | Period: 2025-05-29 → 2026-05-28
- Mode: swing | Holding: 10d | Min confidence: 80
- SCORING_VERSION: 9

## Changes vs v8
- RSI positive zones zeroed: 50-75 now 0pts (was +2 to +6pts)
- Kept negative penalties unchanged: >75 = -6pts, 40-50 = -6pts, <40 = -10pts

## Results

| Metric | Value |
|--------|-------|
| Total Trades | 27 |
| Wins / Losses | 19 / 8 |
| Win Rate | **70.4%** |
| Avg Return | +2.09% |
| Avg Win | +4.70% |
| Avg Loss | -4.10% |
| Net P&L | +₹4,972 |
| Starting Capital | ₹123,456 |
| Ending Capital | ₹128,428 |

## Progression: v6 → v8 → v9

| Version | Trades | WR | Avg Return | Net P&L |
|---------|--------|-----|-----------|---------|
| v6 baseline | 55 | 56.8% | +1.12% | ~+₹2.4k |
| v8 RSI reweight | 30 | 66.7% | +1.87% | +₹4,969 |
| v9 RSI zero positive | 27 | 70.4% | +2.09% | +₹4,972 |

## Component Correlations

| Component | Max | Wins avg | Losses avg | Signal |
|-----------|-----|----------|------------|--------|
| Volume | 35 | 12.1 | 10.0 | ↑ positive |
| Momentum | 25 | 23.8 | 23.6 | → neutral |
| ↳ price | 22 | 2.8 | 4.1 | ↓ |
| ↳ breakout | 7 | 8.0 | 7.8 | → |
| ↳ rs | 5 | 7.2 | 7.0 | → |
| ↳ rs delta | 2 | 5.0 | 5.0 | → |
| Technical | 28 | 31.5 | 32.0 | → neutral |
| ↳ rsi | 14 | -3.8 | -1.5 | ↓ both negative (penalty-only) |
| ↳ macd | 10 | 12.6 | 13.1 | → near-neutral |
| ↳ sma200 slope | 9 | 14.3 | 12.9 | ↑ |
| ↳ sr | 8 | 8.3 | 7.5 | ↑ |
| Pattern | 12 | 10.7 | 11.9 | ↓ losses score higher — needs investigation |

## Top Rejection Reasons (26,465 rejected)
- adx_below_floor: 10,593 (40.0%)
- signal_gate:hold:sideways: 9,399 (35.5%)
- signal_gate:hold:bear: 2,505 (9.5%)
- rr_gate:1.3: 807 (3.0%)
- swing:reject:vix_high: 515 (1.9%)

## Key Observations
1. RSI zero-positive confirmed improvement: WR 66.7% → 70.4%
2. RSI still shows ↓ even as penalty-only (-3.8 wins vs -1.5 losses) — some winners have RSI <50 or >75 but win anyway
3. Volume strongest discriminator (12.1 vs 10.0)
4. SMA200 slope weight raise consistently beneficial
5. MACD near-neutral now — inversion shrinking
6. Pattern ↓ (10.7 vs 11.9) — losses score higher on pattern, needs root cause analysis

## Open Questions
- Pattern score inversion: close position + SMA50 alignment + candlestick bonus — which sub-component driving losses higher?
- RSI penalty zones validity: if winners have more RSI penalties (-3.8), are penalties filtering right stocks?
