# Sim Run: 2026-05-28 — Swing 6mo v5 (RSI reduced + SMA200 slope raised)

## Command
```bash
btst simulate --mode swing --indices nifty50,niftybank,niftyit,niftynext50 --period 6mo
```

## Config (SCORING_VERSION=5)
- RSI sub-weight: 0.45 → 0.15 (inverted signal, reduced to noise floor)
- SMA200 slope sub-weight: 0.20 → 0.45 (only reliable signal, raised)
- Period: 2025-11-27 → 2026-05-27 (recent 6mo)

## Results

| Metric | Value |
|--------|-------|
| Trades | **7** (small sample — unreliable) |
| Win Rate | **71.4%** |
| Avg Win | +4.06% |
| Avg Loss | −4.61% |
| Avg Return | +1.58% |
| Net P&L | ₹+757 |

## Component Correlation

| Component | Wins avg | Losses avg | Diff | Signal |
|-----------|----------|------------|------|--------|
| Volume | 14.0 | 8.5 | **+5.5** | ↑ |
| Technical | 24.8 | 23.5 | +1.3 | ↑ |
| ↳ rsi | −0.6 | −1.5 | **+0.9** | ↑ fixed (was −2.1) |
| ↳ sma200 slope | 15.2 | 14.0 | +1.2 | ↑ consistent |
| Momentum | 24.6 | 25.0 | −0.4 | → neutral |
| Pattern | 12.4 | 13.5 | −1.1 | ↓ |

## Key Observations

1. RSI inversion fixed — now slightly positive (+0.9). Weight reduction worked directionally.
2. SMA200 slope consistent positive across all v3/v4/v5 runs.
3. Volume strongly positive (+5.5) in this period.
4. **7 trades = statistically unreliable. Need 2y run to validate.**

## Verdict

Positive directional signal. Run 2y sim before drawing conclusions.
WR 71.4% noted but NOT a valid benchmark at n=7.
