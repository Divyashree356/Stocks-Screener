# Sim Run: 2026-05-25 — SL floor tier-aware change validation

## Change being validated
- Added `SL_FLOOR_MID_TIER=3.5%` and `SL_FLOOR_LONG_TIER=4.0%` in `config.py`
- `signals.py` SL floor now scales with holding tier instead of fixed `daily_ATR × 1.0`
- Derived from backtest DB: 100% SL hit rate at 2.5% for 20-25d large cap holds

---

## Long Mode Sim (2y, nifty50, 25d hold)

```
btst simulate --mode long --index nifty50 --period 2y
```

| Metric | Value |
|--------|-------|
| Total trades | 9 |
| Win rate | 33.3% |
| Avg win | +5.46% |
| Avg loss | -4.16% |
| Net P&L | ₹-667 |

### Signal Rejection Breakdown (top reasons)
| Reason | Count | % |
|--------|-------|---|
| long:reject:large_cap_low_confidence | 17,261 | 69.9% |
| long:reject:midcap_no_flat_base | 5,432 | 22.0% |
| signal_gate:hold:sideways | 1,146 | 4.6% |

### Problems
1. **Sample size: 9 trades in 2 years is too small to validate anything** — need 30+ for statistical confidence
2. **Root cause: large_cap_low_confidence gate blocking 70% of all candidates** — this is the existing 80-confidence threshold gate for large caps. Mid cap flat_base gate blocks another 22%. Almost nothing gets through.
3. Avg loss -4.16% with 4% SL floor — some trades still hitting SL right at the floor. Floor may need slight widening or sample is just too small.

### Verdict
**Inconclusive** — not enough trades. Need either wider universe (niftybank, niftynext50) or relaxed large_cap gate to generate meaningful sample.

---

## Swing Mode Sim (1y, nifty50, 10d hold)

```
btst simulate --mode swing --index nifty50 --period 1y
```

| Metric | Value |
|--------|-------|
| Total trades | 1 |
| Win rate | 0.0% |
| Avg loss | -4.27% |

### Problem
**ADX floor=30 is blocking almost everything** — rejection breakdown is dominated by `swing:reject:adx_below_floor` at hundreds of individual ADX values. Huge number of rejections in the 10-30 ADX band. Only 1 trade in 1 year on nifty50.

ADX of 30 may be too strict for the current (2025-26) choppy market regime.

### Verdict
**Inconclusive** — 1 trade sample. ADX floor investigation needed separately.

---

## Key Findings

1. Long mode needs wider signal universe to validate SL floor change — run with `--indices nifty50,niftybank,niftynext50`
2. Swing ADX floor=30 too aggressive — investigate lowering to 25 or making regime-aware
3. Large cap long gate (confidence 80 threshold) blocking 70% of candidates — reconsider gate level
