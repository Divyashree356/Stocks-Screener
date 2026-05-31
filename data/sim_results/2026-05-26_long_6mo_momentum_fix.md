# Sim Run: 2026-05-26 — Long mode 6mo after momentum fix + large cap gate 75

## Command
```bash
btst simulate --mode long --indices nifty50,niftybank,niftynext50 --period 6mo
```

## Changes active vs prior 6mo run (2026-05-25_flat_base_softgate.md)
- LONG_MOMENTUM_WEIGHT: 40 → 30
- LONG_TECHNICAL_WEIGHT: 30 → 40
- RSI scoring tightened: RSI >67 → 0 pts (was 15%); RSI 62-67 → 40% (was 75%)
- 60d return: added upper cap (>20% → 60%, >30% → 30%) — prevents rewarding extended stocks
- LONG_MIN_CONFIDENCE_LARGE_CAP: 80 → 75

## Results vs prior 6mo baseline

| Metric | Before (6mo, flat base softgate) | After (this run) | Delta |
|--------|----------------------------------|------------------|-------|
| Trades | 37 | 28 | -9 |
| Win rate | 43.2% | 39.3% | -3.9pp |
| Avg win | +7.25% | +7.06% | -0.19pp |
| Avg loss | -4.31% | -4.46% | -0.15pp |
| Net P&L | ₹+3,205 | ₹-1,755 | -4,960 |

## Component → Win Correlation

| Component | Max | Wins avg | Losses avg | Signal |
|-----------|-----|----------|------------|--------|
| Volume | 20 | 11.8 | 11.4 | → neutral |
| ↳ accum | 16 | 11.8 | 11.4 | → |
| Momentum | 30 | 28.4 | 27.9 | → neutral (was inverted — improved!) |
| ↳ price (rsi_pts) | 12 | 11.3 | 10.8 | → |
| ↳ breakout (ret60d_pts) | 12 | 10.5 | 10.6 | → neutral (was inverted — fixed!) |
| ↳ rs (prox52w_pts) | 6 | 3.3 | 3.7 | → |
| ↳ cb (rs_pts) | 4 | 3.7 | 3.8 | → |
| Technical | 40 | 21.4 | 22.4 | → neutral (slight inversion) |
| ↳ rsi (=sma200_pts) | 22 | 19.8 | 20.6 | ↓ inverted in this period |

## Pattern Validation

| Pattern | Trades | Win% | Avg Ret | vs Base |
|---------|--------|------|---------|---------|
| Flat Base | 7 | **71.4%** | +2.88% | **+32.1pp** |
| Ascending Triangle | 2 | 0.0% | -4.71% | -39.3pp |
| VCP | 1 | 0.0% | -1.23% | -39.3pp |
| No pattern | 18 | 39.3% | — | baseline |

## Signal Rejection Breakdown
- large_cap_low_confidence: 40.6% (was 41.2% — barely changed at 75 vs 80)
- sideways: 37.8% | bear: 11.3%

## Analysis

### Momentum inversion FIXED
- `ret60d_pts` (breakout): 10.5 wins vs 10.6 losses — near zero (was clearly inverted in 2y run)
- `rsi_pts` (price): 11.3 wins vs 10.8 losses — slight positive (was inverted)
- Momentum scoring restructure achieved its goal on component level

### But WR regressed
- Period: Nov 2025 – May 2026 = predominantly bear/sideways
- Technical (SMA200) now inverted in this period: stocks above SMA200 selected but still fell
  - In a bear market, above-SMA200 stocks are the "not yet fallen" ones — selection bias
- Fewer trades (28 vs 37) — stricter scoring filtered out marginal setups

### Large cap gate (75 vs 80)
- Still blocking 40.6% — negligible difference vs 80 (was 41.2%)
- Either very few large caps score 75-79, or they get blocked by regime gate first

### Flat Base very strong signal
- 71.4% WR (+32.1pp) with 7 trades — compelling but small sample
- Pattern consistently positive across all 3 runs (was +1.2pp, +2.6pp, now +32.1pp)
- Small samples amplify signal — needs 2y data to validate magnitude

## Concern
This 6mo is an unfavorable test period for long mode. Net P&L went negative.
Results unreliable with only 28 trades in a bear/sideways dominated period.

## Next Step
Run 2y sim with all current changes (momentum fix + weight swap + large cap 75) to get 100+
trade sample. The 2y run is the reliable baseline — 6mo bear period can't distinguish signal
from noise at 28 trades.
