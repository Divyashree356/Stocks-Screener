# Sim Run: 2026-05-27 — Swing 2y 4-index baseline (first valid large-sample run)

## Command
```bash
btst simulate --mode swing --indices nifty50,niftybank,niftyit,niftynext50 --period 2y
```

## Config
- Period: 2024-05-27 → 2026-05-26 (495 days, bull→bear→sideways cycle)
- SWING_ADX_FLOOR: 20 | Min confidence: 80 | Holding: 10d | Symbols: 109

## Results

| Metric | Value |
|--------|-------|
| Trades | 105 |
| Win rate | **41.9%** |
| Avg win | +4.96% |
| Avg loss | -4.18% |
| Avg return | -0.35% |
| Net P&L | ₹-3,828 |
| EV per trade | -0.35% (0.419×4.96% − 0.581×4.18% = 2.08% − 2.43%) |

**Negative EV.** Avg win exceeds avg loss, but WR too low to overcome.

## Component → Win Correlation

| Component | Max | Wins avg | Losses avg | Diff | Signal |
|-----------|-----|----------|------------|------|--------|
| Volume | 35 | 10.6 | 11.2 | -0.6 | → neutral |
| Momentum | 25 | 20.5 | 20.3 | +0.2 | → neutral |
| ↳ price (atr_pts) | 22 | 2.5 | 3.0 | -0.5 | → |
| ↳ breakout (trend5d) | 7 | 7.8 | 7.8 | 0 | → |
| ↳ rs | 5 | 5.6 | 5.3 | +0.3 | → |
| Technical | 28 | 33.9 | 34.2 | -0.3 | → neutral |
| ↳ rsi | 14 | 9.5 | 11.6 | **-2.1** | ↓ inverted |
| ↳ macd | 10 | 9.6 | 9.9 | -0.3 | → |
| ↳ bb | 9 | 13.5 | 12.0 | **+1.5** | ↑ only positive signal |
| ↳ sr | 8 | 2.1 | 2.3 | -0.2 | → |
| Pattern | 12 | 11.6 | 11.9 | -0.3 | → neutral |

## Signal Rejection Breakdown

| Reason | Count | % |
|--------|-------|---|
| swing:reject:adx_below_floor | 20,446 | 38.4% |
| signal_gate:hold:sideways | 15,782 | 29.7% |
| signal_gate:hold:bear | 8,169 | 15.4% |
| rr_gate:1.3 | 2,153 | 4.0% |
| insufficient_data | 2,065 | 3.9% |

Regime gates total: 51.2% — 2024-2026 was harsh cycle.

## Key Findings

1. **Negative EV at min_confidence=80** — 80 threshold not strict enough; admits too many borderline setups that lose
2. **All components near-neutral** — scoring not discriminating between winners and losers at 80+ confidence level. Model gives high scores to stocks that then flip
3. **RSI inverted (-2.1)** — consistent with 1y run (-6.7). Higher RSI at entry → worse swing outcome. Do NOT increase RSI weight
4. **BB only positive signal (+1.5)** — consistent across 1y and 2y runs. Near-upper-band entries tend to win (opposite of initial 6mo finding)
5. **ADX floor=20 still biggest gate (38.4%)** — not changed
6. **105 trades — first statistically reliable swing baseline**

## Cross-run Signal Stability

| Signal | 6mo bear | 1y 4idx | 2y nifty50 | 2y 4idx (this) | Stable? |
|--------|----------|---------|------------|----------------|---------|
| RSI | +4.5 | -6.7 | +2.2 | **-2.1** | ✗ unstable (3/4 negative) |
| BB | -2.7 | +4.1 | +3.0 | **+1.5** | ~mostly positive (3/4) |
| Volume | +4.9 | +1.8 | +1.2 | **-0.6** | ✗ unstable |
| Momentum/RS | — | +3.7 | -1.3 | **+0.3** | ✗ unstable |

No single component reliable across all periods.

## Core Problem

With 80+ confidence gate: WR = 41.9%, negative EV. Need WR ≥ 46% to break even given these avg win/loss sizes.

Root cause: confidence scoring passes too many setups. In a 2y mixed period, many stocks look like breakouts that then fail.

## Options to Investigate
1. **Raise min_confidence to 85-90** — reduces trades, but should lift WR (only strongest setups through)
2. **Improve BB signal** — only consistent winner; consider modest BB weight increase in swing
3. **ADX floor raise back to 25** — higher ADX = stronger trend = fewer false breakouts? Check DB
4. **Accept swing is unfavorable in bear/sideways** — regime filter is working, just 2024-2026 had too much bear

## vs 1y Runs (smaller samples, less reliable)
- 6mo: 13 trades, 76.9% WR — pure bear selects only strongest setups, tiny sample
- 1y 4-index: 14 trades, 57.1% WR — tiny sample
- **2y 4-index: 105 trades, 41.9% WR** — this is ground truth
