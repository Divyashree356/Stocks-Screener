# Sim Run: 2026-05-26 — Swing 1y 4-index (ADX floor=20, warmup fix)

## Command
```bash
btst simulate --mode swing --indices nifty50,niftybank,niftyit,niftynext50 --period 1y
```

## Config
- Period: 2025-05-26 → 2026-05-25 (247 trading days)
- SWING_ADX_FLOOR: 20
- Min confidence: 80 | Holding: 10d | Max positions: 10 | Symbols: 109

## Results

| Metric | Value |
|--------|-------|
| Trades | 14 |
| Win rate | **57.1%** |
| Avg return | +0.80% |
| Avg win | +4.38% |
| Avg loss | -3.98% |
| Net P&L | ₹+733 |
| EV per trade | +0.80% (0.571×4.38% − 0.429×3.98%) |

## Component → Win Correlation

| Component | Max | Wins avg | Losses avg | Diff | Signal |
|-----------|-----|----------|------------|------|--------|
| Volume | 35 | 15.1 | 13.3 | **+1.8** | ↑ positive |
| Momentum | 25 | 22.1 | 18.0 | **+4.1** | ↑ strongest |
| ↳ price (atr_pts) | 22 | 3.9 | 2.8 | **+1.1** | ↑ |
| ↳ breakout (trend5d) | 7 | 8.0 | 8.0 | 0 | → |
| ↳ rs | 5 | 6.0 | 2.3 | **+3.7** | ↑ strong |
| ↳ rs delta | 2 | 5.0 | 5.0 | 0 | → |
| Technical | 28 | 32.6 | 32.5 | +0.1 | → neutral |
| ↳ rsi | 14 | 6.0 | 12.7 | **-6.7** | ↓ INVERTED |
| ↳ macd | 10 | 10.0 | 10.5 | -0.5 | → |
| ↳ bb | 9 | 12.1 | 8.0 | **+4.1** | ↑ positive |
| ↳ sr | 8 | 4.5 | 1.3 | **+3.2** | ↑ strong |
| Pattern | 12 | 11.1 | 12.2 | -1.1 | ↓ slight noise |

## Signal Rejection Breakdown

| Reason | Count | % |
|--------|-------|---|
| swing:reject:adx_below_floor | 10,045 | 37.5% |
| signal_gate:hold:sideways | 9,956 | 37.1% |
| signal_gate:hold:bear | 3,049 | 11.4% |
| rr_gate:1.3 | 940 | 3.5% |
| signal_gate:avoid:sideways | 745 | 2.8% |
| signal_gate:hold:bull | 730 | 2.7% |
| insufficient_data | 665 | 2.5% |
| signal_gate:avoid:bear | 600 | 2.2% |

## Key Findings

1. **57.1% WR over full year** — first reliable 1y swing baseline post ADX/warmup fixes
2. **Momentum is primary predictor** (+4.1 total; RS sub-component +3.7) — stocks with relative strength outperforming Nifty win more
3. **RSI INVERTED (-6.7)** — wins have lower RSI (6.0) than losses (12.7) — contradicts 6mo run (RSI was +4.5 positive in bear/sideways period). RSI signal is period-dependent, unreliable in swing
4. **BB flipped vs 6mo run** — 1y: BB positive (+4.1); 6mo: BB inverted (-2.7). Period matters; BB not stable signal
5. **SR strongly positive (+3.2)** — support/resistance score separates wins from losses cleanly
6. **ADX floor=20 still largest single blocker** (37.5%) — regime gates (sideways+bear=48.5%) dominate total rejections
7. **14 trades still small sample** — need 3-4 indices × 2y for 50+ trades

## vs Prior Swing Runs

| Run | Trades | WR | Volume | RSI | BB |
|-----|--------|----|--------|-----|-----|
| 6mo bear (2026-05-26) | 13 | 76.9% | +4.9 | **+4.5** | -2.7 |
| **1y this run** | **14** | **57.1%** | +1.8 | **-6.7** | +4.1 |
| 1y 5-index (2026-05-01) | 154 | 55.2% | ↑ predictor | — | — |

RSI and BB signal directions flip between periods → unreliable sub-signals for swing.

## Stable Signals Across Runs

- Volume: positive in all runs
- Momentum/RS: positive in all runs
- RSI: **unstable** — do NOT increase RSI weight
- BB: **unstable** — do NOT change BB weight

## Next Steps
- Run 2y 4-index swing to get 30-50 trades for stable component analysis
- SR sub-component consistently strong — consider increasing weight
- RSI instability means previous suggestion (raise RSI weight from 6mo run) should be dropped
