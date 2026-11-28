# Swing — P2 honest baseline (after P0 + P1 audit fixes)

**Date**: 2026-11-27 · **SCORING_VERSION** 44 · `_SIM_FLOW_VERSION` 3 · branch `long-mode-changes` (uncommitted)

## ⭐ CURRENT BASELINE v2 (2026-11-28, after P3 + P4) — THE NUMBER TO BEAT

| Split | Trades | Win% | Avg/trade | Net P&L |
|---|---|---|---|---|
| TRAIN 2023-11-28 → 2025-09-14 | 170 | 59.4% | +0.34% | ₹+4,724 |
| HOLDOUT 2025-09-14 → 2026-11-27 | 65 | 64.6% | +0.38% | ₹+5,948 |
| Full 3y | 238 | 60.5% | +0.30% | ₹+9,564 (max DD ₹−8,197) |

Avg win +3.43% · avg loss −4.49% · worst −8.9% · best +9.8%.
Regime: bull 8 / sideways 229 / bear 1. Exits: target 127 (+3.73%), stop 77 (−5.21%, of which grace disaster 28 at −6.66%),
expired 30 (+0.15%), regime_exit 4. Years: 2024 +0.47% (133) · 2025 −0.11% (57) · 2026 +0.11% (44).
Near stop at open 64 / 46.9% / ₹−1,391 vs normal 174 / 65.5% / ₹+10,955 (gate A/B already rejected, P5-10).

**Re-checked after code-review fixes (2026-11-28 late):** TRAIN 170 / 59.4% / ₹+4,672 · HOLDOUT 65 / 64.6% / ₹+5,948 ·
full ₹+9,615, max DD ₹−8,145. **0 NaN trades** and 0 `no_bar_on_entry_day` rejections — review fix #1 (NaN bars) never fired
on this data, so v2 stands.

