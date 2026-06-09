# Swing 1Y — Exit Mechanics Can't Fix the Asymmetry (2026-06-05)

Follow-up to the delivery-neutrality run. Chased the win/loss size asymmetry
(avg win ≈ avg loss ≈ ±3% → 1:1 payoff → break-even by construction) into the EXIT
logic. Tested two protective-stop changes. **Both fail the same way — whipsaw.**

## Baseline (v34, nifty50 1y swing)
- ~134 trades, 46% WR, avg win +3.0% / avg loss −3.0%, net P&L ≈ −₹2.5k
- Overfit HOLDOUT: 58 trades, **50.0% WR, +₹377**

## What caps winners (root of the asymmetry)
- Sim exits winners AT the fixed target (`ATR×0.15×days`, ~+3.8%). 158/255 wins pile at +3.5–4%.
- No trailing stop in sim (live `position_tracker` has one). `highest_price` tracked, never used.
- Losers run deeper: 182/283 losses at −4 to −5% (gap through the 2.5–3.75% SL).

## Step 1 — Trailing stop (let winners run) — FAIL, reverted
Removed fixed-target ceiling, added trail 2×ATR below running peak (mirrors position_tracker).
| | Baseline | Step 1 |
|---|---|---|
| Full WR | 45.6% | **36.6%** |
| Avg win | +3.03% | **+2.82%** (↓ — winners got SMALLER) |
| HOLDOUT WR | 50.0% | **40.7%** |
| HOLDOUT P&L | +₹377 | **−₹1,845** |

Trail sits 2×ATR ≈ 5% below peak → a +4% winner gives back to ~−1% before the trail
fires. Removing the target killed the profit-taking that was working. **Winners mean-revert
— they don't run.** The fixed target wasn't a bug; it banks the move before reversion.
Matches existing code note (`_should_extend` disabled: "swing trades mean-revert after 15d").

## Step 2 — Breakeven stop (cut losers) — FAIL, reverted
Pre-check (instrumented run): 49% of losers (35/72) peaked ≥+1.5% before dying, avg −2.59%
→ breakeven looked like it could save ~2.59pp each. Worth testing. Implemented: once gain
clears max(1.0×ATR%, 1.5%), raise SL to entry.
| | Baseline | Step 2 |
|---|---|---|
| Full WR | 46.3% | **33.8%** |
| Avg loss | −3.02% | −2.09% (✓ cut losses as designed) |
| HOLDOUT WR | 50.0% | **25.0%** (Δ−13.7pp, flagged OVERFIT) |
| HOLDOUT P&L | +₹377 | **−₹2,032** |

Breakeven DID cut avg loss — but crushed WR. Stocks oscillate: a winner tags +1.5% (arms
breakeven), wiggles back to entry → exits flat → no longer a win → *then* would have run to
target. Breakeven catches normal noise and kills the eventual winner.

## Root cause (both fail identically)
**The universe mean-reverts / oscillates.** Any in-trade protective stop (trail OR breakeven)
gets whipsawed on normal wiggle before the real move. The existing 3-day SL grace already
encodes "let it breathe"; tightening fights that. Exit mechanics are near-optimal as-is for
mean-reverting large-caps — fixed target + ATR SL + grace.

## Session-wide synthesis (5 digs, entry + exit both exhausted)
| Dig | Lever | Result |
|-----|-------|--------|
| 1 | Delivery score | Neutral (wins 3.65 vs losses 3.69), non-monotonic |
| 2 | All components | Neutral — ceiling effect (universe too clean) |
| 3 | Regime relabel (ADX gate) | No holdout edge — relabel just mimics a floor raise |
| 4 | Trailing stop | Whipsaw — winners mean-revert |
| 5 | Breakeven stop | Whipsaw — oscillation kills would-be wins |

No entry knob and no exit knob moves nifty50 swing off break-even. Confirmed twice over.

## The signal in the noise — NOT defeatism
Both exit failures revealed the same fact: **this universe mean-reverts.** The current
strategy is momentum/breakout — it buys 60d-high proximity (PRIMARY signal). That is
*fighting* mean-reversion: buying stocks that already ran, right before they revert. That's
why winners cap at +3.8% (reversion) and why protective stops whipsaw (oscillation).

The data points one direction: **stop buying breakouts in a mean-reverting universe.**
Pullback-entry (ROADMAP 6d) is the architecture that works WITH mean-reversion — in a
*confirmed uptrend* (regime + RS positive), buy the leader dipping to support (RSI cooled
~40–50, price at rising SMA/EMA) instead of chasing new highs. Lower entry, tighter natural
stop, better R:R. This is the one structural idea the tuning has not touched, and the
mean-reversion evidence now actively motivates it.

## Decisions
- Exit mechanics: leave as-is (fixed target + ATR SL + grace). Both protective-stop variants reverted.
- Entry-scoring tuning: retired for nifty50 swing — exhausted, ceiling effect.
- Next: pullback-entry research (ROADMAP 6d), OR accept break-even and ship Phase 3 (automation).
