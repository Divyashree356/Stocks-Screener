# Swing Scan Audit — Actionables (by priority)

**Date:** 2026-11-08
**Source:** 5-agent read-only audit of `btst scan --mode swing` + manual verification.
**Flow log:** every flow change is recorded in `docs/flow-changelog.md`.
**Rule:** one item at a time. Before each item: explain plan → get OK → do → test → tick box.

Legend:
- **Type** — `BUG` = plain fix, no scoring change, no backtest needed.
  `SIM` = changes simulator → needs new baseline.
  `ALIGN` = changes live behaviour → needs backtest proof first.
  `A/B` = scoring experiment → ship only if HOLDOUT improves.
  `DATA` = DB cleanup / data pipeline.
  `DOC` = text / docs / cosmetic.
- **✅V** = verified by hand in the audit (not just agent claim).

```
[P0 bugs] --> [P1 fix sim] --> [P2 new baseline] --> [P3 align live] --> [P4 data] --> [P5 A/B] --> [P6 cosmetic]
```

---

## P0 — Bugs that make live signals wrong (do first)

- [x] **P0-1 RS vs Nifty off by one day** — `BUG` ✅V
  - Where: `src/analysis/market_regime.py:183`, `src/core/screener.py:419`
  - Problem: Nifty dates are IST; code converts to UTC → every date shifts back 1 day. Stock Nov 5 compared to Nifty Nov 6. RELIANCE RS +3.9 shown vs −5.2 correct.
  - Fix: `tz_localize(None)` (keep local date), no `tz_convert("UTC")`. Bust stale `regime:nifty` disk cache. Fix wrong comment at `screener.py:412`.
  - Test: IST-tz Nifty + tz-naive stock series → last dates equal, RS matches hand calc.

- [x] **P0-2 Off-hours scans skip delivery** — `BUG` ✅V
  - Where: `src/cli/scanning.py:434` (`if _market_open:`)
  - Problem: after 3:30pm / weekends every stock delivery=None → volume 0/10, bar 80→72, warning hidden.
  - Fix: always fetch delivery (DB-first already). Show the warning even when *all* stocks miss delivery.
  - Test: scan with market closed still passes delivery_pct.

- [x] **P0-3 Holiday list is 2025's list** — `BUG` ✅V
  - Where: `src/market/market_hours.py:23`
  - Problem: Oct 21/22, Nov 5, Aug 27 marked holiday but traded; real holidays (Oct 20, Sep 14, …) missing. Keys have no year.
  - Fix: real NSE 2026 list keyed by full date (`YYYY-MM-DD`). Consider data-driven check later.
  - Test: known trading days → open; known holidays → closed.

- [x] **P0-4 Pre/post market counted as "open"** — `BUG` ✅V
  - Where: `src/market/market_hours.py:111-117`
  - Problem: 9:00–9:15 and 15:40–16:00 → open → yesterday's finished candle dropped.
  - Fix: `is_market_open_simple()` = normal session only (9:15–15:30). Also only treat last bar as partial if its date == today.
  - Test: 9:05 → closed; 10:00 → open; last bar dated yesterday never dropped.

- [x] **P0-5 Today's partial candle still leaks during market hours** — `BUG` ✅V (dual-bar: finished=BUY, live=FORMING; see `docs/flow-changelog.md`)
  - Where: `src/core/screener.py:254, 378, 531, 535, 821` (+ ascending flag ~473)
  - Problem: only indicator row uses yesterday; price, guard, ADX, S/R, MACD, SMA slopes use today's half bar → scores drift intraday, differ from sim.
  - Fix: pass `completed_df` + `completed_row["Close"]` everywhere scoring/gates run.
  - Test: same inputs with an extra partial bar → identical score.

- [x] **P0-6 Pullback guard passes on NaN** — `BUG` ✅V (drop NaN rows first, then reject if still NaN)
  - Where: `src/core/scoring_swing.py:216-232`
  - Problem: NaN compare = False → all reject checks skipped → "uptrend intact".
  - Fix: reject if any of s50/s200/high_60/price is NaN.
  - Test: downtrend df with one NaN → guard False.

- [x] **P0-7 FII history saved under scan date** — `BUG` / `DATA` ✅V (NSE date key; old 58 rows wiped, backup deleted 2026-11-28)
  - Where: `src/data/fii_fetcher.py:51, 106-107, 139`
  - Problem: stores `date.today()` not NSE date → weekend rows, duplicates, NULL DII from cache path, "last 5 rows" spans 17 days.
  - Fix: store NSE `date`; skip if exists; cache full dict; window by date not row count; ignore if newest row >4d old.
  - Test: Sunday scan doesn't create Sunday row; cache hit keeps DII.

---

## P1 — Make the simulator honest

