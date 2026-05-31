# Sim Run: 2026-05-27 — Swing 2y (INVALID: nifty50 only, cache miss)

## Command
```bash
btst simulate --mode swing --indices nifty50,niftybank,niftyit,niftynext50 --period 2y
```

## ⚠ Data Quality Warning
NSE API failed for niftybank, niftyit, niftynext50. Cache expired. Only nifty50 hardcoded
fallback used → 50 symbols instead of 109. Results NOT comparable to 1y 4-index run.
**Do NOT use for weight decisions.** Nifty50 large caps trend weakly (low ADX) — structurally
fewer swing opportunities. Repeat with fresh NSE cache.

## Config
- Period: 2024-05-27 → 2026-05-26 (495 days)
- SWING_ADX_FLOOR: 20 | Min confidence: 80 | Holding: 10d | Symbols: 50 (nifty50 only)

## Results (nifty50 only — unreliable)

| Metric | Value |
|--------|-------|
| Trades | 23 |
| Win rate | 30.4% |
| Avg win | +4.94% |
| Avg loss | -4.18% |
| Net P&L | ₹-3,152 |

## Component → Win Correlation

| Component | Max | Wins avg | Losses avg | Diff | Signal |
|-----------|-----|----------|------------|------|--------|
| Volume | 35 | 12.3 | 11.1 | +1.2 | ↑ |
| Momentum | 25 | 19.6 | 20.1 | -0.5 | → neutral |
| ↳ rs | 5 | 3.9 | 5.2 | **-1.3** | ↓ inverted |
| Technical | 28 | 37.0 | 35.4 | +1.6 | ↑ |
| ↳ rsi | 14 | 15.7 | 13.5 | **+2.2** | ↑ positive |
| ↳ macd | 10 | 7.7 | 10.0 | **-2.3** | ↓ inverted |
| ↳ bb | 9 | 14.9 | 11.9 | **+3.0** | ↑ positive |
| ↳ sr | 8 | 1.1 | 2.0 | **-0.9** | ↓ slightly inverted |

## Signal Rejection Breakdown

| Reason | Count | % |
|--------|-------|---|
| swing:reject:adx_below_floor | 9,362 | 38.1% |
| signal_gate:hold:sideways | 7,211 | 29.4% |
| signal_gate:hold:bear | 4,041 | 16.5% |

## Partial Observations (treat cautiously — nifty50 only, 23 trades)

| Signal | 1y 4-index | 2y nifty50 | Consistent? |
|--------|-----------|------------|-------------|
| RSI | +2.2 | +2.2 | ✓ yes |
| BB | +4.1 | +3.0 | ✓ yes |
| RS | +3.7 | -1.3 | ✗ no |
| SR | +3.2 | -0.9 | ✗ no |
| MACD | -0.5 | -2.3 | ✓ (both negative) |

RSI and BB consistent across both runs. RS and SR inconsistent — don't tune on this.

## Next Steps
- Refresh NSE index cache: `btst scan --mode swing` or wait for API to recover
- Rerun `btst simulate --mode swing --indices nifty50,niftybank,niftyit,niftynext50 --period 2y`
- Only then compare SR and RS signals properly
