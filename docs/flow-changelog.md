# Flow Changelog — live scan / analyze

What changed in **how signals are made** (not scoring weights). Newest first.
Use this when a scan result looks odd: find the date, see what the flow did then.

Format per entry: **What** · **Why** · **Where** · **How to spot it in output** · **How to undo**.

---

## 2026-11-28 — Code-review fixes (live + sim)

Independent review of all P0–P4 work: no Critical, 4 Important (all fixed), Minors mostly fixed.

**Important**
1. **Sim NaN bars → fake trades.** `_close_expired` exited at a NaN close when a symbol had no bar that day
   (recorded as `outcome="loss"`, return NaN); entry bought on a day the stock didn't trade. Now: `_valid_bar` — no real
   bar → keep the position / reject entry (`no_bar_on_entry_day`); `_force_close` uses the last valid close.
2. **Delivery refresh retry loop.** Any old 404 (e.g. a 2027 holiday not in `NSE_HOLIDAYS`) blocked `last_refresh`
   forever. Now only missing files ≤ `_RETRY_RECENT_DAYS` (7) old are retried. New test fails from Jan 1 if the current
   year has no NSE holiday list.
3. **Evening delivery drift.** Evening scans scored bar D with D-1 delivery (sim uses D). Now: refresh fetches today's
   bhavcopy after 18:00 (no network when up to date — replaces the once-per-day skip); live delivery + z-score use the
   scored bar's date (`market_hours.expected_last_bar`); before the file is out → previous day + ℹ "re-scan later" line.
4. **Live sizing near/below stop.** Dual-bar entry (live price) near the stop gave max size; below the stop gave a
   mirrored fake stop. Now `_sizing_stop_pct`: risk ≥ 1×ATR (smaller size), at/below stop → no size + ⚠ line; the table
   shows the real tested stop and real max loss.

**Minor**: same-day sim close extracted to `_close_same_day` (real test replaces a source-text test); `_SIM_FLOW_VERSION`
appended to the cache hash directly; `entry_dip_pct` measured from the signal close again; FII stored once per watchlist
scan (was per stock); alias lookups prefer the current name's row; CLAUDE.md retention/known-diff lines fixed.
Not changed (noted): breadth double `swaplevel`, signal_records has no UNIQUE(symbol,date,days,mode), FORMING-only
signals show live confidence.

**Where**: `src/analysis/paper_trader.py`, `src/data/delivery_history.py`, `src/core/screener.py`,
`src/market/market_hours.py`, `src/cli/scanning.py`. Tests in `test_paper_trader.py`, `test_delivery_phantom.py`,
`test_scanning_cli.py`, `test_market_hours.py`.

---

## 2026-11-28 — Delivery retention 2y → 4y (a live scan was deleting sim data)

**What**: `_DELIVERY_RETENTION_DAYS` 730 → **1460**. Restored the pruned rows (< 2024-11-28) from the phantom backup (since deleted) and re-ran the phantom purge on them (19 more holiday copies removed).
DB now 2023-08-30 → 2026-11-27, 800 trading days, 0 phantom days.

**Why**: `bulk_refresh_delivery` (runs on every live scan) prunes rows older than the retention window. At 2y it
deleted the first ~15 months of the 3y sim window → sim TRAIN silently lost delivery data (171 → 131 trades,
₹+3,474 → ₹−132). Found by an A/B that ruled out the P4-4d fake-bar change (132 vs 131 trades).

**Where**: `src/data/delivery_history.py`. Test: `tests/test_delivery_phantom.py::test_retention_covers_3y_sim`.

**How to spot**: `SELECT MIN(date) FROM delivery_history` ≈ today − 4y (or the first bootstrap date).

---

## 2026-11-28 — P4-5 Housekeeping (data)

**What**: `run_housekeeping(vacuum)` in `src/storage/database.py`: drops the unused `breadth_history` table
(sim computes breadth in memory since P1-5), deletes `cache` rows older than 400 days (some fallbacks use a 1y
stale cache), deletes `stock_meta` rows older than 30 days. Scan runs it each time without VACUUM.
`src/data/breadth_history.py` deleted; schema no longer creates the table.
One-off VACUUM: DB 131 MB → 80 MB. Backup deleted 2026-11-28 (redundant: same data as the live DB).

**Where**: `src/storage/database.py`, `src/cli/scanning.py`. Tests: `tests/test_data_paths.py::TestHousekeeping`.

