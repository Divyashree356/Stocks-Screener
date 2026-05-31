# Sim Run: 2026-05-27 — Long 2y post momentum fix (RSI tighten + 60d cap + large cap 75)

## Command
```bash
btst simulate --mode long --indices nifty50,niftybank,niftynext50 --period 2y
```

## Config vs Baseline
- LONG_MIN_CONFIDENCE_LARGE_CAP: 80 → **75**
- RSI scoring: >67 → 0pts (was 15%); 62-67 → 40% (was 75%)
- 60d return: capped at >20% → 60%, >30% → 30% (prevents rewarding extended stocks)
- Weights: unchanged (Momentum 40%, Technical 30%, Volume 20%, Fundamentals 10%)
- SCORING_VERSION: 2 (cache invalidated — fresh scoring)

## Results vs Baseline

| Metric | Baseline (2026-05-26) | This Run | Delta |
|--------|----------------------|----------|-------|
| Trades | 154 | **170** | +16 |
| Win rate | 40.3% | **41.8%** | **+1.5pp** |
| Avg win | +6.96% | +6.81% | -0.15pp |
| Avg loss | -4.64% | -4.46% | **+0.18pp** |
| Avg return | +0.03% | **+0.25%** | +0.22pp |
| Net P&L | ₹+3,325 | **₹+4,088** | +₹763 |

## Component → Win Correlation

| Component | Max | Wins avg | Losses avg | Diff | Signal |
|-----------|-----|----------|------------|------|--------|
| Volume | 20 | 11.4 | 11.4 | 0 | → neutral |
| ↳ accum | 16 | 11.4 | 11.4 | → | |
| Momentum | 40 | 36.1 | 36.4 | -0.3 | → neutral (was -0.4 inverted) |
| ↳ price (rsi_pts) | 16 | 14.9 | 14.1 | **+0.8** | ↑ fixed (was -0.3 inverted) |
| ↳ breakout (ret60d_pts) | 16 | 14.3 | 15.1 | -0.8 | ↓ slight inversion (was -0.4) |
| ↳ rs (prox52w_pts) | 8 | 5.5 | 5.2 | +0.3 | → |
| ↳ cb (rs_pts) | 6 | 2.5 | 3.3 | -0.8 | ↓ slight |
| Technical | 30 | 14.8 | 13.6 | **+1.2** | ↑ positive |
| ↳ rsi (sma200_pts) | 16 | 14.8 | 13.5 | **+1.3** | ↑ |
| ↳ macd (sma50_pts) | 4 | 3.9 | 3.7 | +0.2 | → |

## Pattern Validation

| Pattern | Trades | Win% | Avg Ret | vs Base |
|---------|--------|------|---------|---------|
| Flat Base | 55 | 43.6% | +0.76% | **+1.9pp** |
| VCP | 4 | 50.0% | +0.71% | +8.2pp (4 trades — noise) |
| Ascending Triangle | 5 | 20.0% | -1.29% | **-21.8pp** |
| No pattern | 106 | 41.8% | — | baseline |

## Signal Rejection Breakdown

| Reason | Count | % |
|--------|-------|---|
| long:reject:large_cap_low_confidence | 19,432 | 38.1% |
| signal_gate:hold:sideways | 18,745 | 36.7% |
| signal_gate:hold:bear | 4,530 | 8.9% |
| insufficient_data | 2,066 | 4.0% |
| signal_gate:avoid:sideways | 1,841 | 3.6% |
| signal_gate:hold:bull | 1,218 | 2.4% |
| signal_gate:avoid:bear | 1,141 | 2.2% |

## Key Findings

1. **Momentum inversion fixed** — overall momentum now neutral (-0.3 vs -0.4 baseline). RSI price component flipped from inverted (-0.3) to positive (+0.8) after tightening.
2. **60d return cap partially worked** — breakout still slightly inverted (-0.8 vs -0.4 baseline). Cap prevents extreme values but underlying signal noise remains.
3. **Technical is the reliable predictor** (+1.2 diff) — SMA200 zone scoring works directionally.
4. **WR improved +1.5pp, P&L +23%** — momentum fix is net positive.
5. **Large cap gate at 75 still blocks 38.1%** — barely less than 80 (was 38.5%). The 75-79 confidence band has very few candidates; most are blocked by regime gates first.
6. **Flat Base consistently +1.9pp** — small but reliable lift across all 3 runs (was +1.2pp, +2.6pp, now +1.9pp). Signal is real but modest at this sample size.
7. **Ascending Triangle consistently bad** — -21.8pp vs base. Avoid or penalize.

## vs All Long Runs

| Run | Trades | WR | Avg Ret | Notes |
|-----|--------|----|---------|-------|
| 2y baseline (2026-05-26) | 154 | 40.3% | +0.03% | Pre-fix |
| 6mo momentum fix (2026-05-26) | 28 | 39.3% | — | Bear period, unreliable |
| **2y post-fix (this)** | **170** | **41.8%** | **+0.25%** | Clean baseline |

## Next Steps
- 60d return breakout still inverted — consider removing or replacing with different momentum signal
- Ascending Triangle: add scoring penalty or exclude from pattern bonus
- Large cap gate at 75: negligible vs 80 — not worth further tuning
- Run 2y swing sim to build swing equivalent of this baseline
