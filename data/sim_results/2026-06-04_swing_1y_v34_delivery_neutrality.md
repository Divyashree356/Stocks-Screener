# Swing 1Y — v34 Delivery Signal Is Neutral (2026-06-04)

Task 3 (delivery-in-sim) **validation run**. Confirms delivery scoring wired correctly
AND that the signal it unblocks has **no predictive edge** on nifty50 swing. Not a bug —
the math is right; the signal itself is weak on this universe.

## Config
- Indices: nifty50 | Symbols: 50 | Period: 2025-06-04 → 2026-06-03 (1y, 246 replay days)
- Mode: swing | Holding: 10d | Min confidence: 80
- SCORING_VERSION: 34
- Delivery: bhavcopy bootstrap, 2,453 rows stored this run; DB total 1,199,805 rows / 2,804 symbols / 576 days (2024-03-05 → 2026-06-03)

## Task 3 mechanical validation — PASS
| Check | Result | |
|-------|--------|---|
| Bhavcopy backfilled w/ 90d baseline lead | 15mo lead, 1.2M rows, 2,083 rows/day > 1,500 guard | ✅ |
| delivery_score non-zero AND varies | distribution `{0:149, 3:183, 6:127, 10:59}` — all buckets populated | ✅ |
| delivery_score >0 across trades | sim correlation: delivery max 10, wins 3.9 avg | ✅ |
| Confidence reaches >90 (not capped ~90) | trades hit 96 / 92 / 89 | ✅ |

**Sim swing now has its volume signal. Phase 2 tuning is on honest footing.**

## Headline result (this run, 136 trades)
| Metric | Value |
|--------|-------|
| Total Trades | 136 |
| Wins / Losses | 62 / 74 |
| Win Rate | **45.6%** |
| Avg Return | **-0.28%** |
| Avg Win | +3.03% |
| Avg Loss | -3.05% |
| Net P&L | **-₹2,740** |

Break-even-negative, consistent with the 2y honest baseline (48.9% / -₹4,161).

## Delivery neutrality — the finding
delivery_score is the **SOLE** swing volume component (spike + accum both zeroed). If it
has no edge, swing volume (10% of score) earns nothing.

Win vs loss avg delivery_score (518 v34 sim rows, accumulated):
| Set | Win avg | Loss avg |
|-----|---------|----------|
| All trades | 3.65 | 3.69 |
| Nonzero only | 5.14 | 5.16 |

Flat. Winners had no more delivery than losers.

### WR by delivery band — non-monotonic (no gradient)
| delivery_score | trades | WR | avg ret |
|------|--------|------|---------|
| 0 | 149 | 47.7% | -0.11% |
| 3 | 183 | 49.2% | -0.21% |
| 6 | 127 | **42.5%** | -0.62% |
| 10 | 59 | **50.8%** | +0.27% |

If delivery predicted wins, WR would climb 0→10. Instead 0 (47.7%) beats 6 (42.5%);
top band 10 is best (50.8%, sole positive avg ret) but n=59 + the 6-band collapse = noise.

## Diagnosis — cause #2, not cause #1
- **NOT degenerate z-score** (cause #1 ruled out): scores spread clean across 0/3/6/10. Math correct.
- **Genuinely no edge** (cause #2): delivery does not predict 7–15d moves in nifty50 large-caps.

## Bigger pattern — ceiling effect is in swing too
Every swing component is neutral this run:
| Component | Wins avg | Losses avg |
|-----------|----------|------------|
| Volume | 3.9 | 3.8 |
| Momentum | 34.0 | 33.9 |
| Technical | 25.9 | 26.2 |
| Pattern | 12.0 | 12.2 |

Same ceiling effect documented for long mode (CLAUDE.md root cause): universe too clean,
all passing stocks score ~same, gates do all the discrimination, scores are noise. This is
the real Phase 2 blocker — not delivery specifically.

## Decisions
- **Delivery: park as-is.** Harmless noise, no active harm. Do NOT reweight (other components
  neutral too — nowhere better to put the 10%).
- **delivery≥10-only gate**: weak hint top band has edge (50.8% / +0.27%); n=59 too thin.
  Revisit if a larger run reproduces it.
- **Task 6 (volume floor gate) premise is dead** on honest sim — "volume is strongest predictor"
  was a broken-sim/live finding. Volume neutral here. Do not build Task 6 as specced.
- **Next**: A3 (regime gradient). 494/518 = 95% sideways confirms binary regime detector broken.

## Method note
Used the **sim's own single-version correlation** (136 trades) + direct `component_scores`
JSON extraction filtered to `scoring_version=34`. Did NOT trust `btst report` band tables
(CLAUDE.md gotcha #8 — version mixing; here all 518 are v34 but pooled across dev runs,
some pre-delivery-fix). Per A1/A2 root lesson: band tables for removal/gradient effects lie;
only in-memory single-version runs are honest.