**Undo**: git restore `src/data/breadth_history.py` (table recreates empty).

---

## 2026-11-28 — P4-4 Small data-path fixes (live + sim data)

**What**
- (a) `bulk_refresh_delivery`: HTTP non-200 or network error on a trading day → `any_incomplete` → retried next
  scan (was: day silently lost forever once `last_refresh` moved on).
- (b) `fetch_meta_bulk`: all-None meta (rate-limited yfinance) not cached for the day.
- (c) `delivery_history._get_conn` is a context manager that always closes (leaked one connection per lookup);
  tables created once per path; `get_latest_bulk_date` cached 5 min (was one DB read per stock), reset by refresh/bootstrap.
- (d) Holiday placeholder bars (O=H=L=C, volume 0 — e.g. 2026-01-15) dropped: `drop_fake_bars` in live bulk + single
  fetch, `blank_fake_bars` in sim (`run`) and live breadth. `_SIM_FLOW_VERSION` 3 → 4.
- (e)+(f) Scan always prints: stocks with no price history (any universe size), stale prices (newest bar older than
  the expected last trading day), regime cached fallback (`is_stale`). Was debug-only / missing.

**Where**: `src/data/delivery_history.py`, `src/data/client.py`, `src/data/stock_fetcher.py`,
`src/analysis/paper_trader.py`, `src/market/breadth.py`, `src/cli/scanning.py` (`_expected_last_bar`, `_scan_health_lines`).
Tests: `tests/test_data_paths.py`, `tests/test_delivery_phantom.py::TestBulkRefreshMissingDay`, `tests/test_scanning_cli.py`.

**How to spot**: yellow ⚠ lines under the scan header (e.g. "No price history for 1/4 stocks").

**Undo**: git revert per file.

---

## 2026-11-28 — P4-3 Live outcome tracker fixes (live)

**What** (`AccuracyTracker.update_outcomes` / `_save_signals`)
- Hold = N **trading** days after the signal day (was N calendar days → weekends ate the hold;
  bars past the hold could resolve a signal). Expired exit = close of the Nth trading day.
- Removed the stray `resolved = True`: an all-NaN window used to print a bogus status and count as resolved.
  Now it stays pending and is retried.
- `_save_signals` upserts by id. Removed `DELETE FROM signal_records WHERE source='live'` — a failed or partial
  load (self._signals = []) wiped all live history on the next save.

**Real check**: 2 overdue pending signals resolved (M&MFIN hit_stoploss −4.0%, JSWSTEEL expired +0.38% on
2026-09-10 = signal + 15 trading days); all 4 live rows kept.

**Where**: `src/analysis/accuracy_tracker.py`. Tests: `tests/test_accuracy_tracker.py`
(`TestOutcomeTradingDays`, `TestSaveSignalsUpsert`; 2 expired tests now give N bars after the signal day).

**Known, not changed**: the window still includes the signal day's own bar (scan after close → that bar is
before entry). Sim enters at the next open. Small; candidate for a later fix.

**Undo**: git revert of the file.

---

## 2026-11-28 — P4-2 Renamed stocks read their old name's delivery history (live + sim)

**What**: `SYMBOL_ALIASES` in `src/data/delivery_history.py` (ICICILIFE←ICICIPRULI, LTM←LTIM,
TMPV←TATAMOTORS, ETERNAL←ZOMATO). All 6 delivery lookups use `symbol IN (new, old)`. Stores still
write under the real name. Add new renames to the map.

**Why**: history was split at the rename → new names had a short baseline (ICICILIFE only 23 days) and
the sim saw "no delivery" before each rename date (0 delivery pts).

**Where**: `src/data/delivery_history.py` (`SYMBOL_ALIASES`, `_names`). Tests: `tests/test_delivery_phantom.py::TestSymbolAliases`.

**How to spot**: `get_historical_delivery("TMPV", <2025 date>)` returns a value.

**Undo**: empty `SYMBOL_ALIASES`.

---

## 2026-11-28 — P4-1 Holiday "phantom" delivery days purged + guard (live + sim data)

**What**
- One shared parser `_parse_bhavcopy` for `bulk_refresh_delivery` (live) and `bootstrap_bulk` (sim).
  It rejects a whole file whose `DATE1` column is for another day.
