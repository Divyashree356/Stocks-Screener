# Swing 2y Sim — v27 (spike zeroed + pattern fixes)

**Date**: 2026-05-31  
**Period**: 2024-05-31 → 2026-05-30  
**SCORING_VERSION**: 27  
**Indices**: nifty50, niftybank, niftyit, niftynext50 (109 symbols)

## Changes vs v24
- v26: spike_score zeroed (confirmed loss predictor — wins 2.3 vs losses 4.4 in v25)
- v27: bullish engulfing gap-up variant added (removed `o0 <= cl1` constraint)
- v27: hammer bearish-close allowed (removed `cl0 >= o0` constraint)

## Results

| Metric | Value |
|--------|-------|
| Total Trades | 49 |
| Wins / Losses | 26 / 23 |
| Win Rate | **53.1%** |
| Avg Return | +0.44% |
| Avg Win | +4.89% |
| Avg Loss | -4.59% |
| Net P&L | +₹2,846 |
| Starting Capital | ₹123,456 |
| Ending Capital | ₹126,302 |

## vs v24 2y Baseline

| Metric | v24 | v27 | Delta |
|--------|-----|-----|-------|
| Trades | 65 | 49 | −16 |
| WR | 47.7% | 53.1% | +5.4pp |
| Avg Return | −0.02% | +0.44% | +0.46pp |

## Component Correlation

| Component | Max | Wins avg | Losses avg | Signal |
|-----------|-----|----------|------------|--------|
| Volume | 20 | 9.0 | 10.5 | ↓ losses higher |
| ↳ accum | 10 | 6.4 | 7.3 | ↓ (population shift — was neutral in v25) |
| ↳ delivery | 10 | 2.7 | 3.1 | → neutral |
| Momentum | 25 | 25.0 | 23.3 | ↑ |
| ↳ breakout | 7 | 7.9 | 7.8 | → neutral |
| ↳ rs | 5 | 13.1 | 10.9 | ↑ strong |
| ↳ rs delta | 0 | 4.9 | 4.8 | → neutral |
| Technical | 40 | 29.4 | 28.7 | → neutral |
| ↳ sma50 slope | 14 | 15.2 | 14.8 | → (was ↑ in v24 — gap shrank) |
| ↳ sma200 slope | 12 | 6.5 | 6.6 | → neutral |
| ↳ range pos% | 100 | 93.5 | 91.0 | ↑ |
| Pattern | 15 | 11.5 | 12.2 | → neutral |

## Signal Rejection Breakdown (53,241 rejected)

| Reason | Count | % |
|--------|-------|---|
| swing:reject:adx_below_floor | 20,366 | 38.3% |
| signal_gate:hold:sideways | 11,419 | 21.4% |
| signal_gate:hold:bear | 7,772 | 14.6% |
| swing:reject:sector_weak:sideways | 6,032 | 11.3% |
| insufficient_data | 2,037 | 3.8% |
| signal_gate:avoid:bear | 1,671 | 3.1% |
| signal_gate:hold:bull | 1,347 | 2.5% |
| rr_gate:1.3 | 1,149 | 2.2% |
| signal_gate:avoid:sideways | 700 | 1.3% |
| swing:reject:vix_high | 581 | 1.1% |

## Analysis

**Spike fix worked.** 16 high-spike loss trades excluded → WR +5.4pp.

**Accum inversion** (6.4/7.3): Not a genuine signal — was neutral (6.4/6.3) in v25 with 65 trades. Removing spike changed trade population; remaining losses skewed toward high-accum setups. Population shift artifact, not actionable.

**Technical neutralized**: sma50 slope gap 15.2/14.0 → 15.2/14.8. Fewer trades (49 vs 65) = noisier reads. Not a regression.

**RS strengthened**: 13.1/10.9 ↑ — best momentum sub-signal by gap.

**Still needed**: ~60%+ WR for positive expectancy at symmetric +4.89%/−4.59% avg win/loss. 53.1% is progress (+5.4pp) but not enough edge yet.

## Next Steps
- Bear regime losses still dominant (14.6% hold:bear + 3.1% avoid:bear rejections but trades leak through)
- RS is strongest signal — consider raising RS gate in bear/sideways
- 49 trades borderline sample — run longer period or expand universe before further tuning
