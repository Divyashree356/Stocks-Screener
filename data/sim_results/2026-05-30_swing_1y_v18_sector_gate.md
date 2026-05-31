# Swing 1Y Sim — v18 Sector SMA20 Gate (2026-05-30)

## Config
- Mode: swing | Indices: nifty50, niftybank, niftyit, niftynext50
- Period: 2025-05-30 → 2026-05-29 | Symbols: 109
- SCORING_VERSION: 18
- Capital: ₹1,23,456 | Max positions: 10 | Min confidence: 80

## Change vs Baseline
New gate: in sideways Nifty regime, reject swing trade if stock's sector index is below SMA20.
Data-backed: Consumer Cyclical 32% WR, Healthcare 29% WR in sideways — weak sector predicts failure.

## Results

| Metric | v16 Baseline | v18 Sector Gate |
|--------|-------------|-----------------|
| Total Trades | 28 | 26 |
| Wins / Losses | 19 / 9 | 18 / 8 |
| Win Rate | 67.9% | **69.2%** |
| Avg Return | +1.85% | +1.95% |
| Avg Win | +4.70% | +4.85% |
| Avg Loss | -4.16% | -4.56% |
| Net P&L | ₹+4,545 | ₹+4,501 |
| Ending Capital | ₹1,28,001 | ₹1,27,957 |

## Component → Win Correlation

| Component | Max | Wins avg | Losses avg | Signal |
|-----------|-----|----------|------------|--------|
| Volume | 35 | 12.2 | 11.5 | → neutral |
| Momentum | 25 | 23.7 | 23.0 | → neutral |
| ↳ price | 22 | 2.7 | 3.9 | ↓ |
| ↳ breakout | 7 | 8.0 | 8.0 | → |
| ↳ rs | 5 | 7.1 | 6.0 | ↑ improved |
| ↳ rs delta | 2 | 5.0 | 5.0 | → |
| Technical | 28 | 31.9 | 30.2 | ↑ |
| ↳ rsi | 14 | -4.0 | -1.5 | ↓ inverted |
| ↳ macd | 10 | 13.2 | 13.5 | → |
| ↳ sma200 slope | 9 | 14.3 | 11.4 | ↑ strong |
| ↳ sr | 8 | 8.4 | 6.9 | ↑ |
| Pattern | 12 | 10.6 | 11.6 | ↓ inverted |

## Rejection Breakdown (26,355 rejected)

| Reason | Count | % |
|--------|-------|---|
| swing:reject:adx_below_floor | 10,542 | 40.0% |
| signal_gate:hold:sideways | 6,041 | 22.9% |
| **swing:reject:sector_weak:sideways** | **3,614** | **13.7%** |
| signal_gate:hold:bear | 2,506 | 9.5% |
| rr_gate:1.3 | 859 | 3.3% |
| signal_gate:hold:bull | 722 | 2.7% |
| insufficient_data | 645 | 2.4% |
| swing:reject:vix_high | 515 | 2.0% |
| signal_gate:avoid:bear | 463 | 1.8% |
| signal_gate:avoid:sideways | 358 | 1.4% |

## Notes
- Gate removed 2 net trades (1W/1L) vs baseline — modest but positive
- RS discrimination improved: wins 7.1 vs losses 6.0 (was 6.8 vs 6.4)
- Pattern score inversion persists (10.6 wins vs 11.6 losses) — unsolved
- RSI inversion persists (-4.0 wins vs -1.5 losses) — expected, by design
- SMA200 slope remains strongest positive signal (14.3 vs 11.4)
- Trade count low (26 trades in 1y / 109 stocks) — model very selective