- Both loops skip weekends **and** known `NSE_HOLIDAYS` (`_skip_date`).
- `find_phantom_delivery_days` / `purge_phantom_delivery_days(dry_run)`: dates ≥99% identical to the previous date.
- One-time purge: **38 dates / 81,655 rows** deleted (2023-09-19 … 2026-11-24: Christmas, Republic Day,
  Diwali, Holi …). Backup deleted 2026-11-28 after baseline v2 confirmed the data.

**Why**: NSE used to serve the previous day's file on holiday URLs → exact copies stored as real days.
That double-counted a day in the 60-day delivery baseline (z-score mean/std skewed). Today NSE returns 404
on holidays, but the guard keeps it from coming back.

**Where**: `src/data/delivery_history.py`. Tests: `tests/test_delivery_phantom.py`.

**How to spot**: `find_phantom_delivery_days()` returns `[]`.

**Undo**: none (backup deleted after verification); re-download bhavcopy to rebuild.

---

## 2026-11-28 — P3-5 Weak-fundamentals −10 removed for swing (live)

**What**: the "fundamentals ≤ 1/5 → −10 confidence" penalty now applies to BTST only.
Swing no longer gets it in scan or analyze. `btst analyze` still prints the Fundamentals line (info).

**Why**: random behaviour. Swing scan never fetched fundamentals (penalty never fired); analyze used
cache-only (fired only if cached, e.g. on the 2nd analyze); sim can't apply it (no history).
Same stock → different confidence by command. Untested.

**Where**: `src/core/screener.py` (`_generate_signal_from_df`, weak-fundamentals block).
Tests: `test_signal_pipeline.py::TestWeakFundamentalsSwing`.

**How to spot**: swing reasoning never shows "Weak fundamentals … −10pts".

**Undo**: restore `eff_mode in ("btst", "swing")`.

---

## 2026-11-28 — P3-4 Re-entry cooldown switched OFF (live + sim)

**What**: `SL_REENTRY_COOLDOWN_DAYS` 5 → **0**. Sim reads the config (was hardcoded 5, new `_in_cooldown`).
`PositionTracker.get_recently_stopped_symbols` returns nothing when days <= 0. Code kept.

**Why**: 3y nifty100 A/B (same day): 0d TRAIN 170 / ₹+3,838 · HOLDOUT 63 / ₹+2,919;
5d ₹+3,646 / ₹+2,578; 10d ₹+1,984 / ₹+2,458. Rule fires 1–2× in 3y; no benefit. Live version was dead
(needs logged positions; user has 0) and wrongly blocked after trailing/breakeven profit exits.

**Where**: `config.py`, `src/analysis/paper_trader.py` (`_in_cooldown`), `src/trading/position_tracker.py`.

**How to spot**: no "⛔ SL cooldown" footer line in scans.

**Undo**: env `SL_REENTRY_COOLDOWN_DAYS=5` (live then still needs logged positions + counts trailing exits).

---

## 2026-11-28 — P3-3 Swing BUY bar no longer lowered when delivery is missing (live)

**What**: `_compute_effective_threshold` delivery normalization now BTST only. Swing bar stays
80 (bull) / 83 (sideways) / 93 (bear) whether or not delivery % is available. Was: swing bull 80 → 72,
sideways/bear lowered by regime credit (0.6 / 0.3).

**Why**: sim never lowered the swing bar (only btst+bull) → live BUYs at 72–79 were untested.
Missing delivery = those 10 swing volume points are just missing (same as sim).

**How often**: rare since P0-2 (delivery fetched any hour) — live check 2026-11-28: missing 0/38.

**Where**: `src/core/screener.py` (`_compute_effective_threshold`). Tests: `test_scoring_swing.py`
(`test_swing_no_delivery_keeps_bar`, threshold equal per regime); `test_coverage_gaps.py` ranking test
now sets `delivery_available=True` (was leaning on the old 72 bar by accident).

**How to spot**: a swing stock with delivery "N/A" needs the full bar for BUY.

**Undo**: restore `mode in ("btst", "swing")` + the swing `max_achievable` branch.

**Note**: BTST live vs sim still differ (live: all regimes with credit; sim: bull only). Out of swing scope.

---

## 2026-11-28 — P3-2 Live swing pinned to the 10-day hold (live)

