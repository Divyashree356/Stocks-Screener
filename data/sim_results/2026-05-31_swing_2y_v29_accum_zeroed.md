# Swing 2y Sim — v29 (accum zeroed)

**Date**: 2026-05-31  
**Period**: 2024-05-31 → 2026-05-30  
**SCORING_VERSION**: 29  
**Indices**: nifty50, niftybank, niftyit, niftynext50 (109 symbols)

## Changes vs v28
- accum_score zeroed — confirmed loss predictor (v26-v28: wins 6.4 vs losses 7.1-7.3, 3 consecutive runs)

## Results

| Metric | Value |
|--------|-------|
| Total Trades | 36 |
| Wins / Losses | 20 / 16 |
| Win Rate | **55.6%** |
| Avg Return | +0.63% |
| Avg Win | +4.94% |
| Avg Loss | -4.75% |
| Net P&L | +₹2,474 |
| Starting Capital | ₹123,456 |
| Ending Capital | ₹125,930 |

## Version History (2y WR)

| Version | Trades | WR | Key Change |
|---------|--------|----|------------|
| v24 | 65 | 47.7% | MACD+sma50_pos zeroed, range_pos activated |
| v27 | 49 | 53.1% | spike zeroed + pattern fixes |
| v28 | 54 | 53.7% | RS bull gate -3%→0% (minimal impact) |
| v29 | 36 | **55.6%** | accum zeroed |

## Component Correlation

| Component | Max | Wins avg | Losses avg | Signal |
|-----------|-----|----------|------------|--------|
| Volume | 20 | 3.2 | 5.1 | ↓ losses higher |
| ↳ delivery | 10 | 3.2 | 5.1 | ↓ inverted (36 trades — may be noise) |
| Momentum | 25 | 24.4 | 23.7 | → neutral |
| ↳ breakout | 7 | 8.0 | 7.8 | → neutral |
| ↳ rs | 5 | 12.4 | 11.4 | ↑ |
| ↳ rs delta | 0 | 4.9 | 4.8 | → neutral |
| Technical | 40 | 32.5 | 30.2 | ↑ strong |
| ↳ sma50 slope | 14 | 15.1 | 14.8 | → neutral (was top signal in v23, collapsed) |
| ↳ sma200 slope | 12 | 9.7 | 7.9 | ↑ strongest predictor (1.8pt gap) |
| ↳ range pos% | 100 | 93.3 | 90.9 | ↑ consistent |
| Pattern | 15 | 12.1 | 12.9 | → neutral |

## Analysis

**Accum zero worked** — 18 fewer trades (high-accum setups filtered out), WR +1.9pp.

**Delivery inverted** (3.2/5.1): same "late entry" dynamic as spike and accum. High delivery z-score on entry day = institutional buying already known to market = late entry. BUT: only 36 trades, may be noise. Risk of zeroing: delivery is a strong live signal (z-score vs stock's own baseline). Do not zero without 50+ trades confirming.

**sma200 slope emerged as strongest signal** (9.7/7.9 ↑, 1.8pt gap). Structural uptrend = wins. Currently weighted at 12pts (30% of technical). Candidate for weight increase.

**sma50 slope fully neutral** (15.1/14.8) — was top signal in v23. Collapsed as trade population changed. Could reduce its weight in favour of sma200.

**WR plateau**: 55.6% with 36 trades. Sample too small for high-confidence tuning. Need to either expand universe or accept current level.

## Next Steps (priority order)
1. Reweight technical: reduce sma50_slope, increase sma200_slope (data-backed)
2. Delivery: run one more version, confirm inversion before zeroing
3. Expand universe beyond 109 stocks for more reliable signal
