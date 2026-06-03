# Swing 2Y — v34 Honest-Sim Baseline + Regime Premise Bust (2026-06-02)

First swing sim run on the **honest sim** (Phase 1 complete: delivery-in-sim + gate
alignment + walk-forward all landed). Purpose: re-validate the Task 5 "regime hardening"
premise before tuning. **Premise did not survive.**

## Config
- Indices: nifty50 | Symbols: 50 | Period: 2024-06-02 → 2026-06-01 (2y, 493 replay days)
- Mode: swing | Holding: 10d | Min confidence: 80
- SCORING_VERSION: 34
- Delivery: bhavcopy bootstrap, 463,048 rows stored (full coverage, Task 3)

## Headline result (this run, 272 trades)
| Metric | Value |
|--------|-------|
| Total Trades | 272 |
| Wins / Losses | 133 / 139 |
| Win Rate | **48.9%** |
| Avg Return | **-0.20%** |
| Avg Win | +3.07% |
| Avg Loss | -3.34% |
| Net P&L | **-₹4,161** |

Strategy is ~break-even-negative over 2y on nifty50 swing.

## By Regime (492 trades aggregated, `btst report --source sim --scoring-version 34`)
| Regime | Trades | WR |
|--------|--------|-----|
| bear | 6 | 50% |
| bull | 18 | 50% |
| sideways | 468 | 49% |

**PREMISE BUST**: sideways/bear do NOT underperform bull — all ≈49–50%. The old
"all 8 losses came from sideways/bear" claim was a **broken-sim artifact** (pre-Phase-1).
It does not reproduce on the honest sim. → Do NOT harden regime penalties (Task 5 as
written is invalid). Also: 95% of trades are "sideways" (468/492), so penalizing sideways
would kill almost all trades for zero WR benefit.

## By Confidence Band (the REAL finding — confidence is miscalibrated)
| Conf band | Trades | WR | Avg Ret |
|-----------|--------|-----|---------|
| <75 | 184 | 46% | -0.29% |
| **75–84** | 238 | **52%** | +0.15% |
| **85–94** | 67 | **43%** | -0.66% |
| 95+ | 3 | 67% | +1.69% (noise) |

- **Non-monotonic**: 85–94 band (43%) is WORSE than 75–84 (52%). Higher confidence ≠
  higher WR. Scoring's confidence number is not aligned with outcome. This is a
  scoring-quality problem, not a regime problem.
- **`<75` band (46%) drags**: these are trades the sideways RS gate admits at conf 70–74
  (`RS_BUY_CONFIDENCE_SIDEWAYS=70`). Underperform the 75–84 band → honest-sim evidence
  for raising the sideways BUY floor 70→75 (the long-flagged 70-vs-80 tension).

## Component → Win Correlation (this run, 272 trades)
| Component | Wins avg | Losses avg | Signal |
|-----------|----------|------------|--------|
| Volume (delivery) | 3.3 | 3.6 | ↓ slightly inverted |
| Momentum | 33.6 | 33.8 | → neutral |
| ↳ rs | 19.8 | 20.5 | ↓ |
| ↳ range pos% | 88.7 | 86.3 | ↑ |
| Technical | 29.2 | 29.1 | → neutral |
| Pattern | 12.1 | 12.2 | → neutral |

- Components barely discriminate over 2y. Delivery's edge from the 1y run (3.3 vs 2.4 ↑)
  FLIPS to inverted here (3.3 vs 3.6 ↓) → **delivery is period-dependent / weak**, not a
  reliable standalone signal across regimes.
- `range pos%` mildly positive (winners higher) — only consistently-right-direction sub-signal.

## Regime detector is too coarse
468/492 = 95% of a 2-year window classified "sideways". Two years cannot be 95% sideways.
→ **Validates the ADX-gradient sub-item**: binary regime threshold (ADX~25 bull/sideways
cutoff) is too blunt; almost everything falls into sideways, making regime-based logic
near-useless.

## Rejection breakdown (22,418 rejected)
- signal_gate:hold:sideways 13,826 (61.7%)
- signal_gate:hold:bear 5,670 (25.3%)
- signal_gate:hold:bull 962 (4.3%)
- distribution gates + sector_weak firing (small counts) — Task 1 gates working.

## Implications / candidate next levers (to discuss)
1. **DROP** Task 5 regime-penalty hardening — premise dead.
2. **A. Raise sideways BUY floor 70→75** — cheap test: `RS_BUY_CONFIDENCE_SIDEWAYS=75 btst simulate --indices nifty50 --period 2y --mode swing --overfit-check`. Cuts the 46% `<75` band.
3. **B. Root-cause the 85–94 confidence inversion** — why do high-conf trades lose more? Scoring miscalibration is where WR is hiding.
4. **C. ADX-gradient regime fix** (`market_regime.py`) — now justified by 95%-sideways.
5. Bigger question: components barely discriminate + strategy ~break-even → the swing edge itself is thin. May need the pullback-entry rethink (ROADMAP 6d) more than threshold tweaks.

## Caveats
- Single universe (nifty50) + the report's aggregate table mixes multiple v34 runs
  (periods/universes) — regime/confidence splits are directional, not precise. Re-run clean
  (single sim → report) before committing to any number.
- 2024–2026 was a specific market; walk-forward (`--overfit-check`) remains the arbiter for
  any change.
