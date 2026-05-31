# Sim Run: 2026-05-26 — Swing ADX floor 30→25, nifty50 1y

## Command
```bash
btst simulate --mode swing --indices nifty50 --period 1y
```

## Config
- Period: 2025-05-26 → 2026-05-25 (249 days)
- SWING_ADX_FLOOR: 25 (was 30)
- Min confidence: 80 | Holding: 10d | Max positions: 10

## Results

| Metric | Value |
|--------|-------|
| Trades | **1** |
| Win rate | 0.0% |
| Net P&L | ₹-376 |

## Root Cause: Still broken

ADX floor=25 is still blocking almost everything. Rejections show ADX values from 8–25 being
blocked at extremely high rates. nifty50 large caps in May 2025–May 2026 (sideways/bear market)
had ADX typically in the 15–25 range — almost none exceeded 25.

### ADX distribution during this period (inferred from rejection labels)
- Most rejected ADX values: 16–25 (majority of rejections)
- Very few stocks had ADX ≥ 25 during this period
- Only 1 stock made it through all gates

### Regime breakdown (of non-ADX rejections)
| Reason | Count | % |
|--------|-------|---|
| signal_gate:hold:sideways | 2,086 | 16.8% |
| signal_gate:hold:bear | 1,335 | 10.7% |
| signal_gate:hold:unknown | 652 | 5.2% |
| signal_gate:hold:bull | 268 | 2.2% |

## Key Finding

**ADX floor is the dominant blocker, not regime gates.** The 2025–2026 period was a
range-bound market where nifty50 large caps rarely exceeded ADX=25. Floor=25 → nearly
zero trades. Even with floor=30→25, same outcome.

### Reference: Backtest data ADX WR buckets (from backtest_signals, pre-gate era)
| ADX | Trades | WR |
|-----|--------|-----|
| 20–25 | 1,055 | 44.3% |
| 25–30 | 768 | 56.4% ← best |
| 30–35 | 410 | 41.5% |
| 35+ | 469 | 57.8% |

Floor=25 should allow ADX 25–30 (56.4% WR bucket), but this period had almost no stocks
there. Floor=30 was allowing only ADX 30+ (41.5% + 57.8% buckets) — but those barely exist
during sideways markets either.

## Next Step
Lower SWING_ADX_FLOOR: 25 → 20. Opens ADX 20–25 bucket (44.3% WR). Internal scoring in
scoring_swing.py already penalizes ADX 20–25 (graduated score reduction), so low-ADX stocks
score lower and need stronger other components to reach MIN_CONFIDENCE=80.

## Display Bug Noted
Rejection table shows 150+ separate `swing:reject:adx_below_floor:<value>` entries
(one per unique ADX value). Should be aggregated into single `swing:reject:adx_below_floor`
count for readability.
