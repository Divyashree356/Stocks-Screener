# Sim Run: 2026-05-26 — Swing ADX floor 25→20, nifty50 1y

## Command
```bash
btst simulate --mode swing --indices nifty50 --period 1y
```

## Config
- Period: 2025-05-26 → 2026-05-25 (249 days)
- SWING_ADX_FLOOR: 20 (was 25)
- Min confidence: 80 | Holding: 10d | Max positions: 10

## Results
- Trades: 1 (still broken)
- Rejection aggregation fixed — clean table now

## Rejection Breakdown

| Reason | Count | % |
|--------|-------|---|
| swing:reject:adx_below_floor | 3,530 | 28.4% |
| signal_gate:hold:sideways | 3,182 | 25.6% |
| signal_gate:hold:bear | 1,916 | 15.4% |
| insufficient_data | 1,599 | 12.9% |
| signal_gate:hold:unknown | 811 | 6.5% |
| rr_gate:1.3 | 483 | 3.9% |
| signal_gate:hold:bull | 379 | 3.0% |

## Root Cause: Not ADX anymore

ADX floor is now 3rd biggest blocker (28.4%), behind regime gates.
Regime gates (sideways 25.6% + bear 15.4% + unknown 6.5% + bull 3%) = **50.5% of rejects**.

`signal_gate:hold:bull` = 379 — these cleared ADX AND were in bull regime but confidence < 80.
These are the closest-to-qualifying candidates.

**The period (May 2025 – May 2026) was predominantly sideways/bear.** Regime gates are
working correctly — shouldn't enter swing in bear markets. No ADX tweak fixes this.

## Comparison: Prior good swing sim (2026-05-01)
- Command: nifty50 + niftybank + niftyit + niftynext50 + niftymidcap150 | 1y | 154 trades
- Multi-index + midcaps = more stocks trending at ADX>20 at any time
- nifty50 alone in bear year = structurally too few opportunities

## Conclusion
ADX floor=20 is correctly set. The problem is index + period:
- nifty50 large caps trend weakly (low ADX) in sideways/bear
- 1y nifty50 alone is insufficient for swing validation
- Need multi-index run to validate swing mode properly