**What**: new `config.SWING_HOLD_DAYS` (10). Live swing tries only this tier (was 7/10/15 ranked by
confidence/threshold × R:R). Sim + scan CLI default holding days read the same value.
Auto mode tiers unchanged. `--holding-days N` + exact days still override by hand.

**Why**: live picked 15d on 37/40 stocks (all 3 tiers share the "medium" threshold, and a longer hold
= bigger target = bigger R:R → always won the rank). Sim tested 10d. 3y nifty100 A/B (same day):
| Hold | TRAIN | HOLDOUT |
|---|---|---|
| 7d | 168 / 60.7% / ₹−989 | 59 / 61.0% / ₹+2,226 |
| **10d** | 169 / 58.6% / ₹+4,155 | 61 / 60.7% / ₹+2,538 |
| 15d | 161 / 47.8% / ₹+416 | 63 / 50.8% / ₹−42 |
15d target too far → price bounces but rarely reaches it.

**Where**: `config.py`, `src/core/screener.py` (`_smart_tiers`), `src/cli/scanning.py` (scan + simulate defaults).

**How to spot**: swing signals show 10d hold; targets ≈ 2/3 of before (HDFCBANK 5.4% → 3.6%), R:R lower,
a few borderline BUYs may become HOLD.

**Undo**: `SWING_HOLD_DAYS` env var, or restore `[7, 10, 15]` in `_smart_tiers`.

---

## 2026-11-27 — P1-7 Grace "disaster stop" at 3% below SL (sim + live tracker)

**What**
- Sim: during the 7-day stop grace, sell if the day's low reaches `stop × (1 − 3%)`
  (gap below it → sell at open). Status stays `hit_stoploss`; trade flag `grace_disaster=True`.
  Param `PaperTrader(grace_disaster_pct=…)`, CLI `btst simulate --grace-disaster-pct N` (<=0 = off).
- Config: `SL_GRACE_HARD_BREACH` 0.08 → **0.03**, `SL_GRACE_SOFT_BREACH` 0.03 → **0.015**.
  Live `position_tracker` reads the same values → EXIT advice at 3% below stop during grace (was 8%).
- Grace length unchanged (7d).

**Why**: user routine placed the broker stop on day 1, but the sim ignored the stop for 7 days → mismatch.
3y nifty100 swing:
| Stop rule | 3y P&L | TRAIN | HOLDOUT | Worst | < −8% |
|---|---|---|---|---|---|
| Grace 0 (day-1 stop) | ₹−3,321 | ₹−2,308 | ₹−65 | −8.3% | 1 |
| Grace 7, no net | ₹+7,555 | ₹+5,304 | ₹+2,993 | −13.4% | 7 |
| Grace 7, net 8% | ₹+6,195 | ₹+3,893 | ₹+2,993 | −12.9% | 9 |
| Grace 7, net 5% | ₹+6,896 | ₹+4,858 | ₹+2,729 | −11.6% | 10 |
| **Grace 7, net 3%** | ₹+6,299 | ₹+4,058 | ₹+2,975 | **−8.9%** | **3** |
Day-1 stop loses money (pullbacks dip below stop then recover). 8% net too deep (≈ −12% from entry).
3% cuts the tail, HOLDOUT unchanged, cost ≈ run-to-run noise.

**New user routine**: day 1 broker SL at signal stop × 0.97 → day 8 move it to the signal stop.

**Where**: `config.py`, `src/analysis/paper_trader.py` (`__init__`, `_close_expired`, `_record_closed`),
`src/cli/scanning.py` (`--grace-disaster-pct`), `src/trading/position_tracker.py` (unchanged code, new values).

**How to spot**: `btst positions` shows EXIT once price is >3% below stop during grace; sim trades with `grace_disaster`.

**Known small gap**: tracker grace is `days_held < 7`, sim is `days_held <= 7` (one day apart).

**Undo**: env `SL_GRACE_HARD_BREACH=0.08 SL_GRACE_SOFT_BREACH=0.03`; sim `--grace-disaster-pct 0`.

---

## 2026-11-27 — P1-6 Sim buys at day-D open (gap risk) + honest gap fills (sim only)

**What**
- Signal still decided on D-1's finished bar. Buy price = **day D Open** (was D-1 close).
  Stop/target stay the rupee levels the signal printed (what the user places live).
