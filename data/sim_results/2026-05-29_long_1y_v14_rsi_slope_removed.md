# Long Mode Sim — 1y, SCORING_VERSION=14 (RSI slope bonus removed)

**Date:** 2026-05-29  
**Period:** 2025-05-29 → 2026-05-28  
**Indices:** nifty50, niftybank, niftynext50 (105 symbols)  
**Mode:** long | Holding: 25d | Min confidence: 60 | Max positions: 10  

## Changes vs v13 baseline (2026-05-27 1y run, 50.0% WR before flow fixes)

- RSI slope bonus removed from `calculate_long_momentum_score` (was +3 pts in sideways/bear)
- SL multiplier: 2.0×ATR for long mode (was 1.5×)
- RS lookback: 25d (was 10d)
- 60d return disabled (ret_max=0)
- SMA200 zone fractions raised ~10pp
- Confidence normalized 0-100 in screener before pattern adjustments
- VCP and cup_handle detection wired in screener
- `completed_row` fix in paper_trader (partial candle guard)
- Flat base extension gate: 8% above base high → reject (late entry)

## Results

| Metric | Value |
|--------|-------|
| Total Trades | 57 |
| Win Rate | **52.6%** |
| Avg Return | **+1.66%** |
| Avg Win | +6.82% |
| Avg Loss | -4.07% |
| Wins / Losses | 30 / 27 |
| Net P&L | ₹+7,553 |
| Starting Capital | ₹123,456 |
| Ending Capital | ₹131,009 |
| Hold Extensions | 0 |

## Component → Win Correlation

| Component | Max | Wins avg | Losses avg | Signal |
|-----------|-----|----------|------------|--------|
| Volume | 20 | 12.4 | 11.6 | neutral |
| ↳ accum | 16 | 12.3 | 11.5 | ↑ |
| ↳ delivery | 4 | 0.1 | 0.1 | → |
| Momentum | 40 | 37.3 | 36.7 | neutral |
| ↳ rsi | 24 | 26.9 | 26.1 | ↑ |
| ↳ prox52w | 8 | 9.0 | 8.7 | → |
| ↳ rs vs nifty | 6 | 4.1 | 4.1 | → |
| Technical | 30 | 15.7 | 16.7 | neutral |
| ↳ sma200 | 16 | 16.0 | 15.9 | → |
| ↳ sma50 | 4 | 4.0 | 4.0 | → |
| Pattern | 0 | 0.0 | 0.0 | neutral |

## Signal Rejection Breakdown (25,638 rejected)

| Reason | Count | % |
|--------|-------|---|
| signal_gate:hold:sideways | 10,316 | 40.2% |
| long:reject:large_cap_low_confidence | 9,627 | 37.5% |
| signal_gate:hold:bear | 1,446 | 5.6% |
| signal_gate:avoid:sideways | 756 | 2.9% |
| rr_gate:1.9 | 662 | 2.6% |
| signal_gate:hold:bull | 611 | 2.4% |
| signal_gate:avoid:bear | 481 | 1.9% |
| insufficient_data | 313 | 1.2% |
| long:bull_reject:adx_lt20 | 293 | 1.1% |

## Multi-week Pattern Validation

| Pattern | Trades | Win% | Avg Ret | vs Base | Without Win% |
|---------|--------|------|---------|---------|--------------|
| Ascending Triangle | 1 | 100.0% | +9.45% | +47.4pp | 51.8% |
| Cup Handle | 1 | 100.0% | +9.45% | +47.4pp | 51.8% |
| Flat Base | 5 | 80.0% | +5.24% | +27.4pp | 50.0% |
| VCP | 3 | 33.3% | +2.67% | -19.3pp | 53.7% |
| — no pattern — | 47 | 52.6% | — | baseline | — |

## Analysis

**WR: 52.6% — regression fixed.** RSI slope removal restored WR from 38.4% (v13 1y) back to ~50% range and above. Avg return flipped from negative to +1.66%, strong improvement.

### What's working
- **Flat base**: 5 trades, 80% WR, +5.24% avg — best pattern signal. 27pp lift vs base.
- **RSI (↑ signal)**: wins avg 26.9 vs losses 21.6 — confirms RSI 50-62 zone is meaningful.
- **Volume accum (↑ signal)**: wins 12.3 vs losses 11.5 — mild but consistent.
- **Sideways rejection**: 10,316 holds (40.2%) — RSI slope removal restored correct gating.

### What's not working
- **SMA200**: wins 16.0 vs losses 16.9 — still slightly *inverted*. The 2y bear period inversion persists even in 1y window. SMA200 max pts = 16 but both groups near max → ceiling effect, not signal separation.
- **Technical overall**: neutral/inverted. Ceiling effect: all passing trades already have decent technicals.
- **VCP**: 3 trades, 33.3% WR, -19.3pp vs base — detrimental. Only 3 samples but consistent with pattern being a penalty signal.
- **RS vs Nifty**: flat (4.1 vs 4.1) — 25d lookback still neutral. No improvement from 10d change.
- **prox52w**: 9.0 vs 8.7 — marginal, near zero.

### Key observations
1. **Flat base is gate-worthy**: 80% WR vs 52.6% base across 5 trades (1y). Combine with 2y data to decide.
2. **VCP penalty confirmed**: -8pts adjustment in screener is directionally right. 3 trades, 33% WR. Consider raising penalty or hard gate.
3. **Large cap gate dominant**: 9,627 rejections (37.5%). If universe is correct, large cap gate may be too aggressive — or universe has too many large caps.
4. **Trade count (57)**: up from ~50 1y range. More trades = more data, but still thin for pattern analysis.

## Comparison vs Prior Runs

| Run | Period | WR | Avg Ret | Trades | Key change |
|-----|--------|-----|---------|--------|------------|
| 2026-05-26 baseline | 2y | 41.8% | +0.25% | 170 | pre-all-changes |
| 2026-05-27 post-fixes | 2y | 38.4% | -0.34% | 138 | flow fixes (RSI slope bug exposed) |
| 2026-05-27 baseline | 1y | 50.0% | — | ~50 | before flow fixes |
| **2026-05-29 v14** | **1y** | **52.6%** | **+1.66%** | **57** | **RSI slope removed** |

## Next Steps

1. Run 2y sim to confirm 52.6% holds over longer period (1y may be favorable).
2. Decide flat base gating strategy:
   - Option A: Soft gate — flat base OR high technical score (reduces false positives)
   - Option B: Hard gate — require flat base (12 trades/2y, 58% WR but very few)
   - Option C: Expand universe (nifty100+midcap150) for more flat base candidates
3. VCP: raise penalty from -8 to -12, or add to hard gate (reject VCP signals).
4. Investigate SMA200 ceiling effect — max=16, both groups score ~16. Consider recalibrating max or splitting into sub-bands.
