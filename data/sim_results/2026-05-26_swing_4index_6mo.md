# Sim Run: 2026-05-26 — Swing 4-index 6mo (ADX floor=20)

## Command
```bash
btst simulate --mode swing --indices nifty50,niftybank,niftyit,niftynext50 --period 6mo
```

## Config
- Period: 2025-11-25 → 2026-05-25 (122 days, bear/sideways dominated)
- SWING_ADX_FLOOR: 20
- Min confidence: 80 | Holding: 10d | Max positions: 10 | Symbols: 109

## Results

| Metric | Value |
|--------|-------|
| Trades | 13 |
| Win rate | **76.9%** |
| Avg return | +2.52% |
| Avg win | +4.23% |
| Avg loss | -3.20% |
| Net P&L | ₹+2,406 |
| EV per trade | +2.51% (0.769×4.23% − 0.231×3.20%) |

## Component → Win Correlation

| Component | Max | Wins avg | Losses avg | Diff | Signal |
|-----------|-----|----------|------------|------|--------|
| Volume | 35 | 14.9 | 10.0 | **+4.9** | ↑ strongest predictor |
| Momentum | 25 | 21.3 | 22.7 | -1.4 | ↓ slightly inverted |
| ↳ price (atr_pts) | 22 | 3.2 | 4.0 | -0.8 | ↓ |
| ↳ breakout (trend5d) | 7 | 7.8 | 8.0 | -0.2 | → |
| Technical | 28 | 31.1 | 29.3 | **+1.8** | ↑ positive |
| ↳ rsi | 14 | **9.2** | **4.7** | **+4.5** | ↑ strongest sub-component |
| ↳ macd | 10 | 10.9 | 10.7 | +0.2 | → |
| ↳ bb | 9 | 11.3 | 14.0 | -2.7 | ↓ inverted |
| Pattern | 12 | 11.8 | 14.0 | -2.2 | ↓ inverted (noise — 13 trades) |

## Signal Rejection Breakdown

| Reason | Count | % |
|--------|-------|---|
| insufficient_data | 3,328 | 25.2% |
| swing:reject:adx_below_floor | 2,383 | 18.0% |
| signal_gate:hold:bear | 2,287 | 17.3% |
| signal_gate:hold:unknown | 1,835 | 13.9% |
| signal_gate:hold:sideways | 1,679 | 12.7% |
| signal_gate:hold:bull | 395 | 3.0% |
| rr_gate:1.3 | 216 | 1.6% |

## Key Findings

1. **76.9% WR in bear/sideways period** — high quality filter working; regime gates selecting only strong setups
2. **Volume is primary win predictor** (+4.9 diff) — consistent with prior swing sim (2026-05-01: volume only predictive component)
3. **RSI is strongest sub-component** (+4.5 diff, 9.2 vs 4.7) — RSI above key level separates wins from losses sharply
4. **BB inverted** — stocks near upper BB (overbought) lose more on 10d hold; avoid high BB entries
5. **ADX floor=20 appropriate** — 18% blocked is reasonable; regime gates now primary filter (43.9%)
6. **insufficient_data 25.2%** — 6mo window too short for some symbols; 1y period would fix this

## vs Prior Good Swing Run (2026-05-01, 5 indices, 1y, 154 trades)
- WR: 76.9% vs 55.2% — much higher (but small sample, bear period selects only strongest setups)
- Volume as predictor: confirmed ↑ in both runs
- Sample too small (13 trades) for weight restructuring decisions

## Next Steps
- Run 1y with 4-5 indices to get 30-50 trades for reliable component analysis
- BB inversion suggests: consider capping BB score for near-upper-band entries
- RSI strong → consider increasing RSI weight within swing technical scoring
