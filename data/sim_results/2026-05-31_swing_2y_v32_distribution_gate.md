# Swing 2y — v32 Distribution Pattern Hard Gate

**Date**: 2026-05-31  
**Scoring version**: 32  
**Universe**: nifty50, niftybank, niftyit, niftynext50 (109 stocks)  
**Period**: 2024-05-31 → 2026-05-30  
**Mode**: swing | **Holding**: 10d | **Min confidence**: 80

## Results

| Metric | v31 (baseline) | v32 (this run) | Delta |
|--------|---------------|----------------|-------|
| Trades | 66 | 63 | −3 |
| Win Rate | 57.6% | 57.1% | −0.5pp |
| Avg Win | +5.06% | +5.07% | flat |
| Avg Loss | −4.41% | −4.39% | flat |

## What Changed (v31 → v32)

- **New gate**: `detect_swing_distribution_pattern()` in `scoring_swing.py`
  - Hanging man at resistance (prior uptrend + lower_wick>60% range + body<30% range + within 3% of resistance)
  - Doji at resistance (prior uptrend + body<10% range + within 3% of resistance)
  - Evening star (3-candle: bullish → small body → bearish closing into first candle body)
- **Hammer fix**: `_detect_swing_candlestick` now takes `sma50` param; suppresses +2pt hammer bonus when stock in uptrend (same shape = hanging man context)
- Gate applied in screener.py (force HOLD) and paper_trader.py (reject) — all regimes, swing only

## Rejection Breakdown

| Pattern | Count | % of Rejected |
|---------|-------|---------------|
| hanging_man_at_resistance | 473 | 0.9% |
| doji_at_resistance | 455 | 0.9% |
| evening_star | 228 | 0.4% |
| **Total distribution** | **1,156** | **2.2%** |

## Correlation Table

| Component | Max | Wins avg | Losses avg | Signal |
|-----------|-----|----------|------------|--------|
| Volume | 10 | 3.8 | 3.3 | → neutral |
| ↳ delivery | 10 | 3.8 | 3.3 | → |
| Momentum | 35 | 32.9 | 33.0 | → neutral |
| ↳ rs | 7 | 16.4 | 15.9 | → |
| Technical | 40 | 27.0 | 27.2 | → neutral |
| ↳ sma50 slope | 14 | 14.8 | 14.3 | ↑ |
| ↳ sma200 slope | 12 | 4.9 | 6.3 | ↓ |
| ↳ range pos% | 100 | 90.7 | 87.2 | ↑ |
| Pattern | 15 | 12.2 | 12.1 | → neutral |

## Verdict

**Gate is inert on 109-stock universe.** Only removed 3 net trades (66→63), WR flat (57.6%→57.1%). Universe is too clean (institutional large/mid caps) — distribution tops rare. Gate fires 1,156 times but those stocks were passing other gates regardless.

**Keep gate**: no regression, correct logic, live protective value. Will matter more with universe expansion or on thinner stocks.

---

# Swing 2y — v32 Universe Expansion (+ niftymidcap150)

**Universe**: nifty50, niftybank, niftyit, niftynext50, niftymidcap150 (250 stocks)  
**Period**: 2024-05-31 → 2026-05-30

## Results

| Metric | 109-stock | 250-stock | Delta |
|--------|-----------|-----------|-------|
| Trades | 63 | 219 | +156 |
| Win Rate | 57.1% | 52.1% | −5.0pp |
| Avg Win | +5.07% | +5.17% | +0.10pp |
| Avg Loss | −4.39% | −4.43% | flat |

## Correlation Table (250 stocks)

| Component | Max | Wins avg | Losses avg | Signal |
|-----------|-----|----------|------------|--------|
| Volume | 10 | 1.7 | 1.1 | ↑ delivery positive |
| Momentum | 35 | 33.2 | 33.9 | → neutral |
| ↳ rs | 7 | 16.6 | 16.5 | → flat |
| Technical | 40 | 28.3 | 28.0 | → neutral |
| ↳ sma50 slope | 14 | 14.3 | 14.3 | → FLAT (was ↑) |
| ↳ sma200 slope | 12 | 6.5 | 6.5 | → FLAT (was ↓ inverted) |
| ↳ range pos% | 100 | 91.3 | 87.9 | ↑ still positive |
| Pattern | 15 | 12.5 | 12.3 | → neutral |

## Distribution gate on expanded universe

| Pattern | Count |
|---------|-------|
| doji_at_resistance | 1,024 |
| hanging_man_at_resistance | 1,011 |
| evening_star | 549 |
| **Total** | **2,584** |

## Verdict

**Regression confirmed. Do not expand universe yet.**

Scoring tuned on large caps (Nifty50/Bank/IT/Next50). Midcaps have higher ATR, thinner liquidity, faster sector rotation — current thresholds don't generalize. All correlation signals flattened completely (sma50_slope, sma200_slope now 0.0pt gap vs 0.5pt gap before). Midcap noise drowned large-cap signal.

Next step before expanding: run midcap150-only sim to measure standalone WR and identify which signals work/fail on midcaps specifically.