- [x] **P1-1 Sim reads regime + VIX one day ahead** — `SIM` (entries use `< day`; exits keep D's regime)
  - Where: `src/analysis/paper_trader.py:1336` (`<= day`), `:1323` (`== day`)
  - Fix: use `< day` (match entry at D−1 close).

- [x] **P1-2 Sim swing always uses large_cap stop/target caps** — `SIM` (mcap all modes, live rule mirrored, sim cache key bumped; 54/100 mid)
  - Where: `paper_trader.py:377, 459, 535`
  - Problem: live gives 54/100 nifty100 stocks mid-cap caps. CLAUDE.md "inert on nifty100" is false.
  - Fix: compute market cap (shares × price) for all modes in sim; same None handling as live.

- [x] **P1-3 One shared regime classifier** — `SIM` + `ALIGN` (`classify_regime`; live finished bar; bear ADX 25 after HOLDOUT tie)
  - Where: `market_regime.py:162` (bear ADX>25) vs `paper_trader.py:1512-1520` (ADX>20, different EMA adjust)
  - Problem: disagree on ~10% of days.
  - Fix: one pure function used by both. Pick rule via backtest.

- [x] **P1-4 Sim partial-candle check misfires on history** — `SIM` + live closed path (volume guess removed both; fired ~21% of days, 36/100 on 2026-11-13)
  - Where: `paper_trader.py:345-348`
  - Fix: history has no partial bars → always use last bar.

- [x] **P1-5 Breadth: same universe live + sim** — `SIM` (shared rule; live Nifty50 via IndexFetcher; sim in memory, no DB; live finished bar)
  - Where: `src/market/breadth.py:31-43` (stale hardcoded list), `paper_trader.py:1390-1442` (INSERT OR IGNORE first-writer)
  - Fix: both use current Nifty50 constituents; key `breadth_history` by universe or recompute.

- [x] **P1-6 Sim buys at yesterday's close (no gap)** — `SIM` — DONE 2026-11-27 (see flow-changelog; HOLDOUT 59/57.6%/+0.54% → 60/61.7%/+0.16%; near-stop 50.8% vs 63.6% WR, wins≈losses → not a gate yet)
  - Also measure: would "skip if live/open price within 1×ATR of stop" (live near-stop warning) have blocked losers or winners? If mostly losers → make it a gate.
  - Where: `paper_trader.py:285` (bars `< day`), `:873` (`entry_price=current_price` = D−1 close)
  - Problem: real entry is next open → gaps ignored → sim too hopeful.
  - Fix/test: entry at day-D open; measure "would a next-open check have blocked it?" win/loss split.

- [x] **P1-7 Stop "grace" (7 days) vs real broker stop** — `SIM` + `LIVE` — DONE 2026-11-27: grace 0 loses (₹−3.3k/3y); kept grace 7 + disaster stop 3% below SL (sim + tracker, `SL_GRACE_HARD_BREACH`=0.03). Worst trade −13.4% → −8.9%, HOLDOUT ₹2,993 → ₹2,975. Routine: day-1 broker SL at stop×0.97, day 8 → stop. Open nit: tracker `< 7` vs sim `<= 7` days.
  - Problem: sim ignores the stop for the first `SL_GRACE_DAYS`=7 days (`paper_trader.py` `_close_expired` `in_grace`;
    live `position_tracker` has the same grace). User routine places a real SL order on day 1 → broker fills it at once.
    So sim and real life disagree. P1-6 showed 32/75 stop exits filled below the stop (avg −2.83% extra) — likely
    price sinking past the stop during grace.
  - Measure: A/B `--sl-grace-days 0` vs 7 on 3y `--overfit-check`. Count grace-saved trades (stop touched in grace, later won) vs grace-cost.
  - Decide: if grace wins → user must NOT place the broker SL until day 8 (change routine + docs).
    If grace loses → set 0 in sim + position tracker.

---

## P2 — New honest baseline

- [x] **P2-1 Re-run 3y walk-forward after P0 + P1** — DONE 2026-11-27 → `data/sim_results/2026-11-27_swing_p2_honest_baseline.md`. TRAIN 169 / 59.2% / +0.36% / ₹+5,195 · HOLDOUT 60 / 61.7% / +0.16% / ₹+2,975 · full 233 / 59.7% / +0.27% / ₹+7,436, max DD ₹−8,933. Repeat run identical (noise 0). Run baseline + variant same day (window moves).
  - `btst simulate --indices nifty100 --period 3y --mode swing --overfit-check`
  - Save to `data/sim_results/` as new baseline. All later A/B compare to this, not to v40 numbers.

---

## P3 — Make live match what was validated (backtest first)

- [~] **P3-1 Universe: default swing = nifty100** — `ALIGN` — DEFERRED 2026-11-28 (user): keep live 250 (incl. midcap150). Midcap BUYs are untested in sim. Follow-up idea → P5-11 (cap-aware standards).
  - Where: `src/storage/profile.py:90,145` + profile DB row (250 stocks incl. midcap150)
  - Fix: mode-aware default, or warn when swing universe ≠ nifty100.

- [x] **P3-2 Hold tier: live always picks 15d, sim uses 10d** — `ALIGN` — DONE 2026-11-28: `SWING_HOLD_DAYS`=10 for live tiers + sim. A/B HOLDOUT 7d ₹+2,226 · 10d ₹+2,538 / 60.7% · 15d ₹−42 / 50.8%. Live check 39/39 → 10d.
  - Where: `screener.py:95` (`_smart_tiers`), `:312-323`
  - Fix: pin swing to 10d, or validate tier selection in sim first.

- [x] **P3-3 Delivery-missing bar lowering (swing)** — `ALIGN` — DONE 2026-11-28: swing removed from delivery normalization (bar stays 80/83/93). Live missing delivery 0/38 today. BTST live/sim still differ (noted).
  - Where: `screener.py:1035-1042` vs `paper_trader.py:1472`
  - Fix: match sim (drop swing from normalization), or add to sim + re-validate.

- [x] **P3-4 Re-entry cooldown dead in live** — `ALIGN` — DONE 2026-11-28: switched OFF (`SL_REENTRY_COOLDOWN_DAYS`=0) live + sim. A/B HOLDOUT 0d ₹+2,919 · 5d ₹+2,578 · 10d ₹+2,458; fires 1–2×/3y.
  - Where: `scanning.py:590-598`, `position_tracker.py:446`; sim hardcodes `5` (`paper_trader.py:225, 985`)
  - Fix: base cooldown on signal outcomes, or tell user it's inactive. Sim uses config constant. Don't count trailing/breakeven exits.

- [x] **P3-5 Weak-fundamentals gate: analyze yes, scan no** — `ALIGN` — DONE 2026-11-28: −10 removed for swing (scan + analyze); BTST unchanged; analyze still shows the info line.
  - Where: `scanning.py:428,436,512`, `screener.py:210-216`
  - Fix: pick one behaviour for both (sim skips it → likely drop from analyze). Update CLAUDE.md.

---

## P4 — Data cleanup

- [x] **P4-1 Purge 19 holiday "phantom" delivery days + guard** — `DATA` ✅V — DONE 2026-11-28: actually 38 days / 81,655 rows purged (backup deleted 2026-11-28 after baseline v2 confirmed); DATE1 check + NSE_HOLIDAYS skip in both bhavcopy loops.
  - Where: `src/data/delivery_history.py` (`bulk_refresh_delivery`, `bootstrap_bulk`)
  - Fix: skip date if NSE holiday or identical to prior day; one-time purge (backup DB first).

- [x] **P4-2 Symbol rename alias map** — `DATA` — DONE 2026-11-28: `SYMBOL_ALIASES` in delivery_history, lookups read old+new name. ICICILIFE baseline 23 → 799 days.
  - ICICIPRULI→ICICILIFE, LTIM→LTM, TATAMOTORS→TMPV, ZOMATO→ETERNAL.
  - Fix: alias map applied on lookup.

- [x] **P4-3 Live outcome tracker** — `BUG` — DONE 2026-11-28: trading days, stray resolved removed, upsert (no delete-all). Open nit: window includes signal-day bar (sim enters next open).
  - Where: `src/analysis/accuracy_tracker.py` (`update_outcomes`, `_save_signals:53`)
  - Fix: trading days not calendar days; remove stray `resolved = True`; upsert instead of delete-all.

- [x] **P4-4 Small data-path fixes** — `BUG` — DONE 2026-11-28 (all 6; see flow-changelog)
  - `bulk_refresh` non-200 on trading day → mark incomplete (`delivery_history.py:345,412`).
  - `fetch_meta_bulk` don't cache all-None meta (`client.py:279`).
  - Read bulk date once per scan; close connections (`delivery_history._get_conn`).
  - Drop fake zero-volume flat bars (e.g. 2026-01-15) in `fetch_ohlcv_bulk`.
  - Warn on `skipped_no_history > 0` for any universe size (`scanning.py:343`).
  - Staleness warning in scan (max last bar date, regime `is_stale`).

- [x] **P4-6 Live R:R fake-huge when live price near stop** — `BUG` (2026-11-16: R:R = tested finished-bar value; live R:R info line; <1×ATR noise warning)

- [x] **P4-5 Housekeeping** — `DATA` — DONE 2026-11-28: breadth_history dropped + file deleted, cache/stock_meta pruning each scan, VACUUM 131→80 MB.
  - Drop unused `breadth_history` table/rows + `src/data/breadth_history.py` (sim no longer uses it, P1-5).
  - Call `cache_store.cleanup()`; prune old `stock_meta`; VACUUM (120MB).

---

## P5 — Scoring experiments (A/B vs P2 baseline, one at a time)

- [ ] **P5-1 Uptrend counted 3–4×** (~39 free pts on every guard-pass stock → compression). Zero/reweight guard-guaranteed points in pullback mode.
- [ ] **P5-2 RSI dip band 40–52 wrong** (real MA-touch median RSI 55; turn-up fires 4%). Try 45–58 + 1–2 bar slope.
- [ ] **P5-3 Momentum vs range-position contradict** (−4 on 33% of MA-touch days). Use ATR distance to MA in pullback mode.
- [ ] **P5-4 Dead branches**: hammer never scores, RSI<40 penalty, ADX<12 relax vs floor 20.
- [ ] **P5-5 VIX −10 applied after signal decided** (cosmetic). Move before signal type or drop.
- [ ] **P5-6 Earnings window capped at 7d on 15d hold.**
- [x] **P5-8 Bear/sideways bar size** — REJECTED 2026-11-16 (pre-P2, after P1-1/P1-2). `--bear-adj 12` vs 18, nifty100 3y swing: HOLDOUT identical (60 trades, 56.7%, ₹3,305 vs ₹3,306); TRAIN 170→171, WR 58.2→57.9, P&L −₹320. Inert — pullback guard (rising SMA50/200, RS>0) already blocks bear days; bar size isn't the lever. Keep +18.
- [x] **P5-9 Bull bar stricter than sideways** — REJECTED 2026-11-16 (pre-P2). `MIN_CONFIDENCE_SWING=70` vs 80 (nifty100 3y swing): HOLDOUT 66 tr 54.5% +0.10% ₹3,102 vs 62 tr 56.5% +0.16% ₹3,363; TRAIN 215 vs 176 tr, WR flat 59.1%, avg ret 0.87 vs 0.95%. Extra trades marginal. Caveat: env also lowers sideways threshold-path (base+8), not bull-only. Keep 80 (old May-02 proof was breakout-era; now re-checked on pullback).
- [x] **P5-10 Near-stop entry gate** — REJECTED 2026-11-28. A/B (nifty100 3y, same day), skip entry within N×ATR of stop: off TRAIN 170/58.2%/₹+3,889 · HOLDOUT 63/61.9%/₹+2,919 | 1.0× TRAIN 137/64.2%/₹+4,369 · HOLDOUT 52/61.5%/₹+1,807 | 0.75× ₹+255 / ₹+2,089 | 0.5× ₹+3,786 / ₹+1,936. 1.0× helps TRAIN but loses HOLDOUT (−₹1.1k) → doesn't generalize (capital reshuffle, same lesson as A1: band tables don't predict removal). Switch `NEAR_STOP_GATE_ATR` kept, default 0 (off). Live ⚠ warning stays info only. Original note: Bought within 1×ATR of stop at the open: 67 trades 47.8% WR −0.32% ₹−1,101 vs normal 166 / 64.5% / +0.51%. A/B: skip these entries (live: turn the ⚠ near-stop warning into a block; sim: reject in `_try_open_tier`).
- [ ] **P5-11 Cap-aware standards (user idea 2026-11-28)**: separate rules for large vs mid caps (e.g. own confidence bar, stop/target width, maybe own weights). Step 1: sim swing on nifty100 + midcap150 vs P2 baseline, split results by cap. Step 2: tune mid-cap knobs only if mid caps lose. Closes P3-1.
- [ ] **P5-7 Sector map fallbacks wrong** (~40% via coarse sector; NBFC→Bank index, restaurants→Auto).

---

## P6 — Cosmetic / docs

- [ ] Sideways banner says "WATCH" but BUY possible (`scanning.py:285`).
- [ ] `-c` help says swing default 70 (real 80).
- [ ] `effective_capital` unused; profile capital `123456` placeholder; `default_holding_days=30`.
- [ ] Absolute DB/data paths (relative now → wrong dir = empty DB).
- [ ] Watchlist per-symbol days always overwritten (`scanning.py:156`).
- [ ] Earnings fetched twice / extra yfinance calls; lock `_fetch_calendar`.
- [ ] F&O expiry now Tuesday (`events_calendar.py:100-123`); RBI/Fed dates 2026-only.
- [ ] Stale docstrings (`scoring_swing.py`, `config.py:117,194`) + CLAUDE.md (PCR ±5, FII "penalty", nifty100 mcap "inert", swing weights).
- [ ] Bullish engulfing too loose (`scoring_swing.py:540`); EMA `adjust` inconsistency.

---

## Done already (uncommitted)

- [x] Header shows real BUY bar (`_helpers.py`, `scanning.py`).
- [x] Near-miss "Closest" list when no signals.
- [x] (pre-existing) `_blocker_label` gate-label fixes.
