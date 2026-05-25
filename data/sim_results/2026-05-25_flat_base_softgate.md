# Sim Run: 2026-05-25 — Flat base hard gate → score bonus (+8 pts)

## Change
- Removed `midcap_no_flat_base` hard gate from screener.py + paper_trader.py
- Added `LONG_FLAT_BASE_BONUS = 8` confidence bonus when flat base detected
- Mid caps now scored normally; flat base stocks get +8 pts

## Before (hard gate)
| Metric | Value |
|--------|-------|
| Trades | 6 |
| Win rate | 50.0% |
| Avg return | +1.89% |
| Avg win | +8.76% |
| Avg loss | -4.99% |
| Net P&L | ₹+1,022 |

## After (soft gate / bonus)
```
btst simulate --mode long --indices nifty50,niftybank,niftynext50 --period 6mo
```

| Metric | Value |
|--------|-------|
| Trades | 37 |
| Win rate | 43.2% |
| Avg return | +0.69% |
| Avg win | +7.25% |
| Avg loss | -4.31% |
| Net P&L | ₹+3,205 |

### Component → Win Correlation
| Component | Max | Wins avg | Losses avg | Signal |
|-----------|-----|----------|------------|--------|
| Volume | 35 | 10.9 | 10.7 | → neutral |
| Momentum | 25 | 36.2 | 35.6 | → neutral |
| Technical | 28 | 16.5 | 15.1 | ↑ winners score higher |
| ↳ RSI | 14 | 15.0 | 13.6 | ↑ predictive |

### Signal Rejection Breakdown (top reasons)
| Reason | Count | % |
|--------|-------|---|
| long:reject:large_cap_low_confidence | 5,168 | 41.2% |
| signal_gate:hold:sideways | 4,647 | 37.0% |
| signal_gate:hold:bear | 1,431 | 11.4% |

### Pattern Validation
| Pattern | Trades | Win% | vs Base |
|---------|--------|------|---------|
| Flat Base | 9 | 44.4% | +1.2pp |
| No pattern | 25 | 43.2% | baseline |

## Analysis

### Positives
- 37 trades vs 6 — sample now statistically meaningful
- Net P&L improved (₹+3,205 vs ₹+1,022)
- Positive EV: 0.432 × 7.25% − 0.568 × 4.31% = +0.68% per trade
- Technical NOW positively correlated (was inverted before gate change)
- `midcap_no_flat_base` rejection gone entirely ✓

### Issues
1. **Flat base +8 bonus not differentiating**: 44.4% vs 43.2% baseline = only +1.2pp. Too small to justify as signal.
2. **Large cap gate still dominant**: 41% of rejections = large caps with confidence < 80. 37 trades came entirely from mid caps.
3. **Regime gates dominate**: sideways 37% + bear 11% = 48% of rejects. The 6mo period (Nov 2025–May 2026) was heavily sideways/bear.

## Key Findings

1. Flat base (+8) adds negligible differentiation — the pattern alone isn't enough signal at this timeframe
2. RSI is the strongest predictor for long mode (15.0 wins vs 13.6 losses)
3. Large cap long mode still producing zero trades (blocked at 80 confidence gate)
4. 6mo period is too bear/sideways-heavy to evaluate long mode fairly — need bull market period

## Next Steps
- Try 2y period to include bull market portion (2024 was strong bull)
- Investigate large cap confidence gate (80 threshold blocking 41%) — consider lowering to 75
- RSI predictive → consider increasing RSI weight in long technical scoring
