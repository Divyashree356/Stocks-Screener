# Swing 1Y — v13 CB Recalibration (2026-05-29)

## Config
- Indices: nifty50, niftybank, niftyit, niftynext50
- Symbols: 109 | Period: 2025-05-29 → 2026-05-28
- Mode: swing | Holding: 10d | Min confidence: 80
- SCORING_VERSION: 13 (+ nse library upgraded to v3.0.0 → delivery data now available)

## Changes vs v9
- CB threshold: 0.70 → 0.88 (recalibrated for Indian large caps)
- CB gate: blocks only at exact 60d high (not within 7%)
- CB quality: tiered 0-3 (vol contraction + breakout vol)
- NSE library v3.0.0: delivery data now loads (20932 rows, was 0)

## Results

| Metric | Value |
|--------|-------|
| Total Trades | 28 |
| Wins / Losses | 19 / 9 |
| Win Rate | 67.9% |
| Avg Return | +1.85% |
| Avg Win | +4.70% |
| Avg Loss | -4.16% |
| Net P&L | +₹4,544 |
| Starting Capital | ₹123,456 |
| Ending Capital | ₹128,000 |

## vs v9 (best so far)

| Metric | v9 | v13 | Delta |
|--------|-----|-----|-------|
| Trades | 27 | 28 | +1 |
| Win Rate | **70.4%** | 67.9% | −2.5pp |
| Avg Return | **+2.09%** | +1.85% | −0.24% |
| Net P&L | **+₹4,972** | +₹4,544 | −₹428 |

## Component Correlations

| Component | Max | Wins avg | Losses avg | Signal |
|-----------|-----|----------|------------|--------|
| Volume | 35 | 12.6 | 11.0 | ↑ |
| Momentum | 25 | 23.8 | 23.1 | → |
| ↳ price | 22 | 2.8 | 3.8 | ↓ |
| ↳ breakout | 7 | 8.0 | 7.8 | → |
| ↳ rs | 5 | 7.2 | 6.4 | ↑ |
| ↳ rs delta | 2 | 5.0 | 5.0 | → |
| Technical | 28 | 31.5 | 31.1 | → |
| ↳ rsi | 14 | -3.8 | -1.3 | ↓ |
| ↳ macd | 10 | 12.6 | 13.3 | ↓ |
| ↳ sma200 slope | 9 | 14.3 | 11.7 | ↑ stronger |
| ↳ sr | 8 | 8.3 | 7.4 | ↑ |
| Pattern | 12 | 10.7 | 11.7 | → near-neutral |

## Key Findings

### CB still never fires (cb_score=0 for all 28 trades)
Even at 0.88 threshold, CB doesn't fire because:
- Trending stocks (in our swing universe) have EXPANDING ATR (ratio 0.93-1.79 observed)
- The window where both conditions hold (compressed ATR + price breakout on same day) is near-zero
- By the time a stock qualifies for swing screen (near 60d high, strong 5d trend), the consolidation phase is over

### Extra trade from delivery data, not CB
- v9 ran with 0 delivery rows (NSE library v2.1.2 broken)
- v13 ran with 20932 delivery rows (NSE library v3.0.0 fixed)
- The 1 extra trade is from delivery scoring changes, not CB threshold

### Confounding factor
v9 vs v13 comparison is confounded — v9 had no delivery data, v13 does.
A clean re-run of v9 scoring with delivery data would be the true baseline.

## Conclusions
1. CB is architecturally incompatible with momentum continuation swing universe
2. Remove CB from swing mode — dead signal
3. Need clean v9 re-run with delivery data for accurate baseline
4. NSE library fix is a net improvement — delivery data now correctly feeds live scores
