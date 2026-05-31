# v23 Swing 1y — SMA50 split (pos + slope)

**Date:** 2026-05-30  
**Period:** 2025-05-30 → 2026-05-29  
**Indices:** nifty50, niftybank, niftyit, niftynext50 (109 symbols)  
**Config:** SCORING_VERSION=23

## Results

| Metric | Value |
|--------|-------|
| Trades | 28 |
| Win Rate | 67.9% |
| Avg Return | +1.88% |
| Avg Win | +4.78% |
| Avg Loss | -4.25% |
| Net P&L | ₹+4,768 |

## Key Finding: SMA50 split result

| Component | Max | Wins avg | Losses avg | Signal |
|-----------|-----|----------|------------|--------|
| sma50 pos | 7 | 6.8 | 6.8 | → neutral |
| sma50 slope | 7 | 7.9 | 5.8 | ↑ strong |

**sma50_pos_pts is noise. sma50_slope_pts is the signal.**  
Position vs SMA50 does not predict wins. SMA50 rising does.

## Full correlation

| Component | Max | Wins avg | Losses avg | Signal |
|-----------|-----|----------|------------|--------|
| Volume | 20 | 11.7 | 12.0 | neutral |
| Momentum | 25 | 24.2 | 23.0 | ↑ |
| ↳ breakout | 7 | 8.0 | 8.0 | neutral |
| ↳ rs | 5 | 11.3 | 10.6 | ↑ |
| Technical | 40 | 34.1 | 32.3 | ↑ |
| ↳ macd | 15 | 12.8 | 13.7 | ↓ loss predictor |
| ↳ sma50 pos | 7 | 6.8 | 6.8 | neutral |
| ↳ sma50 slope | 7 | 7.9 | 5.8 | ↑ strong |
| ↳ sma200 slope | 12 | 7.7 | 6.1 | ↑ |
| ↳ range pos% | 100 | 92.8 | 86.7 | ↑ |
| Pattern | 15 | 10.7 | 11.4 | neutral |

## Next actions
- Reduce sma50_pos_pts weight (neutral → remove or halve)
- Increase sma50_slope_pts weight (strong predictor)
- Address MACD inversion (consistent ↓ across v21/v22/v23)
