# Sim Run: 2026-05-01 — swing + re-entry after SL

## Config (run_sim.sh)

```
MAX_CAPITAL_PER_TRADE_PCT=8
MIN_CONFIDENCE_SWING=80
MAX_TARGET_LARGE_CAP=7.0
MAX_TARGET_MIDSMALL_CAP=10.0

--indices nifty50,niftybank,niftyit,niftynext50,niftymidcap150
--period 1y  (2025-05-01 → 2026-04-30)
--capital 500000
--max-positions 15
--mode swing
--holding-days 15
--min-confidence 65  (base for bear/sideways; bull uses MIN_CONFIDENCE_SWING=80)
--sideways-adj 10
--bear-adj 12
--sl-grace-days 7
--skip-bootstrap
```

## Results

| Metric | Value |
|--------|-------|
| Total trades | 154 |
| Win / Loss | 85 / 69 |
| Win rate | **55.2%** |
| Avg return | +1.77% |
| Avg win | +5.18% |
| Avg loss | -2.43% |
| Net P&L | ₹+97,659 |
| Starting capital | ₹500,000 |
| Ending capital | ₹597,659 |
| Hold extensions | 0 |
| Avg position size | ₹37,510 |

## Component → Win Correlation

| Component | Max | Wins avg | Losses avg | Signal |
|-----------|-----|----------|------------|--------|
| Volume | 35 | 14.1 | 12.9 | ↑ winners score higher |
| Momentum | 25 | 22.8 | 22.9 | → neutral |
| Technical | 28 | 29.1 | 30.1 | → neutral (slight inversion) |
| Pattern | 12 | 11.7 | 11.9 | → neutral |

**Key finding**: Volume is the only predictive component. Momentum/Technical/Pattern (65% of weight) show zero correlation with outcomes. Technical is slightly inverted — high technical score may mean price already extended.

## Signal Rejection Breakdown (60,649 rejected)

| Reason | Count | % |
|--------|-------|---|
| signal_gate:hold:sideways | 26,333 | 43.4% |
| signal_gate:hold:bear | 11,471 | 18.9% |
| insufficient_data | 8,733 | 14.4% |
| signal_gate:hold:unknown | 4,180 | 6.9% |
| signal_gate:hold:bull | 3,272 | 5.4% |
| signal_gate:avoid:bear | 2,452 | 4.0% |
| signal_gate:avoid:sideways | 2,221 | 3.7% |
| capital_cap | 1,097 | 1.8% |

43% of rejections from sideways regime — filter is conservative.

## Changes active in this run vs prior

- Re-entry after SL: 5d cooldown added (`_recently_stopped` in `PaperTrader`)
- `MIN_CONFIDENCE_SWING=80` (was 70 in earlier runs)
- `SL_GRACE_DAYS=7` (sim-confirmed in prior run)
- `MAX_CAPITAL_PER_TRADE_PCT=8`

## Next hypothesis to test

- Rebalance weights toward Volume (try 50/15/20/15 vol/momentum/technical/pattern)
- Current weights (35/25/28/12) give 65% weight to components with zero outcome correlation
