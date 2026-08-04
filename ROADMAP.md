# ROADMAP — BTST Screener (Swing-Only Focus)

**Scope**: Swing mode only (7–15d). BTST and Long modes are out of scope — not actively developed.

**Core thesis**: Stop tuning against a broken sim. Fix the measuring instrument first, then tune the wins we already found, then build features. Order matters: `fix sim → tune → features`.

**Why fix-first**: CLAUDE.md history is full of "sim showed +5pp → reverted in 2y sim." That whipsaw is overfitting surfacing. Every scoring decision is validated against the sim — if the sim lies, every decision inherits the lie.

---

## Phase 1 — Fix the Measuring Instrument (do first)

> Until these are done, do NOT touch scoring. Tuning against a broken sim is a treadmill.
> Expect the WR number to possibly DROP after this — today's sim is optimistic (passes trades live would reject). That's the lie surfacing, not a regression.

- [x] **1. Paper trader gate alignment** — DONE
  - Add missing gates to `paper_trader._try_open_tier()`: earnings filter, ascending flag bonus, weak fundamentals penalty, **FII gate** (live screener has it via `fii_fetcher`; sim is blind — confirmed no `fii` ref in paper_trader).
  - Goal: sim path == live path. Mirror exact gate ordering from `screener._generate_signal_from_df()`.
  - Ref: CLAUDE.md "Signal Pipelines" → Pipeline 2 missing gates list.
  - **Done**: ascending flag bonus + R:R proportional penalty + gate reorder mirrored to live (commit `17b4fd2`). Earnings / FII / weak-fundamentals stay skipped — data-blocked (no historical source). See CLAUDE.md Pipeline 2 "still missing".

- [x] **2. Walk-forward split** — DONE
  - Tune on one period (e.g. 2024), validate untouched on later period (e.g. 2025).
  - Kills in-sample overfitting. Tells us which past "wins" were real.
  - **Done**: `btst simulate --overfit-check [--split 0.6]` splits the window into TRAIN (older 60%) + HOLDOUT (recent 40%), runs each with a fresh PaperTrader, prints WR/trades/P&L per side + an overfit verdict (holdout Δ vs train). One delivery bootstrap covers both (90d baseline lead handles train start; holdout baseline sits inside train). Workflow: note HOLDOUT WR → make change → rerun → only keep changes that lift HOLDOUT. v1 shows summary metrics per side; full per-side component tables not yet (use a normal run for those).

