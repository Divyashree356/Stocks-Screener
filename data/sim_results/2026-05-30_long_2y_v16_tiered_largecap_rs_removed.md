# Long Mode Sim — 2y, SCORING_VERSION=16

**Date:** 2026-05-30  
**Period:** 2024-05-30 → 2026-05-29  
**Indices:** nifty50, niftybank, niftynext50 (105 symbols)  
**Mode:** long | Holding: 25d | Min confidence: 60 | Max positions: 10

## Changes vs v14 (last 2y run, 38.4% WR)

- VCP penalty: -8 → -15
- SMA200 fresh cross floor: 1% → 3%
- Flat base bonus: +10 → +13
- RS removed from long momentum (LONG_MOMENTUM_RS_ENABLED=False)
- RSI sub-weight: 0.70 → 0.85; prox52w: 0.30 → 0.15
- Large cap gate: tiered (hard floor 75→65, bull-only zone 65-74)

## Results

| Metric | Value |
|--------|-------|
| Total Trades | 142 |
| Win Rate | **36.6%** |
| Avg Return | **-0.46%** |
| Avg Win | +7.36% |
| Avg Loss | -4.97% |
| Wins / Losses | 52 / 90 |
| Net P&L | ₹-6,502 |
| Starting Capital | ₹123,456 |
| Ending Capital | ₹116,954 |
| Hold Extensions | 0 |

## Component → Win Correlation

| Component | Max | Wins avg | Losses avg | Signal |
|-----------|-----|----------|------------|--------|
| Volume | 20 | 11.4 | 10.8 | neutral |
| ↳ accum | 16 | 11.2 | 10.6 | ↑ |
| ↳ delivery | 4 | 0.2 | 0.2 | → |
| Momentum | 40 | 38.5 | 38.2 | neutral |
| ↳ rsi | 24 | 34.0 | 33.8 | → |
| ↳ prox52w | 8 | 4.5 | 4.5 | → |
| Technical | 30 | 14.5 | 15.0 | neutral |
| ↳ sma200 | 16 | 15.1 | 15.7 | ↓ inverted |
| ↳ sma50 | 4 | 3.2 | 3.7 | ↓ inverted |
| Pattern | 0 | 0.0 | 0.0 | neutral |

## Signal Rejection Breakdown (50,895 rejected)

| Reason | Count | % |
|--------|-------|---|
| long:reject:large_cap_low_confidence | 18,519 | 36.4% |
| signal_gate:hold:sideways | 17,961 | 35.3% |
| signal_gate:hold:bear | 4,540 | 8.9% |
| insufficient_data | 2,044 | 4.0% |
| signal_gate:avoid:sideways | 1,772 | 3.5% |
| signal_gate:avoid:bear | 1,139 | 2.2% |
| signal_gate:hold:bull | 1,135 | 2.2% |
| rr_gate:1.9 | 1,121 | 2.2% |
| long:bull_reject:adx_lt20 | 454 | 0.9% |
| long:bull_reject:tech_zero_other | 420 | 0.8% |
| long:bull_reject:weak_momentum | 281 | 0.6% |

## Multi-week Pattern Validation

| Pattern | Trades | Win% | Avg Ret | vs Base | Without Win% |
|---------|--------|------|---------|---------|--------------|
| Flat Base | 19 | 57.9% | +2.27% | +21.3pp | 33.3% |
| — no pattern — | 123 | 36.6% | — | baseline | — |

## Analysis

### Regression: 36.6% WR vs 41.8% baseline

**Root cause candidates:**

1. **Large cap gate lowered (75→65) admitted more trades in bear period.** 18,519 large cap rejections still dominate (36.4%) — gate still firing heavily, but 142 trades vs 138 baseline means ~4 extra trades let through. More likely the 2y window includes 2024 bear where large caps at 65-74 confidence underperform severely.

2. **Momentum ceiling effect** — both winners (38.5) and losers (38.2) at ceiling of max 40. RSI raising to 0.85 sub-weight didn't separate groups — just pushed both to ceiling. No discrimination.

3. **SMA200 persistently inverted** — wins 15.1 vs losses 15.7. SMA200 is NOT predictive over 2y. Stocks well above SMA200 in a bear market still fall. The SMA200 component is noise that penalizes the right stocks (near SMA200, building base) and rewards the wrong ones (extended moves).

4. **1y vs 2y divergence** (52.6% vs 36.6%) — the 1y window (May 2025-2026) was predominantly bull. The 2y adds 2024 which had significant sideways/bear periods. All changes calibrated on 1y data may be overfitting to bull market.

### What IS working
- **Flat base**: 19 trades, 57.9% WR, +21.3pp vs base — strongest and most consistent signal across all runs (2y, 1y, multiple versions)
- **Volume accum**: mild positive (11.2 vs 10.6) — consistent across all runs

### What's NOT working
- **RSI**: 34.0 vs 33.8 — ceiling effect completely erased discrimination
- **SMA200**: inverted again — structural problem, not tunable
- **prox52w**: 4.5 vs 4.5 — flat, no signal
- **Large cap gate change**: inconclusive — may have added bad bear-period large cap trades

## Comparison vs All Long Mode Runs

| Run | Period | WR | Avg Ret | Trades | Key change |
|-----|--------|-----|---------|--------|------------|
| 2026-05-26 baseline | 2y | 41.8% | +0.25% | 170 | pre-all-changes |
| 2026-05-27 post-flow-fixes | 2y | 38.4% | -0.34% | 138 | flow fixes exposed RSI slope bug |
| 2026-05-27 1y baseline | 1y | 50.0% | — | ~50 | before flow fixes |
| 2026-05-29 v14 | 1y | 52.6% | +1.66% | 57 | RSI slope removed |
| **2026-05-30 v16** | **2y** | **36.6%** | **-0.46%** | **142** | tiered large cap, RS removed, flat base +13 |

## Key Structural Problem

**Scoring model has ceiling problem.** Passing gates score near-identically:
- Momentum max=40, both groups at 38.2-38.5 (95%+ of max)
- Technical max=30, both groups at 14.5-15.0 (50% of max, but inverted)

Raising sub-weights pushes all passing stocks to ceiling → no discrimination.
The gates (ADX, R:R, regime, RS) are doing all the work. Once through gates, score = noise.

## Next Steps — Structural rethink needed

1. **Flat base as primary gate** — only take signals with flat base (57.9% WR, +21pp). Reduces to ~10-15 trades/2y but high quality.
2. **SMA200 remove from scoring entirely** — consistently inverted or neutral across 5+ runs. Replace with regime-aware structural check.
3. **Momentum score ceiling fix** — RSI at 0.85 sub-weight jams everything at max. Revert RSI to 0.70, restore prox52w to 0.30.
4. **Revert large cap gate** — insufficient evidence tiered gate helps in bear periods. Restore to 75.
5. **Consider regime-conditional scoring** — weight set should differ in bull vs sideways.