- Morning check (user routine) in sim: open <= stop → skip (`gap:below_stop`), open >= target → skip (`gap:above_target`).
- Position size + `entry_dip_pct` use the open. Missing Open → D-1 close, counted (`open_missing`).
- Day D's own bar now checked for exits (was skipped; new entries first checked on D+1).
- Gap fills: open below stop → sell at open (worse); open above target → sell at open (better).
  Was: always filled exactly at the stop/target even when the whole bar was past it.
- New measure (not a gate): `near_stop_open` = bought within 1×ATR of stop. Report table
  "Entry at Open: near stop vs normal". `_SIM_FLOW_VERSION` 2 → 3.

**Why**: sim was too hopeful — no overnight gap, impossible stop fills.

**Numbers** (nifty100 3y swing, `--overfit-check`, same code with P1-6 patched off vs on):
| | Trades | WR | Avg ret | P&L |
|---|---|---|---|---|
| TRAIN before | 168 | 58.9% | +0.98% | ₹+14,734 |
| TRAIN after | 165 | 59.4% | +0.39% | ₹+5,236 |
| HOLDOUT before | 59 | 57.6% | +0.54% | ₹+5,422 |
| HOLDOUT after | 60 | 61.7% | +0.16% | ₹+2,993 |

Full 3y after: 230 trades, 60.0%, +0.31%, ₹+7,855. Where the money went:
- Entry gap: open is on average +0.32% above the signal close (median +0.27%) → pay more every trade.
- Stop gap-through: 32/75 stop exits filled below the stop, avg 2.83% extra loss.
  Likely made worse by the 7-day stop grace (price sinks past stop unseen) → P1-7.
- Only 2 trades skipped by the morning check; 10 targets hit on the buy day.
- Near-stop split: 65 trades 50.8% WR +0.07% (₹+1,096) vs normal 165 trades 63.6% +0.40%.
  Wins ≈ losses (33/32) → NOT a gate yet; worth an A/B later.

**Where**: `src/analysis/paper_trader.py` (`_entry_fill`, `_stop_exit_price`, `_target_exit_price`,
`_near_stop`, `_try_open_tier`, `_close_expired`, `run` `new_today`, `_gap_stats`), `src/cli/scanning.py` (table).

**How to spot**: sim entry prices = D's Open; new rejection rows `gap:*`; new report table.

**Undo**: `_entry_fill` → return `(fallback_close, "open")`; exit helpers → return the level; drop the `new_today` block.

**Also fixed (P1-5 bug)**: `breadth_series` crashed with ZeroDivisionError on a date with no valid
symbol (bool+NaN frame = object dtype → int/0). Counts now float, zero-valid dates dropped.

---

## 2026-11-16 — P1-5 Breadth: one rule, live Nifty50 names, finished bar (live + sim)

**What**
- Shared `breadth_series` / `breadth_pct` / `breadth_penalty` in `src/market/breadth.py`.
- Names = current Nifty50 via `IndexFetcher` (live NSE each scan → 7d cache → 1y stale → fallback list).
  Old hardcoded breadth list deleted; `NIFTY50_FALLBACK_SYMBOLS` refreshed to NSE 2026-11-16.
- Live: today's forming bar dropped (finished bar only).
- Sim: downloads Nifty50 names too, breadth in memory per run (day D = last bar before D).
  No more `breadth_history` DB read/write (old rows left; purge in P4-5).

**Why**: live list 7/50 stale (TATAMOTORS, WIPRO, INDUSINDBK… in; TMPV, BEL, ETERNAL, JIOFIN… missing);
sim used its own universe (nifty100) and DB "first run wins"; live breadth moved intraday.
Sim since Sep: old DB vs new avg 4.1pp off, max 13pp, penalty level changed on 7/50 days.

**Where**: `src/market/breadth.py`, `src/data/index_fetcher.py`, `src/analysis/paper_trader.py`
(`run`, `_fetch_data(extra=)`, `_precompute_breadth`, breadth penalty).

**How to spot**: breadth line stable during the day; sim fetch includes Nifty50 names (new OHLCV cache key).

**Known bias**: today's Nifty50 applied to past dates (survivorship, small).

**Undo**: git revert of the files above.

---

## 2026-11-16 — P1-4 Low-volume "partial candle" guess removed (live + sim)

**What**
- A bar is "forming" ONLY if the session is open and the bar is dated today (P0-4/P0-5 rule).
  The old fallback "volume < 60% of 20d avg → partial, use day before" is gone.
