# Swing 2y Sim — v31 (momentum 25→35, technical 50→40)

**Date**: 2026-05-31  
**Period**: 2024-05-31 → 2026-05-30  
**SCORING_VERSION**: 31  
**Indices**: nifty50, niftybank, niftyit, niftynext50 (109 symbols)

## Changes vs v30
- SWING_MOMENTUM_WEIGHT: 25 → 35 (+10 from volume reweight; RS is strongest predictor)
- SWING_TECHNICAL_WEIGHT: 50 → 40 (reverted; v30 ceiling effect confirmed)

## Results

| Metric | Value |
|--------|-------|
| Total Trades | 66 |
| Wins / Losses | 38 / 28 |
| Win Rate | **57.6%** |
| Avg Return | +1.04% |
| Avg Win | +5.06% |
| Avg Loss | -4.41% |
| Net P&L | +₹7,115 |
| Starting Capital | ₹123,456 |
| Ending Capital | ₹130,571 |

## Version History (2y)

| Version | Trades | WR | Avg Return | Key Change |
|---------|--------|----|------------|------------|
| v24 | 65 | 47.7% | −0.02% | MACD+sma50_pos zeroed, range_pos activated |
| v27 | 49 | 53.1% | +0.44% | spike zeroed |
| v29 | 36 | 55.6% | +0.63% | accum zeroed |
| v30 | 54 | 53.7% | +0.54% | tech 40→50 (regressed — ceiling effect) |
| **v31** | **66** | **57.6%** | **+1.04%** | momentum 25→35, tech 50→40 |

## Component Correlation

| Component | Max | Wins avg | Losses avg | Signal |
|-----------|-----|----------|------------|--------|
| Volume | 10 | 3.9 | 3.4 | → neutral |
| ↳ delivery | 10 | 3.9 | 3.4 | → neutral |
| Momentum | 35 | 33.2 | 32.7 | → neutral |
| ↳ breakout | 10 | 11.6 | 11.9 | → neutral |
| ↳ rs | 7 | 16.8 | 15.5 | ↑ consistent |
| ↳ rs delta | 0 | 4.9 | 4.9 | → neutral |
| Technical | 40 | 27.4 | 27.0 | → neutral |
| ↳ sma50 slope | 14 | 14.8 | 14.2 | ↑ small |
| ↳ sma200 slope | 12 | 5.2 | 6.1 | ↓ inverted (0.9pt gap — borderline noise) |
| ↳ range pos% | 100 | 90.9 | 87.5 | ↑ consistent (3.4pt gap) |
| Pattern | 15 | 12.3 | 12.3 | → perfectly neutral |

## Analysis

**Best 2y result**: more trades (66) AND higher WR (57.6%) — genuine improvement, not just stricter filtering.

**Avg win > avg loss for first time**: +5.06% vs −4.41%. Profit factor ≈ 1.56. Real edge forming.

**RS most consistent signal** across all versions (v24→v31). Moving momentum weight here paid off.

**range pos%** persistent positive (3.4pt gap, was 2.4pt in v30) — stocks entering near top of S/R range do better.

**sma200 slope inverted** (5.2/6.1 ↓): counterintuitive. 0.9pt gap with 66 trades = borderline noise. Watch next version before acting. If confirmed → zero sma200 positive scoring (keep only penalty for below SMA200).

**sma50 slope near ceiling**: 14.8/14.2 ↑ small gap. Almost everyone who passes gate has sma50_rising=True → little discrimination left.

## Next Steps
1. Run 1y to see bull-period behavior
2. Watch sma200 inversion — if confirmed in next version, zero positive scoring (keep below-SMA200 penalty only)
3. Implement bearish pattern hard gates (distribution day detection) — planned
4. Expand universe if more trades needed for signal clarity
