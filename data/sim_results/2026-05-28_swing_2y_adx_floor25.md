# Sim Run: 2026-05-28 — Swing 2y ADX floor=25 test

## Command
```bash
SWING_ADX_FLOOR=25 btst simulate --mode swing --indices nifty50,niftybank,niftyit,niftynext50 --period 2y
```

## Config vs Baseline
- SWING_ADX_FLOOR: 20 → **25**
- All other config: identical to 2026-05-27 baseline

## Results vs Baseline

| Metric | ADX=20 Baseline | ADX=25 | Delta |
|--------|-----------------|--------|-------|
| Trades | 105 | **61** | −44 |
| Win Rate | 41.9% | **37.7%** | **−4.2pp** |
| Avg Win | +4.96% | +4.98% | +0.02pp |
| Avg Loss | −4.18% | −4.23% | −0.05pp |
| Avg Return | −0.35% | **−0.76%** | −0.41pp |
| Net P&L | ₹−3,828 | **₹−4,189** | −₹361 |

## Component → Win Correlation

| Component | Max | Wins avg | Losses avg | Diff | Signal |
|-----------|-----|----------|------------|------|--------|
| Volume | 35 | 10.0 | 11.1 | **−1.1** | ↓ inverted |
| Momentum | 25 | 20.8 | 20.7 | +0.1 | → neutral |
| ↳ price | 22 | 2.7 | 3.0 | −0.3 | → |
| ↳ breakout | 7 | 7.9 | 7.7 | +0.2 | → |
| ↳ rs | 5 | 5.7 | 5.7 | 0 | → |
| Technical | 28 | 33.3 | 33.7 | −0.4 | → neutral |
| ↳ rsi | 14 | 10.0 | 10.2 | −0.2 | → (was −2.1 at ADX=20) |
| ↳ macd | 10 | 8.7 | 9.7 | **−1.0** | ↓ inverted |
| ↳ sma200 slope ("bb") | 9 | 13.5 | 12.2 | **+1.3** | ↑ consistent |
| ↳ sr | 8 | 2.6 | 2.7 | −0.1 | → |
| Pattern | 12 | 11.7 | 12.2 | −0.5 | → neutral |

## Signal Rejection Breakdown

| Reason | Count | % of Rejected |
|--------|-------|---------------|
| swing:reject:adx_below_floor | 31,491 | **59.0%** (was 38.4%) |
| signal_gate:hold:sideways | 9,844 | 18.4% |
| signal_gate:hold:bear | 5,661 | 10.6% |
| insufficient_data | 2,058 | 3.9% |
| rr_gate:1.3 | 1,297 | 2.4% |

## Verdict

**Hypothesis REJECTED.** ADX=25 strictly worse on all metrics.

- Fewer trades (61 vs 105) AND lower WR (37.7% vs 41.9%)
- High-ADX stocks are not better setups in 2024-2026 cycle
- ADX floor now blocks 59% of signals — too aggressive
- Revert to ADX_FLOOR=20

## Stable Signal

SMA200 slope ("bb"): +1.3 diff here, +1.5 in ADX=20 baseline — consistent across both runs.