- Sim: always scores the last bar (D−1). `_SIM_FLOW_VERSION` → 2 (old cached signals ignored).
- Live, 15:30–16:00 with a low-volume today bar: info line "volume may still be updating — re-scan after 4pm". Never drops.

**Why**: history/finished bars are never partial. The guess fired on ~21% of days (20 stocks, 3y) and
on 36/100 nifty100 stocks for Fri 2026-11-13 → evening/weekend scans and the sim scored those on the
day before while entering at the latest close.

**Where**: `src/core/screener.py` (`_detect_partial_candle`, `_volume_may_be_updating`, `_signal_dual_bar`,
`_generate_signal_from_df`), `src/analysis/paper_trader.py` (`_try_open_tier`).

**How to spot**: evening scan `scored_bar_date` = last trading day for every stock; sim numbers shift.

**Undo**: restore volume fallback in `_detect_partial_candle` + sim `is_partial`.

---

## 2026-11-16 — Live R:R = tested (finished-bar) value; near-stop noise warning

**What**
- During market hours `risk_reward_ratio` keeps the finished-bar (tested) R:R. It was recomputed from
  the live price against the finished bar's stop/target.
- New info line: "R:R at live price ₹X: 1:Y".
- New ⚠ when live price is within 1×ATR of the stop (1% if ATR missing). Warning only — never blocks.

**Why**: ABB fell −2.7% intraday to ₹14–35 above its SMA50-anchored stop → live R:R 1:19.8 / 1:50
(tiny risk, huge reward). Fake number; normal daily noise hits a stop that close.

**Where**: `src/core/screener.py::_merge_dual_bar`.

**How to spot**: R:R stops jumping intraday; "R:R at live price" + "noise can hit it" lines.

**Undo**: restore `out.risk_reward_ratio = (tgt - live) / (live - sl)` in `_merge_dual_bar`.

---

## 2026-11-16 — P1-3 One shared regime rule (live + sim) — LIVE CHANGE

**What**
- New pure `classify_regime(df)` in `market_regime.py`; live `RegimeDetector._detect` and sim
  `PaperTrader._calc_regime` both call it. Old duplicate rules removed.
- Live classifies on the **finished bar** (today's forming bar dropped in market hours, same as P0-5).
  Live Nifty price still shown in the header — display only, never used to classify.
- EMAs `adjust=False` for both (live was `adjust=True` on 1y → EMA200 unsettled). Live fetch 1y → 2y.
- Config `REGIME_BULL_ADX_MIN=25`, `REGIME_BEAR_ADX_MIN=25` (sim bear was 20).

**Why**: live and sim disagreed (bear ADX 25 vs 20, EMA math, live intraday price let regime flip mid-day).
A/B bear ADX 20 vs 25 (nifty100 3y swing): HOLDOUT tie (60 tr 56.7% ₹3,306 vs 62 tr 56.5% ₹3,363),
TRAIN 57.4%→58.6% → 25. New rule == old sim rule on all 1,186 Nifty days (at ADX 20).
Run-to-run sim noise seen: ±1 trade / ±₹1.2k TRAIN.

**Where**: `src/analysis/market_regime.py` (`classify_regime`, `_finished_bars`, `_detect`),
`src/analysis/paper_trader.py::_calc_regime`, `config.py`.

**How to spot**: live regime no longer changes during the day; header Nifty can differ from the close
used. Sim: a few more sideways (vs bear) days.

**Undo**: `REGIME_BEAR_ADX_MIN=20` env for old sim rule; revert `_detect` for old live behaviour.

---

## 2026-11-11 — P1-2 Sim: real market-cap caps for swing/btst (sim only)

**What**
- Sim computes market cap (shares × price, same formula as live) for **all** modes. Was long-only →
  swing/btst always `None` → large-cap target/SL caps.
- Target/SL cap category = exact copy of live rule (`_target_cap_category`: ≥₹2T large, else mid; None → mid).
- `_SIM_FLOW_VERSION` added to sim signal-cache key → old cached signals (market_cap=None) ignored.

**Why**: live already gives mid-cap caps (10d: target 12% vs 8%, wider SL cap) to 54/100 nifty100
stocks; sim gave all 100 large-cap caps → v40 validation ran on caps live never uses.

**Where**: `src/analysis/paper_trader.py` (`_sim_market_cap`, `_target_cap_category`, `_try_open_tier`,
`_scoring_config_hash`). Live untouched.

**How to spot**: sim mid-cap trades show wider targets/stops; first sim run re-scores (cache miss, slower).

**Undo**: `_target_cap_category` → always "large_cap"; or revert `_mktcap` to long-only.

---

## 2026-11-11 — P1-1 Sim: entry regime + VIX no longer peek at day D (sim only)

**What**
- Sim entries on day D use regime + VIX from bars **before D** (D−1 close = when entry is decided).
- Sim exits keep D's regime (regime exit fills at D's close → fair).
- `_regime(..., include_today=False)` for entries; `_get_vix` = last close `< day`.

