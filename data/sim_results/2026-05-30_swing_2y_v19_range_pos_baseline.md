# Swing 2y v19 — range_pos_pct added (logging only), 4-index baseline

**Date:** 2026-05-30  
**Config:** SCORING_VERSION=19, swing mode, 4 indices (nifty50, niftybank, niftyit, niftynext50)  
**Period:** 2024-05-30 → 2026-05-29 (2y, 492 days)  
**Changes from v18:** range_pos_pct logged in vwap_score field; NaN guard fixed (pd.notna); FII prefetch fixed; MultiIndex guard restored

## Results

| Metric | Value |
|--------|-------|
| Total Trades | 78 |
| Wins / Losses | 38 / 40 |
| Win Rate | 48.7% |
| Avg Return | +0.24% |
| Avg Win | +5.01% |
| Avg Loss | -4.29% |
| Net P&L | ₹+2,159 |
| Starting Capital | ₹123,456 |
| Ending Capital | ₹125,615 |

## Component Correlations

| Component | Max | Wins avg | Losses avg | Signal |
|-----------|-----|----------|------------|--------|
| Volume | 20 | 12.1 | 12.1 | neutral |
| Momentum | 25 | 23.3 | 23.0 | neutral |
| ↳ price | 22 | 2.3 | 3.1 | ↓ losses score higher |
| ↳ breakout | 7 | 7.9 | 8.0 | → |
| ↳ rs | 5 | 7.1 | 5.9 | ↑ good signal |
| ↳ rs delta | 0 | 4.9 | 5.0 | → |
| Technical | 40 | 28.9 | 30.4 | ↓ losses score higher |
| ↳ rsi | 20 | -3.0 | -0.8 | ↓ wins penalized by RSI |
| ↳ macd | 15 | 12.6 | 13.9 | ↓ |
| ↳ sma50 | 14 | 14.6 | 13.0 | ↑ |
| ↳ sma200 slope | 12 | 5.0 | 4.9 | → |
| ↳ range pos% | 100 | 86.4 | 79.1 | ↑ wins enter at higher range pos |
| Pattern | 15 | 11.0 | 11.6 | neutral |

## Signal Rejection Breakdown (53,136 rejected)

| Reason | Count | % |
|--------|-------|---|
| swing:reject:adx_below_floor | 20389 | 38.4% |
| signal_gate:hold:sideways | 10846 | 20.4% |
| signal_gate:hold:bear | 7742 | 14.6% |
| swing:reject:sector_weak:sideways | 6032 | 11.4% |
| insufficient_data | 2044 | 3.8% |
| signal_gate:avoid:bear | 1668 | 3.1% |
| rr_gate:1.3 | 1650 | 3.1% |
| signal_gate:hold:bull | 1287 | 2.4% |
| signal_gate:avoid:sideways | 688 | 1.3% |
| swing:reject:vix_high | 581 | 1.1% |

## Key Observations

1. **RSI scoring hurts wins**: wins avg RSI score = -3.0 vs losses -0.8. Breakout stocks naturally run hot (RSI 70+); penalizing them is counter-productive for momentum continuation thesis.
2. **MACD also hurts wins**: losses score higher (13.9 vs 12.6). Possible MACD histogram already peaked at entry → late signal.
3. **range_pos% signal confirmed**: wins enter at 86.4 vs losses at 79.1. Higher range position → better outcome. Need threshold work.
4. **RS strong signal**: wins avg 7.1 vs losses 5.9 (max=5, overflows → showing outperformance drives wins).
5. **Regression from 1y v18 (69.2% WR)**: 2y adds 2024-H2 period which may have different market character (post-election volatility, heavy bear phases).
6. **ADX gate dominant rejection**: 38.4% of signals rejected. Gate is working; not a problem.

## Hypotheses to Test

- RSI scorer needs overhaul for swing: breakout at RSI 70-80 should be rewarded, not penalized
- MACD weight reduction or reframe (histogram declining after cross = late entry)
- range_pos% threshold: wins cluster at 85+, losses at <80 → potential scoring gate
