# Swing 2y Sim — v28 (RS bull gate tightened)

**Date**: 2026-05-31  
**Period**: 2024-05-31 → 2026-05-30  
**SCORING_VERSION**: 28  
**Indices**: nifty50, niftybank, niftyit, niftynext50 (109 symbols)

## Changes vs v27
- RS bull gate tightened: threshold -3.0% → 0.0% (RS_WEAK_THRESHOLD)
- Stocks underperforming Nifty in bull now get WATCH instead of BUY

## Results

| Metric | Value |
|--------|-------|
| Total Trades | 54 |
| Wins / Losses | 29 / 25 |
| Win Rate | **53.7%** |
| Avg Return | +0.52% |
| Avg Win | +4.94% |
| Avg Loss | -4.60% |
| Net P&L | +₹3,468 |
| Starting Capital | ₹123,456 |
| Ending Capital | ₹126,924 |

## vs v27 2y

| Metric | v27 | v28 | Delta |
|--------|-----|-----|-------|
| Trades | 49 | 54 | +5 |
| WR | 53.1% | 53.7% | +0.6pp |
| Avg Return | +0.44% | +0.52% | +0.08pp |

## Component Correlation

| Component | Max | Wins avg | Losses avg | Signal |
|-----------|-----|----------|------------|--------|
| Volume | 20 | 10.0 | 11.0 | ↓ losses higher |
| ↳ accum | 10 | 6.4 | 7.1 | ↓ persistent inverted (3rd consecutive run) |
| ↳ delivery | 10 | 3.6 | 4.0 | → neutral |
| Momentum | 25 | 24.3 | 23.2 | ↑ |
| ↳ breakout | 7 | 7.9 | 7.8 | → neutral |
| ↳ rs | 5 | 12.5 | 10.4 | ↑ strong |
| ↳ rs delta | 0 | 4.9 | 4.8 | → neutral |
| Technical | 40 | 29.3 | 28.3 | ↑ |
| ↳ sma50 slope | 14 | 15.0 | 14.7 | → neutral (gap shrinking v24→v28) |
| ↳ sma200 slope | 12 | 6.6 | 6.3 | → neutral |
| ↳ range pos% | 100 | 93.0 | 90.3 | ↑ |
| Pattern | 15 | 12.3 | 12.8 | → neutral |

## Analysis

**RS gate had minimal impact (+0.6pp WR).** Root cause: paper_trader trades BOTH BUY and WATCH signals. Tightening bull RS gate downgrades BUY→WATCH but doesn't filter trades — stocks between RS -3% and 0% still execute. Gate relabeled, didn't filter.

To get real effect: block WATCH in sim (only trade BUY) OR make bull RS gate hard reject (→HOLD).

**Accum inverted 3 consecutive runs** (v26: 6.4/7.3, v27: 6.4/7.3, v28: 6.4/7.1). Not population artifact — persistent. Likely a real signal: high accumulation score on entry day correlates with losses (same "chasing" dynamic as spike, just weaker).

**sma50 slope gap shrinking**: v24=15.2/14.0, v27=15.2/14.8, v28=15.0/14.7. Losing discriminatory power as trade pool changes.

**WR plateau**: 53-54% across last 3 versions. Marginal changes not moving the needle. Need a different lever.

## Next Steps (priority order)
1. Zero accum (persistent ↓ across 3 runs — real signal, not noise)
2. Block WATCH signals in sim (test if RS bull gate then has real impact)
3. Expand universe beyond 109 stocks for more trade volume