- [x] **3. Delivery in sim** (CORE — not optional) — DONE
  - Backfill NSE bhavcopy so sim scores delivery z-score like live.
  - **Why core for swing**: swing volume is delivery-ONLY (spike+accum zeroed). Sim delivery=0 → sim swing has ZERO volume signal, scores out of 90 not 100. Every swing backtest is missing 10% of the score. Can't trust sim for swing tuning until this is fixed.
  - **Done**: `bootstrap_bulk` now (a) fetches from `start_date − 90d` so day-1 trades have a z-score baseline, (b) stores the FULL bhavcopy (all EQ symbols, not just sim's) so sim+live share one clean store, (c) applies the completeness guard. Prune raised 85d→730d (`_DELIVERY_RETENTION_DAYS`) so deep sim history survives live scans. Sim already read `get_delivery_zscore_as_of` from the DB (wired in Task 1). **Validate**: run a sim and confirm swing volume component now scores >0 across the window.

- [ ] **3b. Survivorship bias fix** (from TODO)
  - Backtest runs on current index constituents; dropped stocks excluded → inflates absolute WR ~5–10pp.
  - Same theme as Phase 1: sim is optimistic vs reality. Low priority until absolute P&L accuracy matters, but it belongs here, not in tuning.

## Phase 2 — Tune What We Have (on honest sim)

- [x] **4. RSI zeroing** — CORE DONE (already in code since v9)
  - Kill RSI positive side, keep overbought/downtrend penalties only.
  - Evidence: 2026-05-28 notes — zeroing positive side lifted WR 56.8% → 70.4%.
  - **Status**: positive side already zeroed in `scoring_swing.py` (50–75 → 0) since v9; downtrend penalties (<40 = −25%, 40–50 = −15%) kept. So the validated change is live.
  - **PENDING sub-experiment**: overbought (`>75`) penalty was `−6` in v9 but deliberately dropped to `0` in v32 ("hot but valid"). v9 data showed RSI penalties fired *more on winners* (−3.8 vs −1.5) → evidence leans against re-adding. Cheap to test later: re-add `>75 = −6`, run `simulate --period 1y --mode swing --overfit-check`, keep only if HOLDOUT > baseline (50.5%). Low priority.

- [x] **5. Regime hardening — PREMISE DEAD, do not pursue**
  - **Killed by honest 2y sim** (`data/sim_results/2026-06-02_swing_2y_v34_honest_baseline_regime_premise_bust.md`).
  - "All losses from sideways/bear" was a BROKEN-SIM artifact. Honest sim (492 trades): bear 50% / bull 50% / sideways 49% WR. Sideways does NOT underperform.
  - Penalizing sideways would kill ~95% of trades (468/492 are sideways) for zero WR benefit. Do NOT harden regime penalties.
  - Sub-item (regime ADX gradient) survives — promoted to standalone Task A3 below (95%-sideways proves detector is broken).

- [x] **A1. Raise sideways BUY floor 70→75 — TESTED, WASH, REVERTED** (2026-06-02)
  - Premise (full-run): `<75` conf band = 46% WR vs `75–84` = 52%. Tried `RS_BUY_CONFIDENCE_SIDEWAYS=75`, validated via overfit-check (floor 70 vs 75, same command).
  - **Result — wash**: HOLDOUT WR +1.7pp (53.9→55.6) BUT HOLDOUT P&L −₹1,514 (5,303→3,789) and avg ret −0.11pp. WR (proxy) up, money (truth) down — cut net-winning trades. TRAIN WR went the WRONG way (44.7→42.0) — `<75` not uniformly worst. Net P&L both-sides ≈flat (+₹185).
  - **Why premise didn't translate**: capital-constrained portfolio — cutting `<75` BUYs frees slots → different trades fill the book (reshuffle, not clean delete). Full-run band table (184 `<75` @46%) ≠ same trades removed in split.
  - Reverted floor 75→70, SCORING_VERSION 35→34. No config churn for noise. Lesson: full-run conf-band tables don't predict capital-constrained removal effects — always validate the actual change via overfit-check, not the band table.

- [x] **A2. Confidence 85–94 inversion — PREMISE DEAD (version-mixing artifact)** (2026-06-02)
  - Claimed (premise-bust note): `75–84` = 52% WR but `85–94` = 43% — higher conf loses more. Investigated at trade level via `signal_records`.
  - **Premise dead — the inversion only exists in version-mixed DB rows.** Clean v34-only swing sim: `<75`=44.4%, `75–84`=49.5%, `85–94`=**55.0%**, `95+`=100% — MONOTONIC, no inversion. The note's "492 trades" were the 502 `scoring_version IS NULL` rows = pooled v18–v33+ scoring. Mixed conf→outcome maps fake an inversion. CLAUDE.md gotcha #8 forbids exactly this (no-version-filter DB analysis).
  - **Chasing hypothesis also dead**: high60_pts (stored as `rs_score` for swing — fields are mode-overloaded) = 19.4/19.7/20.9/22.0 across bands, all near the 22 max. Ceiling effect → no variance → can't drive an inversion.
  - **Root lesson (A1 + A2 both)**: DB band tables LIE — A1 (capital-reshuffle) and A2 (version-mixing). Only `--overfit-check` (fresh single-version in-memory PaperTrader) is honest. ROADMAP said this; we drifted twice. Retire band-table analysis.
  - The premise-bust note's whole analysis (48.9% "honest baseline", regime bands, conf bands, correlation) was computed on the NULL-version mixed rows → tainted. Regime conclusion (Task 5) may still hold directionally but is unverified on v34.

- [x] **A3. Regime ADX gradient — TESTED, NO HOLDOUT EDGE, dead** (2026-06-05)
  - Premise confirmed: Nifty ADX median 19.2 → ~118 uptrend days mislabeled sideways (binary ADX>25 bull gate too coarse). So diagnosis was right.
  - **But the FIX fails**: lowered bull ADX gate 25→18, ran overfit-check. HOLDOUT 48.3% / −₹1,049 vs baseline 50.0% / +₹377 — loses. Relabeling sideways→bull just promotes WATCH→BUY at the same confidence = mimics a confidence-floor cut. A1 already proved floor changes are a wash (capital reshuffle). Reverted.
  - Root: regime relabel has no independent edge — it rides the same break-even signal. Dead.

- [x] **6. Volume floor gate — PREMISE DEAD, do not build as specced** (2026-06-04)
  - Premise was "volume is strongest positive predictor" — a broken-sim/live finding.
  - **Killed by honest sim** (`data/sim_results/2026-06-04_swing_1y_v34_delivery_neutrality.md`).
  - On honest sim, swing volume = delivery-only, and delivery is NEUTRAL: wins 3.65 vs losses 3.69 avg; WR by band non-monotonic (0=47.7%, 3=49.2%, 6=42.5%, 10=50.8%) — no gradient. A volume floor would gate on noise.
  - NOT a Task-3 bug: delivery z-score spreads clean (0/3/6/10 all populated), math correct — the signal itself has no edge on nifty50 large-caps.
  - Surviving thread: delivery≥10-only band hints at weak edge (50.8% WR, +0.27% avg ret, sole positive) but n=59 — too thin. Revisit only if a larger run reproduces it.
  - Root: every swing component is neutral (ceiling effect, same as long mode) — universe too clean, gates do all discrimination. That's the real blocker, not volume.

- [x] **6e. Exit mechanics (trailing + breakeven stop) — TESTED, BOTH FAIL via whipsaw, dead** (2026-06-05)
  - Chased the win/loss asymmetry (avg win ≈ avg loss ≈ ±3% → 1:1 payoff → break-even by construction) into EXIT logic. Sim caps winners at fixed target (~+3.8%); losers run deeper (−4 to −5%).
  - **Trailing stop** (let winners run, trail 2×ATR below peak): HOLDOUT 50.0%→40.7%, +₹377→−₹1,845. Winners got SMALLER — trail sits ~5% below peak, gives back the move before firing. Winners mean-revert, they don't run.
  - **Breakeven stop** (cut losers, raise SL to entry after +1.5%): HOLDOUT 50.0%→25.0% (Δ−13.7pp OVERFIT), +₹377→−₹2,032. Cut avg loss as designed (−3.0%→−2.1%) but crushed WR — stock tags +1.5%, wiggles to entry, exits flat → the would-be winner is killed by normal noise.
  - **Both fail identically**: universe oscillates → any in-trade protective stop whipsaws. Fixed target + ATR SL + 3-day grace already near-optimal for mean-reverting large-caps. Leave exits as-is.
  - Log: `data/sim_results/2026-06-05_swing_1y_v34_exit_mechanics_dead.md`. This is what flips 6d from "blocked idea" to "lead candidate".

- [ ] **6b. Outcome weight retuning** (from TODO, blocked on data)
  - Use component correlation to rebalance swing weights (Tech 40 / Mom 25 / Vol 20 / Pattern 15) after 20–30 logged trades.
  - Blocked: needs logged outcome data first.

- [ ] **6c. Ascending flag threshold validation** (from TODO, blocked on data)
  - `flag_range < pole * 0.35` is intuition, not researched. After 30–50 logged flag trades, check threshold vs WR.
  - Consider ATR-relative threshold for volatile names. Blocked on outcome pipeline.

- [x] **6d. Pullback-entry — SHIPPED as DEFAULT swing entry (v40, validated nifty100 3y)** (2026-06-08)
  - **Problem**: swing momentum is dominated by 60d-high proximity → screener prefers stocks that have ALREADY run. Two consequences: (a) buys extended names → vulnerable to mean reversion ("buy up then it drops"), (b) skips strong stocks pulling back to support in an uptrend ("miss buys when market dips"). Two faces of the same breakout bias.
  - **Idea**: add/test a pullback entry — in a *confirmed uptrend* (regime + RS still positive), reward a leader dipping to support (RSI cooled ~40–50, price at rising SMA/EMA) instead of pressing new highs. NOT "buy when market down" — regime filter stays; only entry timing within the move changes. Lower entry, tighter stop, better R:R.
  - **Now actively motivated (2026-06-05)**: 5 digs (delivery, all components, regime relabel, trailing stop, breakeven stop) all break-even — see `data/sim_results/2026-06-05_swing_1y_v34_exit_mechanics_dead.md`. The two exit-stop failures both whipsawed → proved **the universe mean-reverts**. Current breakout strategy fights that (buys 60d-highs right before reversion → winners cap +3.8%, stops whipsaw). Pullback-entry is the one structural idea that works WITH mean-reversion. Every tuning knob is exhausted; this is the remaining lever.
  - **Step 0 pre-check DONE — PREMISE PASSES (2026-06-05)**: `scripts/pullback_premise_check.py`, log `data/sim_results/2026-06-05_swing_pullback_premise_step0.md`. Read-only setup→forward-return test, no stop. Pullback beats breakout on win rate (54% vs 47% @7–10d) and median (typical pullback +0.63% @10d vs breakout −0.22%). Breakout median negative at every horizon — confirms buying 60d-highs loses in this universe. Catch: pullback *average* still ~flat (−0.03%) from a few falling-knife losers — but the test has NO stop; a stop caps those → avg moves toward the positive median. So it understates pullback. Only 185 setups/2y (~4/stock) → thin live screen. Enough to build.
  - **Step 1 — BUILT + VALIDATED (2026-06-08)**: pullback scorer is a separate path (`SWING_PULLBACK_ENABLED`, default **true**); breakout kept via flag=false. Momentum PRIMARY = healthy dip near rising EMA20/SMA50 in confirmed uptrend. Falling-knife guard (price > rising SMA50, SMA200 rising, RS>0, depth ≤15% below 60d high). SMA50-anchored stop. Swing now fetches 1y OHLCV (SMA200). Walk-forward 3y nifty100: HOLDOUT pullback 60.3% WR / +0.64%/trade / ₹+7,397 vs breakout 51.5% / +0.09% / ₹+4,433 — wins every axis + generalizes. **Root unlock = universe (nifty100 dispersion), not knobs** — reverses "don't expand universe". Default swing universe nifty50→nifty100 (pullback starves on nifty50, ~22 trades/2y). Detail: `data/sim_results/2026-06-08_swing_pullback_nifty100_validated.md`.
  - **v43 RSI-slope>3 bonus — A/B'd + REMOVED as dead code (v44, 2026-08-03)**: v43 wired a +3 bonus (sideways/bear regime + RSI_Slope>3) into the pullback scorer, shipped unvalidated. A/B on nifty100 3y walk-forward (with vs without, same window): **identical trade counts both sides** (TRAIN 228 @58.3%/+0.83%/₹+18,977 vs ₹+18,975; HOLDOUT 79 @59.5%/+0.54%/₹+6,564 vs ₹+6,561 — the ₹2-3 gap is rounding noise, not signal). Root cause: `pullback_uptrend_guard` requires rising SMA50 + rising SMA200 + RS>0 to admit a trade at all — that combination almost never coincides with a sideways/bear regime label, so the bonus's trigger condition essentially never fires. The guard that makes pullback safe also starves this bonus of any chance to matter. Removed the block entirely rather than leave unvalidated dead code; `SCORING_VERSION` 43→44.

## Phase 3 — Features (after scoring stable)

- [ ] **7. Daily automation + alerts** (absorbs TODO "Alerts/notifications")
  - Cron EOD scan, save results, push notification on SL hit / target reached / new signal.
  - Telegram bot the concrete channel (~4h work per TODO).
  - Today: manual `btst scan` + `btst positions` babysitting.

- [x] **7b. Re-entry cooldown** — DONE (found already implemented, checkbox was stale — 2026-08-03)
  - SL-hit symbol shouldn't reappear as BUY next day. Add cooldown in live scan.
  - `SL_REENTRY_COOLDOWN_DAYS=5` (`config.py`), `PositionTracker.get_recently_stopped_symbols()` (`position_tracker.py`), wired into live `scan` (`scanning.py`) and reset per-run in `paper_trader.py`. No further work needed.

- [ ] **8. F&O expiry gate**
  - Swing holds 7–15d, span weekly Thursday expiry → IV spike + forced unwinding.
  - Penalize entries 2–3d before expiry. India-specific, currently unmodeled.

## Cleanup (anytime, low priority)

- [x] **9. `market_cap_category` bug** — DONE (v41, 2026-06-15)
  - `get_dynamic_target()` took the param but screener/paper_trader/position_tracker omitted it → all stocks defaulted to large-cap target/SL caps → mid/small-caps got wrong (tighter) caps.
  - Fix: all 3 callers now pass `market_cap_category` (from `stock.market_cap` / `_mktcap` / `pos.market_cap_category`). SCORING_VERSION 40→41.
  - Re-validated nifty100 3y `--overfit-check`: HOLDOUT rupee-identical (60.3% / ₹+7,397) — inert on nifty100 (all ≥₹2T) = zero regression on validated edge. Benefit shows on mid/small universes.

- [x] **10. Dead code removal** — DONE
  - `scan_persistence.py` source was already deleted; removed leftover stale artifacts (`.pyc`, `data/cache/*.bak`).
  - `outcomes.py` is NOT dead — it's the live `btst outcomes log` command (manual fill entry, write-side; `report` is read-side). Original ROADMAP wording was wrong; the actual dead code (outcomes display in `positions.py`) was removed earlier.
  - Fixed stale CLI hint `positions.py:727` → was suggesting non-existent `btst outcomes --portfolio`, now points to `btst report --source live`.

---

## Parked (out of swing scope)

- **Position graduation (short → long)** (from TODO) — positions held >30d get `graduated` status: widen SL 7–10%, raise target 20–30%, run long-mode recovery analysis. Long-mode adjacent; out of swing-only scope. Revisit only if you actually hold positions that long.

## Done / stale (from old TODO.md — verified 2026-05-31)

- ✅ MultiIndex guard restored in `paper_trader._fetch_data` (guard present at `paper_trader.py:1198`).
- ✅ `fii_fetcher.py` now tracked + imported by screener. (Its sim-side mirror is folded into Phase 1 #1.)
- ⚠️ TODO referenced automated `btst accuracy` — command deleted, now `btst report`. Wording stale.

---

*Each item gets an individual detailed plan when picked up. This file tracks order + rationale only.*
*TODO.md content merged here 2026-05-31; TODO.md can be deleted once confirmed.*