What moved v1 → v2: P3-4 cooldown off (+1–2 trades), **P4-1 phantom delivery days purged (HOLDOUT ₹2.9k → ₹5.5k)**,
P4-2 rename aliases, P4-4d holiday fake bars (TRAIN +₹1.1k, small), delivery retention 2y → 4y (a live scan had pruned
TRAIN's delivery data — always check `MIN(date)` of delivery_history ≈ today − 4y before trusting a sim).

---

## v1 (2026-11-27, after P0 + P1) — superseded, kept for history

**THIS WAS THE NUMBER TO BEAT (until v2).** Every later A/B compares to this file, not to the v40 numbers
(`2026-06-08_swing_pullback_nifty100_validated.md`). The v40 numbers came from a sim that bought at
yesterday's close, filled stops at impossible prices, peeked at today's regime/VIX, etc.

## Command

```
btst simulate --indices nifty100 --period 3y --mode swing --overfit-check --no-cache
btst simulate --indices nifty100 --period 3y --mode swing --no-cache
```
Window 2023-11-28 → 2026-11-26 · capital ₹123,456 · max 10 positions · hold 10d · min confidence 80 ·
pullback entry · grace 7d + disaster stop 3% below SL.

## Walk-forward (split 60/40)

| Split | Period | Trades | Win% | Avg/trade | Net P&L |
|---|---|---|---|---|---|
| TRAIN | 2023-11-28 → 2025-09-14 | 169 | 59.2% | +0.36% | ₹+5,195 |
| HOLDOUT | 2025-09-14 → 2026-11-26 | 60 | 61.7% | +0.16% | ₹+2,975 |

**Repeatability**: two identical `--no-cache` runs gave **exactly** the same numbers (noise = 0 on the same data).
Note: the window moves with today's date, so re-runs on later days shift slightly. For a fair A/B,
run baseline + variant on the same day.
**Update 2026-11-28**: same-setup runs a few hours apart differed by ~₹500 TRAIN (Yahoo refreshed
recent bars intraday). Treat differences under ~±₹500 / ±2 trades as noise; run A and B back-to-back.

**Changes since this baseline (all re-validated against same-day runs)**: P3-2 live hold pinned to 10d
(sim already 10d → baseline unchanged), P3-3 live-only, P3-4 cooldown off (sim: +1–2 trades, within noise).

## Full 3y

233 trades · 139 W / 94 L · **59.7%** · avg **+0.27%** · avg win +3.52% · avg loss −4.53% ·
**₹+7,436** (+6.0% on capital in 3y) · max drawdown **₹−8,933** · worst trade −8.9% · best +9.8%.

### By regime at entry
| Regime | Trades | Win% | Avg | P&L |
|---|---|---|---|---|
| bull | 8 | 62.5% | +0.73% | ₹+558 |
| sideways | 224 | 59.8% | +0.28% | ₹+7,836 |
| bear | 1 | 0.0% | −5.04% | ₹−1,010 |

### By exit
| Exit | Trades | Avg | P&L |
|---|---|---|---|
| hit_target | 123 | +3.80% | ₹+46,660 |
| hit_stoploss (all) | 77 | −5.26% | ₹−39,943 |
| ↳ of which grace disaster stop | 29 | −6.63% | ₹−18,827 |
| expired | 29 | +0.16% | ₹+1,016 |
| regime_exit | 4 | −1.31% | ₹−348 |

### By year (signal date)
| Year | Trades | Win% | Avg | P&L |
|---|---|---|---|---|
| 2023 (Dec) | 3 | 66.7% | +1.44% | ₹+361 |
| 2024 | 132 | 62.9% | +0.65% | ₹+7,437 |
| 2025 | 57 | 50.9% | −0.40% | ₹−1,544 |
| 2026 | 41 | 61.0% | −0.11% | ₹+1,130 |

### Entry at open — near stop (<1×ATR) vs normal (measure only)
| Group | Trades | Win% | Avg | P&L |
|---|---|---|---|---|
| Near stop | 67 | 47.8% | −0.32% | ₹−1,101 |
| Normal | 166 | 64.5% | +0.51% | ₹+8,537 |

With the 3% disaster stop in place, near-stop trades are now net **losers** (in P1-6, without the net,
they were ₹+1,096). → Candidate gate, A/B queued (P5-10).

### Rejections (72,358)
Signal gate HOLD: sideways 47,308 · bear 8,143 · bull 7,122. AVOID: sideways 4,577 · bear 1,644 · bull 598.
insufficient_data 2,327 · ADX floor 444 · sector-weak sideways 68 · pullback guard 50 · capital cap 42 ·
distribution 18 · invalid R:R 14 · gap:below_stop 3.

### Component → win (all neutral)
Volume 4.0 vs 4.5 · Momentum 30.0 vs 30.1 · Technical 31.0 vs 30.3 · Pattern 11.5 vs 10.9.
Only range-pos% leans (wins 47.1 vs losses 53.1 → nearer support wins more).

## Plain reading

- **Barely profitable.** +6% in 3 years and a max drawdown (₹8.9k) bigger than the total profit (₹7.4k).
- **Wins are smaller than losses** (+3.5% vs −4.5%). The edge rests only on the ~60% win rate.
- **Almost every trade is a sideways-market trade** (224/233). Bull gives 8 trades, bear 1.
- **2025 + 2026 per-trade are ≤ 0.** The edge came mostly from 2024.
- Scores don't separate winners from losers (all components neutral) — the gates do the work.

## What changed vs v40 (why the numbers dropped)

P0-1 RS date · P0-2 delivery any hour · P0-3 holidays · P0-4 market hours · P0-5 dual-bar ·
P0-6 NaN-safe guard · P0-7 FII date · P1-1 no look-ahead regime/VIX · P1-2 sim mid-caps ·
P1-3 shared regime rule · P1-4 no partial-candle guess · P1-5 shared breadth (+ div-by-zero fix) ·
**P1-6 buy at D open + honest gap fills** (biggest drop: −0.6%/trade) ·
**P1-7 disaster stop 3%** (tail cut, worst −13.4% → −8.9%). Details: `docs/flow-changelog.md`.