**Why**: regime used `<= day`, VIX used `== day` → sim knew D's close before buying at D−1 close.
Too hopeful backtests. Real Nifty 2y: regime changed on 35/488 days (7.2%), VIX gate on 23 days.

**Where**: `src/analysis/paper_trader.py` (`_regime`, `_get_vix`, day loop in `run`). Live untouched.

**How to spot**: sim trade counts/WR shift slightly vs older runs → compare only to P2 baseline.

**Undo**: `_regime` default + loop back to `<= day`; `_get_vix` back to `== day`.

---

## 2026-11-10 — P0-7 FII history keyed by NSE trade date + history reset

**What**
- `store_fii_today` saves under NSE's own date from the API (`"09-Nov-2026"` → `2026-11-09`),
  not the scan date. Unparseable date → not stored.
- In-memory cache keeps the full result (FII + DII + date); cache hits used to drop DII.
- `get_fii_signal` reads rows by date window (last `lookback+3` calendar days), not
  "last N rows". Newest row older than 4 days → neutral (no warning from stale data).
- **DB:** all 58 old `fii_history` rows deleted (scan-date keyed, often a day off — e.g.
  DB Nov 9 = −0.25 vs NSE Nov 9 = +7212). Backup deleted 2026-11-28.
  Fresh start: first correct row `2026-11-09  7212.22 / −7172.53`.

**Why**: weekend/holiday rows, copied rows, NULL DII, 5-row window spanning 17 days.

**Where**: `src/data/fii_fetcher.py`. Tests: `tests/test_fii_fetcher.py`.

**Effect**: FII is a caution line only (swing) — no score change. Streak warnings need
~5 trading days of new history (≈ 2026-11-16).

**Undo**: restore the table from the backup DB (data was wrong — not recommended).

---

## 2026-11-10 — P0-6 Pullback guard NaN-safe

**What**: `pullback_uptrend_guard` drops rows with NaN Close/High, then rejects if fewer than
221 bars remain, price is NaN, or SMA50/SMA200/60d-high is NaN.

**Why**: NaN compares are always False → every reject check was skipped → "uptrend intact"
for any stock with one bad row in the last 200 bars (falling knives let through).
Real data (nifty100, 3y): 2 NaN rows, SOLARINDS + SIEMENS on 2026-01-15 → their guard
was blind for ~200 trading days after.

**Where**: `src/core/scoring_swing.py::pullback_uptrend_guard`. Shared by live + sim, so
**sim results can shift slightly** for those 2 stocks (Jan–Nov 2026). Captured in P2 baseline.

**How to spot it**: reason `pullback guard: SMA50/SMA200 unavailable (NaN)` or
`no valid price`.

**Undo**: remove the `dropna` + NaN checks at the top of the guard.

---

## 2026-11-10 — P0-5 Dual-bar scoring (finished bar decides BUY, live bar = FORMING)

