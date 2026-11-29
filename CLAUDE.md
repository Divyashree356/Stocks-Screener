# CLAUDE.md — BTST Stock Screener

## Identity

**BTST Stock Screener** v2.4.0. Indian equities (NSE primary, BSE secondary). Generates BUY/HOLD/WATCH + 0–100 confidence for 1–30d trades. Validation: pytest (18 files in `tests/`) + `btst test-fetcher`, `btst scan`.

## What It Does

Smart stock filter. Downloads OHLCV, runs ~15 technical checks/stock. Each scores 0–100. Above threshold = BUY.

- **Checks**: Volume (institutional footprint), Momentum (breakouts, RS vs Nifty), Technical (RSI/MACD/SMA), Pattern (candlestick, S/R).
- **Gates** (block weak signals): Market regime (bear −25), Earnings (gap risk), VIX (>25 fear), R:R (reward ≥ 1.5–2× risk).
- **Modes**: BTST (1–5d), Swing (7–15d, needs ADX>20), Long (20–30d, needs SMA200 rising, small-caps filtered).
- **Smart Tiers**: tries multiple hold periods, picks best via `(confidence/threshold) × R:R`. Auto = all 9 tiers. Swing = only `SWING_HOLD_DAYS` (10, P3-2).
- **Confidence ≠ probability**. 85 = "setup strong across checks", not 85% win chance. Every signal has ATR stop-loss.

## Developer Persona

- **Data-driven**: demand backtest/sim evidence before changing ANY threshold/weight/penalty. No data → research. Guesses kill perf.
- **Risk-first**: first question always "how affect downside?" Every signal needs ATR stop + R:R gate.
- **Simplicity**: explicit stateless functions over magic. Mode-specific logic in separate files.
- **Data quality**: normalize timezones, validate DataFrames, fallback chains.
- **Operators**: reasoning line per signal, sub-scores for correlation.
- **Communication**: plain English for plans/tradeoffs/decisions. No jargon walls.

## Entry Points

Path `/Users/divyashree.agrawal/Projects/self/Indian-Stock-Market-API`. `source .venv/bin/activate`, then `btst <command>` (installed via `pip install -e .`).
**Commands**: `scan`, `analyze`, `simulate`, `positions`, `report`, `explain`.

## Architecture

Layered, strict separation:
```
CLI (src/cli/) → Analysis (src/analysis/) → Core (src/core/) → Data (src/data/) → External (yfinance, NSE, nsemine)
```
**Design principles**:
1. **Stateless scoring**: `scoring*.py` pure — inputs→scores, no side effects, no external calls.
2. **Precompute**: indicators once/stock, reused across tiers (critical: auto = 9 tiers × same indicators).
3. **Config-driven**: all thresholds/weights/penalties in `config.py` (single source of truth).
4. **Fail-open**: missing data (VIX, delivery, fundamentals) skips gate, doesn't block.
5. **Cache hierarchy**: in-memory (5min) → disk → stale fallback → hardcoded.

---

## Layer Deep Dive

### Data Layer (`src/data/`)

**`client.py` — StockClient**: coordinates fetchers, central cache (5min stocks, 24h indices). Price fallback: `fast_info.last_price` → `info.currentPrice` → `info.regularMarketPrice`. `fetch_stock_fast()` = fast_info + DB metadata. `fetch_meta_bulk()` = parallel (10 workers) + SQLite cache (`stock_meta`, daily TTL).

**`stock_fetcher.py` — StockDataFetcher**: OHLCV via `yf.download()` (bulk multi-symbol), fallback sequential `yf.Ticker().history()`. Cache 2h daily / 5min intraday. `check_data_freshness()` flags stale (>30h weekday, >72h weekend). Partial candle: only a bar dated today during market hours is forming (P1-4: volume guess removed).

**`index_fetcher.py` — IndexFetcher**: NSE constituents via `nse.listEquityStocksByIndex()`. Fallback: valid cache (7d) → stale cache (1y) → hardcoded Nifty 50. NSE blocks 403/404 permanently (not rate-limit) → stale cache is primary. `classify_market_cap()`: Nifty100=large, Midcap150=mid, else small.

**`delivery_fetcher.py` — DeliveryFetcher**: thread-local sessions (own Session+cookies, kills pool contention under parallel scan). Cookie init: hit `nseindia.com` homepage first. Dual: `nsemine` → NSE API fallback. Cache 5min in-mem + disk; None cached 60s. **LIVE-ONLY** — sim reads delivery from bhavcopy DB (`delivery_history` via `bootstrap_bulk`), not this.

**`delivery_history.py` — DeliveryHistory**: per-stock 60d rolling baseline for z-score. Bhavcopy-first: last completed day's delivery% from bhavcopy DB (deterministic). Live per-symbol fetch = fallback only.
- `record_delivery()`: appends daily delivery% to SQLite. **Removed from live scan** (was polluting with intraday partials). Kept for tests + sim bootstrap.
- `get_delivery_zscore()`: z-score vs 60d mean/std (min 10d history, 20 non-zero). Delegates to `get_delivery_zscore_as_of()` (sim clean path).
- `get_delivery_trend_score()`: long mode only, 20d accumulation trend.
- `bulk_refresh_delivery()`: 1 HTTP call/day refreshes all symbols (live); 130d backfill first run.
- `bootstrap_bulk(symbols, start_date)`: sim path. Backfills full-market bhavcopy from `start_date−90d` (day-1 trades get baseline) → today. Stores ALL EQ symbols (sim+live share one store). Applies completeness guard.
- Retention `_DELIVERY_RETENTION_DAYS=1460` (4y: 3y sim + 90d warmup). Every live scan's refresh prunes with it — 2y silently deleted sim TRAIN data (2026-11-28).
- Live delivery is dated like the scored bar (`expected_last_bar`); evening scan before ~18:00 uses the previous day + prints an ℹ re-scan line. Refresh fetches today's file after 18:00; skips with no network when up to date; only retries missing files ≤7 days old.
- Completeness guard `_MIN_BHAVCOPY_EQ_ROWS=1500`: partial files (~100 rows despite HTTP 200) not marked done → refetch. `any_incomplete` holds `last_refresh` back for same-day retry. Applied in both refresh + bootstrap.

