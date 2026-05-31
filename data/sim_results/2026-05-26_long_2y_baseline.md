# Sim Run: 2026-05-26 — Long mode 2y baseline (nifty50 + niftybank + niftynext50)

## Command
```bash
btst simulate --mode long --indices nifty50,niftybank,niftynext50 --period 2y
```

## Config
- Period: 2024-05-25 → 2026-05-24 (495 days)
- Symbols: 105 (nifty50 + niftybank + niftynext50)
- Holding: 25d | Min confidence: 60 | Max positions: 10
- Capital: ₹123,456
- SL floor long tier: 4.0% | SL floor mid tier: 3.5%
- LONG_MIN_CONFIDENCE_LARGE_CAP: 80
- LONG_FLAT_BASE_BONUS: +8 pts

## Results

| Metric | Value |
|--------|-------|
| Trades | 154 |
| Win rate | 40.3% |
| Avg return | +0.03% |
| Avg win | +6.96% |
| Avg loss | -4.64% |
| Net P&L | ₹+3,325 |
| EV per trade | +0.04% (≈ breakeven) |

EV calc: 0.403 × 6.96% − 0.597 × 4.64% = 2.81% − 2.77% = +0.04%

## Component → Win Correlation

| Component | Max | Wins avg | Losses avg | Signal |
|-----------|-----|----------|------------|--------|
| Volume | 35 | 11.2 | 11.3 | → neutral |
| ↳ accum | 10 | 11.2 | 11.3 | → |
| Momentum | 25 | 35.5 | 35.9 | → neutral |
| ↳ price (RSI pts) | 22 | 13.5 | 13.8 | ↓ inverted |
| ↳ breakout (ret60d pts) | 7 | 13.4 | 13.8 | ↓ inverted |
| ↳ rs (prox52w pts) | 5 | 6.2 | 5.8 | ↑ slight positive |
| ↳ cb (RS vs Nifty pts) | 3 | 3.0 | 3.1 | → |
| Technical | 28 | 14.6 | 14.0 | → neutral |
| ↳ rsi (SMA200 zone pts) | 14 | **14.1** | **13.3** | ↑ predictive |
| ↳ macd (SMA50 zone pts) | 10 | 3.9 | 3.7 | → |

Note: component labels in sim output are misleading. Actual mapping:
- "price" → RSI pts in LongMomentumBreakdown (rsi_pts)
- "breakout" → 60d return pts (ret60d_pts)
- "rs" → 52w proximity pts (prox52w_pts)
- "cb" → RS vs Nifty pts (rs_pts)
- "rsi" in technical → SMA200 zone score (sma200_pts)
- "macd" in technical → SMA50 zone score (sma50_pts)

## Signal Rejection Breakdown

| Reason | Count | % |
|--------|-------|---|
| long:reject:large_cap_low_confidence | 19,744 | 38.5% |
| signal_gate:hold:sideways | 18,786 | 36.7% |
| signal_gate:hold:bear | 4,539 | 8.9% |
| insufficient_data | 2,066 | 4.0% |
| signal_gate:avoid:sideways | 1,829 | 3.6% |
| long:bull_reject:adx_lt20 | 564 | 1.1% |
| long:bull_reject:tech_zero_other | 422 | 0.8% |

## Pattern Validation

| Pattern | Trades | Win% | Avg Ret | vs Base |
|---------|--------|------|---------|---------|
| Flat Base | 35 | 42.9% | +0.92% | +2.6pp |
| VCP | 5 | 40.0% | -0.52% | -0.3pp |
| Ascending Triangle | 3 | 33.3% | -0.03% | -6.9pp |
| No pattern | 111 | 40.3% | — | baseline |

## Key Findings

### Confirmed (consistent across 6mo + 2y runs)
1. **RSI (SMA200 zone) is the only predictive signal**: 14.1 wins vs 13.3 losses — consistent across both runs
2. **Flat base adds +2.6pp WR lift** (was +1.2pp in 6mo — sample is now more reliable)
3. **Large cap gate blocks 38.5%** — zero large cap long trades; threshold 80 is too high

### Momentum inversion confirmed
- `price` (rsi_pts): 13.5 wins vs 13.8 losses → stocks with higher RSI underperform
- `breakout` (ret60d_pts): 13.4 wins vs 13.8 losses → stocks that ran harder in last 60d underperform
- **Root cause**: Long momentum scoring measures "recent extension", not "trend quality". On a 25d hold, extended stocks mean-revert. The RSI component in momentum is detecting "overbought" and awarding points for it — backwards.

### Period composition
- 2024-2026 includes bull (Jun–Sep 2024) + heavy sideways/bear (Oct 2024–May 2026)
- Sideways (36.7%) + bear (8.9%) = 45.6% of rejections from regime gates
- True bull market performance not yet isolated

## Issues to Fix

1. **Momentum scoring inversion**: `rsi_pts` in LongMomentumBreakdown awards high RSI (65-70) but these lose more often. Consider: penalize RSI > 65 (overbought for 25d hold) instead of rewarding it.
2. **Large cap gate too tight**: LONG_MIN_CONFIDENCE_LARGE_CAP=80 blocks 38.5%. Lower to 75 and measure.
3. **60d return scoring**: Stocks up +40% in 60d → overbought for 25d hold. Consider inverting or capping.

## Next Steps
1. Investigate large cap confidence gate — lower 80 → 75, re-run 2y sim
2. Fix momentum scoring: RSI >65 should penalize (overbought), not reward
3. After momentum fix, run 2y sim again to see if WR rises above 45%
4. Isolate pure bull period (Jun–Sep 2024) for clean signal quality test