**What**
- During market hours (9:15–15:30 IST, last bar dated today) each stock is scored **twice**:
  1. **Finished bars only** (today's bar removed, Stock rebuilt from the last finished bar)
     → decides `signal_type` + `confidence`. Same data the sim sees.
  2. **Full data incl. today's live bar** → only sets `forming` / `forming_confidence`.
- Result = finished-bar signal, plus:
  - `current_price` + `suggested_entry` = **live price**.
  - `risk_reward_ratio` recomputed from live entry vs the finished-bar stop/target.
  - ⚠ warning lines (info only): down ≥3% today, broke below SMA50 today,
    live price at/below stop or at/above target.
  - `forming=True` if live bar passes BUY but finished bar doesn't → shown as **FORMING**
    list in scan (cyan). Not saved to accuracy tracker. Not a tested BUY.
- Outside market hours: unchanged single path (`scored_bar_date` still filled).
- **Nothing is blocked by today's move.** A finished-bar BUY stays BUY.

**Why**
- Before: only the indicator row used yesterday's bar; price, pullback guard, ADX, S/R,
  52w, flags, stop/target used today's half bar → score drifted intraday and differed from sim.
- Replay of Mon 2026-11-09 11:00 on 99 nifty100 stocks: old code score ≠ evening-scan score
  for **52/99** (up to 34 pts). New code: **0/99**.

**Where**
- `src/core/screener.py`: `_has_forming_bar`, `_stock_from_finished_bar`, `_merge_dual_bar`,
  `BTSTScreener._signal_dual_bar` (entry point for `analyze`, `scan`, bulk scan);
  `assume_complete` flag on `_best_tier_signal` / `_generate_signal_from_df`.
- `src/core/models/signals.py`: new fields `scored_bar_date`, `forming`, `forming_confidence`.
- `src/cli/scanning.py`: `_forming_lines`, `_live_warning_lines`, FORMING + "Today's move" sections.
- Tests: `TestDualBarScoring`, `TestMergeDualBar` (`tests/test_signal_pipeline.py`),
  `TestFormingDisplay` (`tests/test_scanning_cli.py`).

**How to spot it**
- Reasoning line: `Scored on finished bar YYYY-MM-DD (today's bar still forming)`.
- Scan footer: `ℹ Market open — scores use the finished bar of …; entry uses the live price.`
- `FORMING (n)` list; `Today's move (live, info only)` list under BUY table.

**Cost**: market hours only, scoring runs twice per stock (~2× CPU in scoring step).

**Undo**: in `_signal_dual_bar`, make it always take the `not _has_forming_bar` branch.

---

## 2026-11-09 — P0-4 Pre/post market no longer "open"; last bar dropped only if dated today

**What**
- `is_market_open_simple()` = normal session only (9:15–15:30). Pre-market (9:00–9:15) and
  post-market (15:40–16:00) count as closed. `is_market_open()` (detailed) unchanged.
- Partial-candle rule (`_detect_partial_candle`): drop last bar as "forming" only if market
  open **and** last bar dated today (IST). Low-volume fallback unchanged.

**Why**: 9:20 scan on data cached before today's first print dropped yesterday's finished bar
→ scored on the day before yesterday.

**Where**: `src/market/market_hours.py`, `src/core/screener.py::_detect_partial_candle`.
Side effect: futures premium (BTST) also skips pre/post market.

**Undo**: revert `is_market_open_simple` to `is_market_open()["is_open"]`.

---

## 2026-11-08 — P0-3 Real NSE 2026 holiday list

**What**: `NSE_HOLIDAYS` keyed `YYYY-MM-DD` from NSE `/api/holiday-master?type=trading`.
Unknown year → weekends only + one warning.

**Why**: old list was 2025's dates labelled 2026 (Oct 21/22, Nov 5 marked closed but traded;
Oct 20, Sep 14, Nov 10 missing).

**Where**: `src/market/market_hours.py`. **Yearly task**: add next year's dates.

---

## 2026-11-08 — P0-2 Delivery always fetched (not only market hours)

**What**: scan fetches delivery % (bhavcopy DB first) at any time. Warning shown even when
all stocks miss delivery.

**Why**: evening/weekend scans had delivery=None for every stock → swing volume 0/10 and
bull bar lowered 80→72; diverged from analyze + sim.

**Where**: `src/cli/scanning.py::_scan_fetch_kinds`, `_delivery_warning`.

---

## 2026-11-08 — P0-1 RS vs Nifty date alignment

**What**: Nifty (IST tz) dates stripped with `tz_localize(None)` instead of UTC convert.
Regime disk cache key bumped to `regime:nifty:v2`.

**Why**: UTC convert shifted every Nifty date back one day → stock day D compared to Nifty
day D+1 (e.g. RELIANCE RS +3.9 shown vs −5.2 correct).

**Where**: `src/analysis/market_regime.py`, `src/core/screener.py` (RS block).

---

## 2026-11-08 — Scan header / footer

**What**: header shows the real BUY bar per mode; when no BUY, footer lists the 5 closest
stocks with their bar, gap, RS, and main blocker.

**Where**: `src/cli/_helpers.py::_print_regime_header`, `src/cli/scanning.py`.