**Other fetchers**:
- `futures_fetcher.py`: front-month premium (BTST only, market hours).
- `earnings_fetcher.py`: NSE board meeting dates → yfinance calendar fallback.
- `vix_fetcher.py`: India VIX from NSE (long mode suppression gate).
- `news_fetcher.py`: headlines (unused in scoring, for LLM enrichment).
- `fii_fetcher.py`: FII cash net flow. `store_fii_today()` persists under **NSE trade date** (not scan date), `get_fii_signal(lookback_days=5)` → dict (penalty, consecutive_selling, net_5d), date-windowed, stale >4d → neutral. Swing: caution line only (not subtracted). **Live-only** (sim blind).

### Core (`src/core/`)

**`screener.py` — BTSTScreener** (main orchestrator):
- `_generate_signal_from_df()`: Stock + DataFrame → BTSTSignal.
- `_best_tier_signal()`: evaluates all hold periods, picks best via `(confidence/threshold) × R:R`.
- Precompute: indicators + S/R + RSI(14/21/28) once, reused across tiers.
- Signal type: `_determine_signal_type()` → `_compute_effective_threshold()` (single source for thresholds).
- **RS determinism (v33)**: partial-candle detect moved above RS block. RS from `completed_df` (drops today's partial). Both stock + Nifty anchored to last closed candle — kills intraday flap.
- **Post-scoring adjustments (in order)**:
  1. Market regime: sideways −10, bear −25 (tier-aware).
  2. Earnings: −10 if within `hold_gate+2`d; force HOLD if inside window.
  3. ATR volatility: −5 warn / −10 heavy (tier-scaled).
  4. Sector strength: ±3.
  5. Market breadth penalty (few stocks above SMA20).
  6. RS gate: must beat Nifty for BUY in sideways/bear.
  7. Weak fundamentals: −10 btst only if ≤1/5 (swing removed P3-5).
  8. R:R gate: penalty if below floor (1.8 btst, 1.5 swing, 2.0 long).
  9. ADX floor (swing): <20 → force HOLD.
  10. VIX gate (swing): >25 force HOLD, >20 −10.
  11. Large cap gate (long): force HOLD if confidence < `LONG_MIN_CONFIDENCE_LARGE_CAP` (**75**, config.py:135). Tiered 65/bull-only variant tried v16 + **REVERTED** (bad bear large-caps). Trust config=75.
  12. VIX gate (long): >20 suppress.
  13. FII gate (all modes): sustained net selling → penalty + reasoning line (5d lookback). Live-only.
  14. Ascending flag bonus: regime-weighted.
  15. SL floor: never tighter than 1× ATR.

**`scoring.py` — BTST mode** (stateless pure). Weights: Volume 35%, Momentum 25%, Technical 28%, Pattern 12%.
- *Volume*: Spike (0–15, vol spike × close-near-high: top25%=full, bottom50%=0). Accum (0–10, up-day vs down-day vol ratio; lookback short=3d/med=5d/long=20d). Delivery (0–15, z-score: >1.5=max, >0.5=60%, >−0.5=30%; fixed-threshold fallback).
- *Momentum*: Price move ATR-normalized (move_ratio=change%/ATR%, sweet 0.5–1.0×). 20d high breakout (reduced for BTST — exhaustion). RS vs Nifty (lookback 3d: +5/+4/+3/+2/−2/−3). RS delta 1d (stock−Nifty change: +2/+1/−1, BTST only). Consolidation breakout +3 (if not at 20d high).
- *Technical*: RSI-14 (50–65 ideal, >75 overbought penalty, <40 downtrend penalty). MACD (histogram positive+rising=best). SMA50 (above=bull). ADX (<20 gates, 20–30 partial, ≥30 full).
- *Pattern*: close position in range (0.0–1.0). S/R proximity. Bearish detect (doji, shooting star, bearish engulfing).

**`scoring_swing.py` — Swing (7–15d)**. Weights (config.py:109–112): **Volume 10%, Momentum 35%, Technical 40%, Pattern 15%**. In-code comments say max=20/25 — STALE, trust config.

> **⚡ ENTRY MODEL (v40, DEFAULT = PULLBACK).** Two scorers, one flag `SWING_PULLBACK_ENABLED` (default **true**). The breakout detail below is the **fallback** (flag=false). The journey: breakout-on-nifty50 was structurally **break-even** — every knob exhausted (entry scoring = ceiling effect; exit mechanics = whipsaw, both dead; see `data/sim_results/2026-06-05_*`). Root cause: nifty50 is too clean (scores can't separate) AND mean-reverts (caps winners, whipsaws stops). **Fix = the UNIVERSE, not the knobs.** nifty100 (adds next50) restores dispersion → scores discriminate → pullback (buy the leader dipping to a rising MA, *with* mean-reversion) finally has edge + enough setups. Validated 3y walk-forward (2026-06-08): HOLDOUT pullback 60.3% WR / +0.64% per-trade / ₹+7,397 vs breakout 51.5% / +0.09% / ₹+4,433 — wins WR + per-trade + total P&L + generalizes (Δ+1.6pp vs −5.6pp), regime-robust (flat in bull, outperforms in bear). **Pullback STARVES on nifty50 (~22 trades/2y) — needs nifty100** (now the default swing universe). NOT levers: RS filter (wins≈losses RS), tighter knife-depth (nifty50-only), exit surgery (dead). Detail: `data/sim_results/2026-06-08_swing_pullback_nifty100_validated.md`.
>
> **Pullback scorer** (`_calculate_pullback_momentum` + pullback branches in `calculate_swing_technical_score`): Momentum — proximity to rising EMA20/SMA50 (PRIMARY: at support + above SMA50 = full; extended above = penalty), uptrend confirm (rising 50d+200d), RSI turn-up (cooled 40–52 band + RSI_Slope>0), RS. Technical — cooled RSI (≥40) NOT penalized (it's the setup), MACD turn-up rewarded, range near SUPPORT rewarded (near resistance penalized), ADX only killed <12 (cooling = the dip). **Falling-knife guard** `pullback_uptrend_guard` (shared live+sim, no drift): needs 221 bars; rejects unless price ≥ rising SMA50, rising SMA200, RS>0, dip ≤ `SWING_PULLBACK_MAX_DEPTH_PCT` (15) below 60d high. **Stop** SMA50-anchored (`get_dynamic_target(pullback_mode=True)`): SL just below SMA50, floor 1×ATR, cap atr_cap — tighter than generic ATR → better R:R. Still gated by ADX floor (20) + all post-scoring gates → pullback buys "cooling-but-not-dead" trends.
- *Volume (max 10, delivery-only)*: Spike **ZEROED** (v25 sim — loss predictor, wins 2.3 vs losses 4.4). Accum **ZEROED** (v26–28 — wins 6.4 vs losses 7.1–7.3, 3 runs). Delivery (0–10, SOLE component, z-score path + fixed fallback). Missing delivery → bar NOT lowered for swing (P3-3; btst still normalizes). **Sim now scores delivery from bhavcopy DB** (Task 3 — `bootstrap_bulk` backfills incl 90d baseline). Previously sim got delivery=0, scored out of 90 — fixed. Needs sim range bootstrapped (`simulate` does auto).
- *Momentum (max 35)*: 60d high prox (65% ≈ 23pts, PRIMARY): at/above=65%, −3%=45%, −7%=15%, below−15%=−15%. 5d trend (35%/25%/12%/−25%): >4% full, >2% healthy, >0.5% mild, flat 0, <−1% penalty. ATR-norm 1d move **ZEROED** (loss predictor — chasing). Consolidation breakout **ZEROED** (momentum universe has expanding ATR, never fires). RS vs Nifty (lookback 5d: +5/+4/+3/+2/−2/−3). RSI slope bonus +3 (rising >3.0, sideways/bear).
- *Technical (max 40)*: RSI trending zone (45% = 18pts): 55–65 ideal, 65–75 partial, 50–55 early, >75 negative, <40 hard negative. MACD histogram (30% = 12pts). SMA50 align (35% = 14pts): >5% above+rising full, >2% partial, flat minimal, below negative. SMA200 slope (20% = 8pts): >1% bull, 0.2–1% gentle, −0.2..0.2 flat, <−1% bear. ADX <20 → technical=0. ADX cross-20 bonus +3. ADX exhaustion penalty −3 (falls ≥10 from peak ≥35).
- *Pattern (max 15)*: close position (6pts: top quarter full, top half partial). Trend align (6pts: >SMA50 +4, >EMA20 +2, <SMA50 −3). Candlestick bonus (3pts: inside bar/bullish engulfing/hammer, best counts; **hammer suppressed in uptrend** = hanging man). Bearish reversal penalty (doji/shooting star/bearish engulfing at resistance). **Distribution hard gates (v32)**: hanging man / doji / evening star at resistance → force HOLD (live) / reject (sim). Swing only, all regimes. Evening star needs `near_resistance` guard (cut false positives 40% midcap).

**`scoring_long.py` — Long (20–30d)**. Weights: Technical 30%, Momentum 40%, Volume 20%, Fundamentals 10%. Docstring "Tech35/Fund30/Mom20/Vol15" = **WRONG**, trust config.
- Small cap filter: < ₹20B → `return None`.
- RSI-21: 50–62 ideal (70% momentum weight). Sub-weight history 0.60→0.70→0.85 (shifted to best discriminator).
- 60d return **REMOVED** (ret_max=0.00, inverted 3/4 runs).
- 52w high prox: 5–15% below best (15% momentum weight, down from 30%).
- RS vs Nifty **DISABLED** (`LONG_MOMENTUM_RS_ENABLED=false`, 25d showed wins 4.1 = losses 4.1).
- SMA200 zones (primary technical): 3%+ above + fresh cross = full (was 1%); 10–20% above = best zone; below = penalty.
- ADX gate graduated: <15=0, 15–20 30%↓, 20–30 20%↓, ≥30 full. +DI/−DI filter penalizes confirmed downtrend even high ADX.
- Flat base bonus +13 (was 10; 1y sim 80% WR, strongest). Extension gate: skip if 8%+ above pivot.
- VCP penalty −15 (was −8; 1y sim 33% WR, −19pp).
- Cup-handle wired into screener (was paper_trader only).
- Fundamentals: binary gate (≤1/5 → hard exclude, no points).
- SL multiplier 2.0×ATR (was 1.5×; 54% trades hit SL — noise stopping too early).

**`indicators/signals.py` — get_dynamic_target()**: ATR targets/stops. Target = ATR×0.15×hold_days, SL = ATR×1.5. Tiered caps wired (signals.py:87–108) via `market_cap_category`. SL floors: mid ≥3.5%, long ≥4.0%. Support-anchored SL (below nearest swing support + buffer). BTST SL = day's low + 0.3% buffer.

**`patterns_long.py`**: flat base detect (tight consolidation 3–6wk, <15% range, vol drying). Long mode +10 bonus.

### Analysis (`src/analysis/`)

- **`market_regime.py` — RegimeDetector**: rule = `classify_regime()` (shared with sim, P1-3). Bull = Nifty > EMA50 & EMA200, ADX>`REGIME_BULL_ADX_MIN`(25); Bear = < both, ADX>`REGIME_BEAR_ADX_MIN`(25); Sideways else. Finished bar only; EMA adjust=False. PCR adds ±5 to threshold. Cache in-mem (60min) → disk (5min) → last-known. Nifty history returned for RS (tz-stripped).
- **`accuracy_tracker.py`**: live outcomes vs actuals, correlates component scores with WR, finds predictive sub-scores.
- **`fundamentals_fetcher.py`**: Screener.in scrape + yfinance fallback. 0–5 score (PE, D/E, ROE, promoter holding). ROE fallback `eps/bookValue`. Cache `stock_meta` daily.

### Trading (`src/trading/`)

- **`position_tracker.py` — PositionTracker**: SQLite `positions`. Daily refresh (prices, trailing stops, P&L, days held). Exit: hard SL, trailing SL (activates +6%), target, time expiry. Pyramid: adds +4% (50% size), max 25% capital/stock. Re-entry cooldown OFF (P3-4). SL grace 7d; during grace EXIT if >3% below SL (`SL_GRACE_HARD_BREACH`, P1-7).
- **`position_sizer.py` — PositionSizer**: confidence multiplier (0.5/0.75/1.0). Max 8% capital/trade, 60% deployed, 8 open. Min ₹10,000.
- **`recovery_analyzer.py`**: underwater positions → HOLD/AVERAGE/WAIT/EXIT. Considers loss depth, days left, fundamentals, regime, sector.

### Market Context (`src/market/`)

- **`sector_strength.py` — SectorStrength**: sector vs Nifty (30d return). Dual cache in-mem (30min) + disk. **Must pass BOTH sector AND industry** to `get_adjustment()` (industry priority). Asymmetric: −5 weak (below SMA20), +3 strong (above SMA50).
- **`breadth.py` — MarketBreadth**: % of current Nifty50 (IndexFetcher, live-first) above SMA20, finished bar. Shared `breadth_series/pct/penalty` with sim (P1-5). −5 <40%, −10 <25%.
- **`events_calendar.py`**: F&O expiry, RBI, Fed, Budget. Earnings proximity.

### CLI (`src/cli/`)

- **`scanning.py`**: bulk scan = `yf.download()` OHLCV → parallel ThreadPool (15 workers) delivery+fundamentals → sequential CPU scoring. Modes btst/swing/long/auto. Sources: symbols/indices/watchlist/file/portfolio. Filter: min confidence, top N, exact vs smart days. **`--overfit-check`**: splits at `--split` (default 0.6) TRAIN (older) + HOLDOUT (recent). Sim both, prints comparison (trades/WR/avg return/net P&L). Verdict: green ≥−3pp, yellow −10..−3, red <−10. Small-sample warn <20 trades/side. Exits after; full-period report unchanged.
- **`report.py`**: `--source live` (replaces old `btst accuracy`): summary, breakdowns by mode/tier/regime/confidence band, trade log, correlation. `--source sim`: same on sim data. Deleted old `accuracy.py`. Removed dead outcomes code from `positions.py`.
- **`_group.py`**: Click group, Rich console, accuracy_tracker singleton.

### Storage (`src/storage/`)

- **`database.py` — DatabaseManager**: single SQLite `data/btst.db`. Tables: positions, signal_records, delivery_history, stock_meta, watchlist, profile, cache. Lazy init. ALTER TABLE migrations.
- **`profile.py` — UserProfile**: SQLite `profile` table (key-value, migrated from profile.json). Fields: capital, risk_per_trade_pct, default_indices, default_holding_days, default_scan_mode. `get_lookback_days()` = `default_holding_days × 2` (or `PORTFOLIO_LOOKBACK_DAYS`).
- **`cache_store.py` — DiskCache**: JSON disk cache + TTL. Used: sector, delivery, regime, metadata.

---

## Models (`src/core/models/`)

- **BTSTSignal**: symbol, signal_type, confidence, component scores (volume/momentum/technical/pattern), risk (entry/SL/target/R:R), indicators (RSI/MACD/ADX), hold period, RS, delivery, regime. Sub-scores `volume_spike_score`, `volume_accum_score`, `delivery_score` for correlation. `is_strong_signal` checks `MIN_CONFIDENCE_THRESHOLD`.
- **Stock**: symbol, price, change, volume, market_cap, sector, industry. `is_gain` property.
- **Position**: entry, SL, targets, P&L, days held, trailing stop, pyramid. Actions HOLD/ADD/AVERAGE/EXIT/WATCH.

## Config (`config.py`)

150+ settings, loads `.env`. Key thresholds: `MIN_CONFIDENCE_THRESHOLD=75` (btst), `MIN_CONFIDENCE_SWING=80`, `MIN_CONFIDENCE_LONG=60`. Weights must sum 100/mode (ValueError at import). **`SCORING_VERSION=44`** (v33 RS determinism, v34 bhavcopy delivery, v39 reverted untested ADX 15-20 graduation → hard adx<20→0, v40 **pullback entry default-ON for swing** + default swing universe nifty100, v41 `market_cap_category` threaded through `get_dynamic_target()` callers, v42 confidence determinism — market-hours-aware partial candle detection, v43 wired RSI-slope>3 bonus into pullback momentum scorer (shipped unvalidated), v44 **removed** the v43 bonus — A/B'd on nifty100 3y walk-forward, came back inert (identical trade counts, ₹ diff = rounding noise only; `pullback_uptrend_guard`'s rising-SMA50/200+RS>0 requirement almost never coincides with sideways/bear regime, so the bonus's trigger condition rarely fires)). Bump when scoring changes (invalidates caches). **Swing default = pullback entry** (`SWING_PULLBACK_ENABLED=true`); set false to fall back to breakout. Pullback REQUIRES a dispersed universe (nifty100) — nifty50 starves it (~22 trades/2y).

## Data Flow (Bulk Scan)

1. Resolve symbols (indices→list). 2. OHLCV bulk `yf.download()` (2h cache). 3. Metadata bulk (sector/industry/earnings, parallel, DB). 4. Delivery% parallel (15 workers). 5. Fundamentals parallel (long/auto only). 6. Regime (60min cache). 7. Sector strength (30min). 8. Breadth. 9. Per symbol: build Stock → indicators once → S/R once → RSI all periods once → per tier (scores → confidence → adjustments → signal type) → pick best tier `(conf/threshold)×R:R` → BTSTSignal. 10. Filter min confidence, sort, top N.

## Critical Rules

1. Stateless scoring — no external calls / side effects in `scoring*.py`.
2. Strip timezone before `isin()` (stock vs Nifty).
3. Price fallback: `fast_info.last_price` → `info.currentPrice` → `info.regularMarketPrice`.
4. Delivery% live-only — backtest uses 0 (NOTE: superseded — sim now reads bhavcopy DB, v34).
5. RSI warmup needs 3mo data (14+ candles Wilder's).
6. Partial candle: market open (9:15–15:30) + last bar dated today → **dual-bar** (`_signal_dual_bar`): finished bar decides BUY/confidence, live bar only sets entry price, ⚠ warnings, `forming` flag (FORMING list). Closed → last bar always finished (P1-4 removed the vol < 60% guess; 15:30–16:00 low vol → info line only). Flow changes logged in `docs/flow-changelog.md`.
7. Delivery source: bhavcopy (completed day), not intraday. `record_delivery` not called in live scan (v34).
8. Sector strength: pass BOTH sector AND industry.
9. Auto mode fetches 1y OHLCV (SMA200). BTST/swing fetch 3mo.
10. `analyze` + `scan` use identical `_best_tier_signal()` dispatch.

## Gotchas & Anti-Patterns

1. `scoring_long.py` docstring fixed (was "Tech35/Fund30/Mom20/Vol15"). config = Tech30/Mom40/Vol20/Fund10. **Trust config.py.**
2. `models/signals.py`: `delivery_score` actual max ~17 (Pydantic `le=20` for flex).
3. **FIXED (v41, bug 9)**: tiered target caps `MAX_TARGET_*_SHORT/MID/LONG` in `get_dynamic_target()` — all 3 callers (screener/paper_trader/position_tracker) now pass `market_cap_category`, so mid/small-caps get their wider caps. Was defaulting large_cap → mid/small winners capped short, SLs too tight. NOT inert: 54/100 nifty100 stocks are <₹2T → mid caps. Sim now mirrors this for all modes (P1-2, 2026-11-11; was long-only → sim swing always large caps).
4. Signal persistence gate removed; `scan_persistence.py` already deleted (prior cleanup).
5. Long small-cap filter: < ₹20B → `return None`.
6. **FIXED (v41, bug 9)** — see #3 (was: screener passed `support_level=` but omitted `market_cap_category`).
7. Dual scoring paths (debt): screener + paper_trader implement gates independently. See Signal Pipelines.
8. **Sim history — 2 paths, 1 trap**: Files `data/sim_results/*.md` (v18→current, WR + correlation + changelogs) = ground truth. DB `btst outcomes --source simulation` mixes ALL scoring versions (v18–v31+, no version filter) — do NOT use for historical sim analysis. Use `data/sim_results/` files.
9. **FIXED (2026-08-04, bug fix not scoring — no version bump)**: `AccuracyTracker.update_outcomes()` (`accuracy_tracker.py`) resolves pending live signals by walking historical OHLC day-by-day. It didn't guard against NaN High/Low/Close (yfinance data glitches / partial bars) — a NaN Close silently became the "exit price", and since any comparison against NaN is `False` in Python, the win/loss classification fell through to a false `"breakeven"` with NULL exit_price/actual_return_pct, no error raised. Fixed: window now filters out any row with NaN OHLC before evaluating target/SL hits; if every row in a signal's window is NaN, it stays `pending` and retries next run instead of fabricating an outcome.
10. **Two separate VIX/market-context systems — don't confuse them.** `src/data/vix_fetcher.py::get_india_vix()` is the real gate used in `screener.py` (swing/long VIX suppression — actual BUY/HOLD decisions). `src/market/vix_pcr.py` (VIX+PCR) and `src/market/global_cues.py` (S&P/Nasdaq/Dow/Nikkei/crude/USD-INR) are unrelated, display-only — they feed only the CLI scan header (`scanning.py`/`_helpers.py`), never scoring or gating. **FIXED (2026-08-04, bug fix not scoring)**: both `fetch_market_context()` and `fetch_global_cues()` cached *any* result (including a total/partial fetch failure) for the full 24h TTL — one transient miss locked VIX/PCR/global-cues at `None`/N/A for the rest of the day even though live fetches would have succeeded moments later. Fixed: only cache a full success (every field non-None); a partial/total failure now retries next call instead of blackholing real data. Delivery fetcher already does this correctly (`None` cached 60s, not 24h) — this brings the other two in line.

## Testing & Validation

18 pytest files in `tests/`:

| File | Coverage |
|------|----------|
| `test_scoring.py` | BTST scoring |
| `test_scoring_swing.py` | Swing (7–15d) |
| `test_scoring_long.py` | Long (20–30d) |
| `test_signal_pipeline.py` | End-to-end signal gen |
| `test_coverage_gaps.py` | SL floor, tier selection, ADX slope bonus |
| `test_consolidation_phase7.py` | Phase 7 consolidation breakout |
| `test_delivery_zscore_phase6.py` | Phase 6 delivery z-score |
| `test_rs_phase5.py` | Phase 5 relative strength |
| `test_swing_sr_phase8.py` | Phase 8 swing S/R |
| `test_futures_premium_phase9.py` | Phase 9 futures premium |
| `test_regime_and_delivery.py` | Regime + delivery fetcher |
| `test_accuracy_tracker.py` | Outcome tracking |
| `test_paper_trader.py` | Paper trading sim |
| `test_position_tracker.py` | Position mgmt |
| `test_recovery_analyzer.py` | Underwater analysis |

**Fixtures** (`tests/fixtures.py`): `bullish_df` (90d uptrend, RSI~61, ADX~34), `bearish_df` (90d −20%), `sideways_df` (±2.5%), `breakout_df` (85d flat + 5d explosive), `overbought_rsi_df` (RSI>90), `tight_consolidation_breakout_df`, `bullish_year_df` (252d for 52w tests).

**Workflow**: 1. `pytest`. 2. `btst test-fetcher` (connectivity). 3. `btst scan --mode auto --top 5`. 4. `btst simulate --indices nifty50 --period 6mo --mode <mode>` before tuning.

**After scoring changes**: bump `SCORING_VERSION` → `pytest` → `btst simulate`.

**Validated findings**:
- Volume = strongest positive correlator.
- RSI zone noisy — inverted correlation; overbought penalty does more work than positive scoring.
- SMA200 slope raise improved WR (filters weak entries).
- Lower RSI weight → fewer marginal entries = quality filter.
- **2026-05-28 swing**: RSI sub-weight 0.45→0.15 lifted WR 56.8%→66.7%; zeroing RSI positive side (penalties only) → 70.4%. RSI is level signal, only downside matters in Indian markets.
- **2026-05-31 swing v32**: bearish distribution hard gates added. Inert on 109-stock universe — WR flat 57.1% (63 trades). Evening star `near_resistance` guard cut false positives 40%, zero trade-count impact.
- **Universe expansion (midcap150)**: 109 large + 150 mid dropped WR 57.1%→52.1% **for breakout**. Midcap-only = 53.1%. Don't expand to midcap for *breakout* — volatility not calibrated. BUT see 2026-06-08: **nifty100 (next50) IS validated for PULLBACK** — dispersion fixed the ceiling effect; the prior "don't expand" was a breakout-on-nifty50 conclusion, not universal.
- **2026-06-08 swing PULLBACK validated (v40, nifty100 3y walk-forward)**: pullback entry now DEFAULT swing. HOLDOUT 60.3% WR / +0.64% per trade / ₹+7,397 vs breakout 51.5% / +0.09% / ₹+4,433 — wins WR + per-trade + total P&L (1/3 the trades) + generalizes (Δ+1.6pp vs breakout −5.6pp). Regime-robust: bull train flat (doesn't chase), bear holdout outperforms (downside protection). Breakout *lost ₹10.6k buying 60d-highs in a +7.3% bull year*. Root unlock = **universe (nifty100 dispersion), not knobs** — reverses "pullback shelved" + "don't expand". Details: `data/sim_results/2026-06-08_swing_pullback_nifty100_validated.md`. NOT the lever: RS filter (wins≈losses RS), tighter knife-depth (nifty50-only), exit mechanics (dead). nifty50 starves pullback (~22 trades/2y).
- **Didn't work**: ADX floor 20→25 worsened WR; pivot proximity replacement regressed; consolidation breakout recalibration never fires (ATR expansion in momentum universe, 0.70 unreachable, min observed ~0.76); universe expansion degraded.
- **2026-06-15 pullback trend-RS gate (REJECTED, not shipped)**: hypothesis — pullback gates (falling-knife guard + signal-type RS gate) use 5d "dip-RS" which goes negative *by design* during the dip, so a 20d trend-RS should unblock good pullbacks wrongly rejected. A/B nifty100 3y: variant gave **+26% more HOLDOUT signals (73→92) but −3.8pp WR (60.3→56.5), lower per-trade (+0.66→+0.50%), lower P&L both splits**. The extra dips the 5d RS blocks are genuinely *worse* trades — short RS earns its keep. Loosening RS dilutes with marginal trades. Don't re-attempt RS-loosening (variants 2/3 = harder loosening → expected worse). Conclusion: RS gate is NOT the cause of sparse signals; quiet days = genuinely few qualifying pullbacks (correct conservatism).
- **2026-11-28 near-stop entry gate (P5-10, REJECTED)**: skipping buys within 1×ATR of stop looked great in the trade split (47.8% vs 64.5% WR) but A/B HOLDOUT fell ₹2,919 → ₹1,807. Freed slots go to other marginal trades. Split tables ≠ removal effect — always A/B.
- **Sideways/bear**: all 8 losses from sideways/bear; −10 penalty insufficient — needs heavier filter.
- **Pattern score saturation**: non-discriminating at 10–12pts (wins + losses), low predictive power.
- **2026-06-02 v34 honest baseline**: 221 trades, ~48% WR. Only trustworthy after DB purge.
- **A1 — sideways BUY floor 70→75**: WASH (reverted). HOLDOUT WR +1.7pp but P&L −₹1,514; TRAIN went wrong way (44.7→42.0). Capital-constrained portfolio reshuffles when you cut signals — full-run band tables don't predict removal. Validate via `--overfit-check` only.
- **A2 — confidence 85–94 inversion**: PREMISE DEAD. Inversion only in version-mixed DB (NULL scoring_version = pooled v18–v33+). Clean v34: monotonic 75–84=49.5%, 85–94=55.0%. Also dead: chasing hypothesis (high60_pts ceiling, no variance).
- **Root lesson (A1+A2)**: DB band tables LIE — capital-reshuffle (A1) + version-mixing (A2). Only `--overfit-check` (fresh single-version in-memory PaperTrader) is honest. Retire band-table analysis.
- **DB hygiene (2026-06-02)**: purged 2858 untrustworthy sim rows (2529 NULL + 329 orphan v35). 3275 → 417 clean. Backup kept.
- **NSE library v2.1.2 broken**: delivery was 0 in all prior sims; v3.0.0 fixed historical delivery.

---

## Swing Audit (2026-11-08 → 11-11)

**Trigger**: `btst scan --mode swing` gave no BUYs for a long time. **Root answer**: mostly a genuinely quiet market. The sim scorer on the same days also topped out around 58, and the bull bar (80) is stricter than sideways (70). Several real bugs made it worse; they're now fixed.

**Files**: to-do list = `docs/superpowers/plans/2026-11-08-swing-audit-actionables.md` (P0→P6, tick boxes). Every flow change (what/why/where/how to spot/undo) = **`docs/flow-changelog.md`**, so check it first when output looks odd. Workflow agreed with user: one item at a time → plan → OK → TDD → full pytest → real-data check → tick + log.

**Done (all P0, no scoring-version bump, bug fixes only)**:
- Header shows the real BUY bar. When there's no BUY, the footer shows a "Closest" near-miss list (conf, bar, gap, RS, blocker).
- **P0-1** RS vs Nifty was off by one day (IST→UTC shift). Now uses `tz_localize(None)`; regime disk cache key `regime:nifty:v2`.
- **P0-2** Delivery is fetched at any hour (was market-hours only → evening scans had delivery=None, bar 80→72).
- **P0-3** `NSE_HOLIDAYS` = real 2026 list from NSE `/api/holiday-master?type=trading`, keyed `YYYY-MM-DD`. Unknown year → weekends only + warning. **Yearly: add next year's dates.**
- **P0-4** `is_market_open_simple()` = normal session only (9:15–15:30). The last bar counts as forming only if dated today.
- **P0-5** **Dual-bar scoring** (`_signal_dual_bar`): during market hours the finished bar decides BUY/confidence (= sim). The live bar only sets entry price, ⚠ warnings (info only, never block) and the `forming` flag → FORMING list. User rule: **never miss trades because of today's move.** Replay on 99 stocks: old code differed from the evening scan on 52/99; new code on 0/99.
- **P0-6** `pullback_uptrend_guard` is NaN-safe: drops NaN rows, then rejects if still NaN. Shared with the sim → tiny sim shift (SOLARINDS/SIEMENS after 2026-01-15).
- **P0-7** FII saved under NSE's trade date, the cache keeps DII, and the signal is windowed by date (stale >4d → neutral). Old 58 rows wiped (backup deleted 2026-11-28); history restarts 2026-11-09.

**Known live vs sim differences (open, on the list)**: universe 250 vs nifty100 (P3-1, deferred by user → P5-11 cap-aware idea). FII/earnings are live-only (weak-fundamentals no longer applies to swing).

**User trading routine (advised)**: scan after 3:30pm (finished bar = tested signal) → next morning check the open vs entry (skip if near the target or below the stop; this check is **not** in code) → day 1 place broker SL at signal stop × 0.97 (grace disaster stop, P1-7) → day 8 move it to the signal stop. All bars are **daily** (no intraday data anywhere).

**P1-1 done** (sim entry regime/VIX use bars < D; exits keep D). **P1-2 done** (sim mcap all modes; `_SIM_FLOW_VERSION` in sim cache key — bump when sim flow changes cached fields). **P1-5 done** (shared breadth rule; live Nifty50 names; sim in-memory, no DB). **P1-4 done** (low-volume partial guess removed live+sim). **P1-3 done** (shared `classify_regime` in `market_regime.py`; live classifies on finished bar; `REGIME_BULL/BEAR_ADX_MIN`=25). **P1-6 done** (sim buys at D open, gap fills, same-day exits, near-stop measure). **P1-7 done** (grace 7d kept + disaster stop 3% below SL, sim + tracker; `SL_GRACE_HARD_BREACH`=0.03). **P2 done** → baseline `data/sim_results/2026-11-27_swing_p2_honest_baseline.md` (HOLDOUT 60 / 61.7% / +0.16% / ₹+2,975; full 3y 233 / 59.7% / ₹+7,436, DD ₹−8,933). All later A/B compares to it, not v40. **P3-2 done** (live swing pinned to `SWING_HOLD_DAYS`=10; 15d lost money in sim). **P3-3 done** (swing bar not lowered when delivery missing). **P3-4 done** (re-entry cooldown OFF, `SL_REENTRY_COOLDOWN_DAYS`=0). Same-day sim noise ≈ ±₹500. **P3-5 done** (weak-fundamentals −10 now BTST only). P3 complete (P3-1 deferred). **P5-10 rejected** (near-stop entry gate: 1×ATR TRAIN ↑ but HOLDOUT −₹1.1k; switch `NEAR_STOP_GATE_ATR`=0 off). **P4 done** (P4-1 38 phantom delivery days purged + DATE1 guard; P4-2 rename aliases; P4-3 live outcome tracker; P4-4 data-path fixes incl. holiday fake bars, scan health warnings; P4-5 housekeeping). **Baseline v2** (post-P4, same file): TRAIN 170 / 59.4% / ₹+4,724 · HOLDOUT 65 / 64.6% / ₹+5,948 · full 238 / 60.5% / ₹+9,564. Delivery retention now 4y (2y was pruning sim data on every live scan). **Next**: P5 experiments (P5-1 suggested). Nothing committed yet (branch `long-mode-changes`).

---

## Long Mode: Evolution & Dead Ends (v14 → v18)

**Frozen at v14 (SCORING_VERSION=18). Not actively tuned.**

### Flow Fixes (correctness, not tuning)

| File | Fix | Why |
|------|-----|-----|
| paper_trader.py | `completed_row`→`completed_df` for pattern detect | Was using partial candle |
| paper_trader.py | `regime` passed to `calculate_long_momentum_score` | Was always "unknown" |
| paper_trader.py | `rs_value` passed to long momentum scorer | Was missing, RS pts always 0 |
| paper_trader.py | SL multiplier uses `ATR_STOP_LOSS_MULTIPLIER_LONG` | Was using BTST multiplier |
| paper_trader.py | VCP / cup-handle wired in | Missing from sim path |
| screener.py | Confidence normalized 0–100 before pattern adj | Raw 0–90 vs sim 0–100 divergence |

### Scoring Changes (v14 final)

| What | Change | Evidence |
|------|--------|----------|
| 60d return | Removed (ret_max 0.10→0.00) | Inverted 3/4 runs |
| RSI sub-weight | 0.60→0.70 | Best momentum predictor |
| prox52w sub-weight | 0.20→0.30 | Mild positive |
| SMA200 best zone | 0.55→0.65 | Only consistent technical |
| SMA200 fresh cross | 0.40→0.50 | Raised w/ best zone |
| SMA200 extended | 0.20→0.25 | Proportional |
| SMA200 below penalty | 0.30→0.35 | Harder sub-200 penalty |
| RSI slope bonus | Removed | After flow fixes, fired + pushed borderline past RS gate → 38.4% WR regression 2y |

### Config Additions

| Key | Value | Why |
|-----|-------|-----|
| `ATR_STOP_LOSS_MULTIPLIER_LONG` | 2.0 | 54% SL hit at 1.5×; 25d holds hit noise |
| `RS_LOOKBACK_LONG` | 25 (was 10) | Short RS predicts mean reversion not continuation |

### Pattern Detection

| What | Change |
|------|--------|
| `detect_flat_base` | + `max_extension_pct=8.0` gate (reject if >8% above base high, O'Neil late-entry) |
| VCP | Wired into screener (was paper_trader only) |
| Cup & handle | Added to screener (tracking only, no confidence adj) |

### Tests Updated

| Test | Change |
|------|--------|
| `test_scoring_long.py` | `test_strong_20d_return_scores_more`→`test_60d_return_disabled_equal_scores` (ret_max=0) |
| `test_scoring_long.py` | `test_negative_60d_return_penalised`→`test_ret60d_pts_always_zero` |
| `test_consolidation_phase7.py` | 8 tests: bool→int (`detect_consolidation_breakout` returns tier 0–3) |

### Tried + Reverted (v16)

| Change | Why reverted |
|--------|--------------|
| RSI sub-weight 0.70→0.85 | Ceiling — both win/lose hit max, no discrimination |
| prox52w 0.30→0.15 | Paired w/ above |
| RS disabled | 2y sim no net benefit |
| Large cap gate 75→65 tiered | DB evidence bull-period only; 2y added bad bear large-caps |
| Flat base bonus +10→+13 | 2y no improvement, ceiling present |
| VCP penalty −8→−15 | Reverted w/ rest of v16 |
| SMA200 fresh cross 1%→3% | No isolation benefit w/ ceiling |

**Net v16**: 36.6% WR (2y) vs 41.8% baseline — reverted entirely.

### Root Cause Never Solved

**Ceiling effect** — universe (105 index stocks) too clean. All passing stocks score 95%+ momentum max. Gates do all discrimination; scores = noise. Flat base (57.9% WR, +21pp) only signal escaping. Need universe expansion (Nifty100 + Midcap150) or different signal architecture.

---

## Market Knowledge

- NSE settlement T+1 (BTST = Buy Today Sell Tomorrow).
- F&O expiry: weekly (Thu) + monthly (last Thu) — affects volatility.
- Delivery%: institutional footprint. Same 45% bullish or bearish vs stock's own history (hence z-score).
- yfinance 15–20min delayed — OK EOD, not intraday.
- NSE cookie: hit homepage before API.
- Market cap: Large ≥ ₹2T, Mid ₹20B–₹2T, Small < ₹20B.

## File Quick Reference

| File | Purpose |
|------|---------|
| `config.py` | 150+ settings. Source of truth for weights/thresholds. |
| `src/core/screener.py` | Main orchestrator. `_best_tier_signal()` selects best hold period. |
| `src/core/scoring.py` | BTST scoring (stateless pure). |
| `src/core/scoring_swing.py` | Swing (7–15d). |
| `src/core/scoring_long.py` | Long (20–30d). **Docstring weights wrong; trust config.py.** |
| `src/data/client.py` | StockClient coordinates fetchers. 5min cache. |
| `src/data/stock_fetcher.py` | OHLCV via yfinance. Bulk `yf.download()`. |
| `src/data/delivery_fetcher.py` | NSE delivery%. Thread-local. Live-only. |
| `src/analysis/market_regime.py` | Bull/sideways/bear from Nifty EMA. |
| `src/cli/report.py` | Unified live+sim report. |
| `src/analysis/paper_trader.py` | Historical sim engine (portfolio-aware). |
| `src/trading/position_tracker.py` | DB-backed position mgmt. |
| `src/storage/database.py` | SQLite schema + migrations. |

---

## Signal Pipelines

**Three separate signal paths.** Every new gate must be manually mirrored across all paths that enforce it.

### Pipeline 1: Live Screener (`screener.py`)

Entry: `scan`/`analyze` → `_generate_signal_from_df()`. Data: live `Stock` (market_cap, sector, industry) + OHLCV w/ precomputed indicators.

**Gate order**: 1. Long VIX pre-gate (suppress before scoring). 2. Base scoring. 3. ATR volatility (−5/−10). 4. Sector (−5/+3). 5. Breadth. 6. Earnings (−10 approaching, force HOLD inside). 7. Reasoning lines (delivery z, RS, futures premium, consolidation). 8. Ascending flag (+3 bull, +1 sideways). 9. Weak fundamentals (−10 btst only if ≤1/5; swing removed P3-5). 10. R:R (proportional). 11. Signal type (`_determine_signal_type` w/ RS gate). 12. Earnings force HOLD (2nd check). 13. Swing ADX floor (<20 force HOLD). 14. Swing VIX (>25 HOLD, >20 −10). 15. Long large-cap (<75 force HOLD). 16. FII (sustained net selling penalty, live-only).

**Update rule**: new gate → add at correct position in `_generate_signal_from_df()`.

### Pipeline 2: Paper Trader (`paper_trader.py`)

Entry: `simulate` → `run()` → `_try_open_tier()`. Data: historical OHLCV (no live Stock; sector/industry in `_stock_meta` dict). Delivery from bhavcopy.

**Gate order** (post Task 1 — mirrors live): 1. Base scoring. 2. ATR (−5/−10). 3. Sector (+3/−5). 4. Breadth. 5. **Ascending flag** (btst/swing, regime-weighted) *Task 1*. 6. **R:R proportional** (`min((floor−rr)*10, 15)`, NOT hard reject) *Task 1*. 7. Signal type gate (RS gate). 8. Swing ADX floor (reject < `SWING_ADX_FLOOR`) *moved after signal_type Task 1*. 9. Swing VIX (reject > VIX_HIGH, −10 > VIX_LONG_GATE). 10. Swing distribution pattern hard gate. 11. Swing sector-sideways gate (reject if sideways & sector_adj<0). 12. Long large-cap (reject below threshold). 13. Position sizing.

**Missing (data-blocked, intentional)**:
- ❌ Earnings — no historical source (`earnings_fetcher` only upcoming). Deferred.
- ❌ FII — historical not available free NSE API; `fii_history` accumulates forward only. Permanent sim blind spot.
- ❌ Weak fundamentals — skipped (sim has only *current* snapshot → look-ahead). Revisit if fundamentals-history table built.
- ❌ Futures premium (btst-only intraday) / Long VIX pre-gate — out of swing scope.

**Update rule**: new gate → add in `_try_open_tier()` + mirror live ordering. Live-only data (futures, live VIX, FII, earnings) → approximate historically or skip w/ comment.

### Update Checklist (any new gate)

- [ ] Live screener (`screener.py:_generate_signal_from_df`) — correct position
- [ ] Paper trader (`paper_trader.py:_try_open_tier`) — mirror, adjust for historical data
- [ ] config.py — new threshold/constant
- [ ] Tests — `test_signal_pipeline.py` / `test_paper_trader.py`
- [ ] Bump `SCORING_VERSION`
- [ ] Document in CLAUDE.md — update gate tables

---

## Swing Trade Algorithm (Summary)

`_best_tier_signal()` flow for swing (7–15d).

**1. Base Scoring (max 100)**
- **Volume (10)** — delivery z-score ONLY (live-only; spike + accum zeroed as loss predictors). Sim now from bhavcopy.
- **Momentum (35)** — 60d high prox PRIMARY (~23), 5d trend (~12), RS vs Nifty (±5), RSI slope bonus (+3 sideways/bear). ATR 1d + consolidation zeroed.
- **Technical (40)** — RSI trending zone (18), MACD histogram (12), SMA50 align (14), SMA200 slope (8). ADX<20 → technical=0. ADX cross-20 +3, exhaustion −3.
- **Pattern (15)** — close position (6), trend align (6), candlestick bonus (3), bearish reversal penalty.

**2. Post-Scoring (in order)**: 1. Regime (sideways −10, bear −25). 2. ATR (−5/−10). 3. Sector (±3). 4. Breadth. 5. Earnings (−10 approaching, HOLD inside). 6. Ascending flag (bull full, sideways partial, bear 0). 8. R:R (below 1.5 floor penalty). 9. RS gate (beat Nifty for BUY sideways/bear). 10. Distribution gate (hanging man/doji/evening star at resistance → force HOLD). 11. VIX (>25 HOLD, >20 −10). 12. ADX floor (<20 HOLD). 13. FII (sustained net selling, live-only sim blind).
