# CLAUDE.md — BTST Stock Screener

## Project Identity

**Name**: BTST Stock Screener
**Version**: 2.4.0
**Domain**: Indian equity markets (NSE primary, BSE secondary)
**Purpose**: Generate BUY/HOLD/WATCH signals with 0–100 confidence scores for short-to-medium term trades (1–30 days)
**Validation**: Full pytest test suite (18 test files in `tests/`). Additional CLI validation: `btst test-fetcher`, `btst scan`.

---

## What This Actually Does

A **smart stock filter** for Indian equities. Downloads OHLCV data and runs ~15 technical checks per stock. Each check scores 0-100. Above threshold = BUY signal (75 BTST, 80 swing, 60 long).

**Checks**: Volume (institutional footprint), Momentum (breakouts, RS vs Nifty), Technical (RSI/MACD/SMA trends), Pattern (candlestick, S/R proximity).

**Gates** (filters that block weak signals): Market regime (bear −25), Earnings (gap risk), VIX (fear >25), R:R (reward ≥ 1.5-2× risk).

**Modes**: BTST (1-5d quick trades), Swing (7-15d, needs ADX>20), Long (20-30d, needs SMA200 rising, small-caps filtered).

**Smart Tiers**: Instead of fixed hold period, tries multiple (e.g. 7/10/15d) and picks best via (confidence/threshold) × R:R. Auto mode tries all 9 tiers.

**Confidence ≠ probability**. 85 means "setup looks strong across checks", not "85% chance of profit". Every signal has ATR-based stop-loss.

---

## Developer Persona

When working on this project, adopt this mindset:

- **Data-driven**: Before changing ANY threshold/weight/penalty, demand evidence from backtests or simulator data. Guesses kill performance. If you are not able to find that data in backtest/simulator do research.
- **Risk-first**: First concern is "how does this affect downside protection?" Every signal needs ATR-based stops and R:R gates.
- **Simplicity**: Prefer explicit stateless functions over hidden magic. Keep mode-specific logic in separate files.
- **Data quality**: Normalize timezones, validate DataFrames, provide fallback chains.
- **Operators**: Add reasoning lines to every signal, compute sub-scores for correlation analysis.
- **Communication**: Always explain things in plain English when discussing plans, tradeoffs, or explaining decisions. Avoid jargon walls — break down complex technical ideas into simple terms the user can reason about.

---

## Entry Points

## To run btst commands
on path : /Users/divyashree.agrawal/Projects/self/Indian-Stock-Market-API
source .venv/bin/activate

btst <command>              # installed (pip install -e .)
**Main commands**: `scan`, `analyze`, `simulate`, `positions`, `report`, `explain`

---

## Architecture Overview

The codebase follows a **layered architecture** with strict separation of concerns:

CLI Layer (src/cli/)
    ↓ invokes
Analysis Layer (src/analysis/) — simulation, regime detection, accuracy tracking
    ↓ uses
Core Business Logic (src/core/) — scoring engines, indicators, signal models
    ↓ uses
Data Layer (src/data/) — fetchers, client, caching
    ↓ calls
External APIs — yfinance, NSE, nsemine

**Key Design Principles**:
1. **Stateless scoring**: `scoring*.py` functions are pure — inputs → scores, no side effects, no external calls
2. **Precomputation**: Indicators calculated once per stock, reused across tier evaluations (critical for auto mode: 9 tiers × same indicators)
3. **Config-driven**: All thresholds, weights, penalties in `config.py` (single source of truth)
4. **Fail-open**: Data unavailability (VIX, delivery, fundamentals) skips gates rather than blocking
5. **Cache hierarchy**: In-memory (5-min) → disk (cross-process) → stale fallback → hardcoded

---

## Layer-by-Layer Deep Dive

### 1. Data Layer (`src/data/`)

#### `client.py` — StockClient
- **Role**: Coordinates all data fetchers, central cache (5-min TTL for stocks, 24-hr for indices)
- **Price fallback chain**: `fast_info.last_price` → `info.currentPrice` → `info.regularMarketPrice`
- **`fetch_stock_fast()`**: Lightweight fetch using only `fast_info` + pre-fetched metadata (sector/industry from DB cache)
- **`fetch_meta_bulk()`**: Parallel metadata fetch (10 workers) with SQLite caching (`stock_meta` table, daily TTL)

#### `stock_fetcher.py` — StockDataFetcher
- **OHLCV**: Primary via `yf.download()` (bulk, multi-symbol), fallback to sequential `yf.Ticker().history()`
- **Caching**: 2-hour TTL for daily OHLCV, 5-min for intraday
- **Freshness check**: `check_data_freshness()` — flags stale data (>30h weekdays, >72h weekends)
- **Partial candle handling**: If today's volume < 60% of 20d avg, use yesterday's completed candle for scoring

#### `index_fetcher.py` — IndexFetcher
- **NSE constituents**: Via `nse` library (`nse.listEquityStocksByIndex()`)
- **Fallback chain**: Valid cache (7-day TTL) → stale cache (1-year TTL) → hardcoded Nifty 50 list
- **NSE blocking**: Returns 403/404 permanently (not rate-limit) → stale cache is primary path
- **`classify_market_cap()`**: Uses Nifty 100 (large), Nifty Midcap 150 (mid), else small

#### `delivery_fetcher.py` — DeliveryFetcher
- **Thread-local sessions**: Each thread gets own `requests.Session` + cookie state (eliminates connection pool contention under parallel scan)
- **Cookie initialization**: Hits `nseindia.com` homepage first (`_init_cookies()`), then API calls
- **Dual fetch**: `nsemine` library → NSE API fallback
- **Caching**: 5-min in-memory + disk cache; None values cached for 60s (retry soon)
- **CRITICAL**: This live fetcher is live-only. Backtesting does NOT use it — sim reads delivery from the bhavcopy DB (`delivery_history`, via `bootstrap_bulk`). (Was "backtesting always gets delivery=0" — fixed in ROADMAP Task 3.)

#### `delivery_history.py` — DeliveryHistory
- **Per-stock 60-day rolling baseline** for z-score calculation
- **Bhavcopy-first delivery**: Last completed day's delivery % read from bhavcopy DB (deterministic, complete). Live per-symbol fetch (`DeliveryFetcher`) used only as fallback.
- **`record_delivery()`**: Appends daily delivery % to SQLite `delivery_history` table. **Removed from live scan** — was polluting history with intraday partials. Kept for tests + sim bootstrap.
- **`get_delivery_zscore()`**: Computes z-score vs 60-day mean/std (min 10 days history, 20 non-zero days). Now delegates to `get_delivery_zscore_as_of()` (sim's clean path).
- **`get_delivery_trend_score()`**: Long mode only — sustained accumulation trend over 20 days
- **`bulk_refresh_delivery()`**: One HTTP call/day refreshes all symbols (live path); 130-day backfill on first run
- **`bootstrap_bulk(symbols, start_date)`**: Sim path — backfills full-market bhavcopy from `start_date − 90d` (so day-1 trades have a z-score baseline) through today. Stores ALL EQ symbols (not just `symbols`) so sim+live share one complete store; applies the completeness guard so a sparse date is never marked done.
- **Retention**: `_DELIVERY_RETENTION_DAYS=730` (2y) — deep enough for sim backtests. Prune in `bulk_refresh_delivery` uses it (was 85d — too short for sim).
- **Completeness guard**: `_MIN_BHAVCOPY_EQ_ROWS=1500` — partial bhavcopy files (~100 rows despite HTTP 200) are not marked "done", forcing refetch. `any_incomplete` flag holds `last_refresh` back so same-day rescans retry. Applied in both `bulk_refresh_delivery` and `bootstrap_bulk`.

#### Other fetchers
- `futures_fetcher.py`: Front-month futures premium (BTST mode only, market hours)
- `earnings_fetcher.py`: NSE board meeting dates → yfinance calendar fallback
- `vix_fetcher.py`: India VIX from NSE (long mode suppression gate)
- `news_fetcher.py`: News headlines (unused in scoring, for LLM enrichment)
- `fii_fetcher.py`: FII cash-market net flow. `store_fii_today()` persists daily, `get_fii_signal(lookback_days=5)` returns dict (penalty, consecutive_selling, net_5d). Sustained net selling → confidence penalty. All modes; live-only (sim blind).

### 2. Core Business Logic (`src/core/`)

#### `screener.py` — BTSTScreener (Main Orchestrator)
- **Central method**: `_generate_signal_from_df()` — takes Stock + DataFrame, returns BTSTSignal
- **Smart-tiers**: `_best_tier_signal()` evaluates all holding periods for the mode, picks best via `(confidence / threshold) × risk_reward`
- **Precomputation optimization**: Indicators + S/R + RSI (14/21/28) calculated once, reused across tier iterations
- **Signal type determination**: `_determine_signal_type()` → `_compute_effective_threshold()` (single source of truth for thresholds)
- **RS determinism (v33)**: Partial-candle detection moved above RS block. RS computed from `completed_df` (drops today's moving partial bar). Both stock and Nifty endpoints anchored to last closed candle — kills intraday BUY/WATCH flap.
- **Post-scoring adjustments** (applied in order):
  1. Market regime: sideways −10, bear −25 (tier-aware scaling)
  2. Earnings gate: −10 if within `hold_gate + 2` days; force HOLD if inside window
  3. ATR volatility filter: −5 (warn) / −10 (heavy) based on tier-scaled thresholds
  4. Sector strength: ±3 pts
  5. Market breadth: penalty when few stocks above SMA20
  6. RS gate: must outperform Nifty for BUY in sideways/bear
  7. Weak fundamentals: −10 in btst/swing if score ≤ 1/5
  8. R:R gate: penalty if below mode floor (1.8 btst, 1.5 swing, 2.0 long)
  9. ADX floor (swing): ADX < 20 → force HOLD
  10. VIX gate (swing): VIX > 25 → force HOLD, VIX > 20 → −10 confidence
  11. Large cap gate (long): force HOLD if confidence < `LONG_MIN_CONFIDENCE_LARGE_CAP` (**75**, per config.py:135). NOTE: a tiered 65/bull-only-zone variant was tried in v16 and **REVERTED** (added bad bear-period large-cap trades). Trust config = 75.
  12. VIX gate (long): VIX > 20 → suppress
  13. FII gate (all modes): sustained FII net selling streak → confidence penalty + reasoning line (`fii_fetcher.get_fii_signal`, 5d lookback). Live-only — sim has no FII data.
  14. Ascending flag bonus: regime-weighted
  15. SL floor: never tighter than 1× ATR

#### `scoring.py` — BTST Mode (Stateless Pure Functions)
**Weights**: Volume 35%, Momentum 25%, Technical 28%, Pattern 12%

**Volume scoring**:
- Spike score (0-15): Volume spike × close-near-high qualifier (top 25% = full, bottom 50% = 0)
- Accumulation score (0-10): Up-day volume vs down-day volume ratio (tier-dependent lookback: short=3d, medium=5d, long=20d)
- Delivery score (0-15): Z-score path preferred (>1.5=max, >0.5=60%, >-0.5=30%); fallback to fixed thresholds

**Momentum scoring**:
- Price move: ATR-normalized (move_ratio = change% / ATR%). Sweet spot = 0.5-1.0× ATR
- 20d high breakout: Reduced for BTST (exhaustion signal)
- RS vs Nifty: Lookback 3d, scored +5/+4/+3/+2/-2/-3
- RS delta 1d: Today's stock change − Nifty change (+2/+1/-1, BTST only)
- Consolidation breakout: +3 pts (if not already at 20d high)

**Technical scoring**:
- RSI-14 zones: 50-65 ideal, >75 overbought (penalty), <40 downtrend (penalty)
- MACD: Histogram positive + rising = best
- SMA50: Price above = bullish, below = bearish
- ADX: <20 gates score (no trend), 20-30 = partial, ≥30 = full

**Pattern scoring**:
- Close position in day's range (0.0-1.0)
- Support/resistance proximity
- Bearish pattern detection (doji, shooting star, bearish engulfing)

#### `scoring_swing.py` — Swing Mode (7-15d)
**Weights** (config.py:109-112): **Volume 10%, Momentum 35%, Technical 40%, Pattern 15%**
**NOTE**: In-code comments still say "max=20" (volume) / "max=25" (momentum) — STALE. Weights read from config at runtime (10/35). Trust config.

**Volume scoring (max 10pts — delivery-only)**:
- **Spike score: ZEROED** (v25 sim — confirmed loss predictor: wins 2.3 vs losses 4.4, ~2× gap). Field kept for display.
- **Accumulation score: ZEROED** (v26–v28 — confirmed loss predictor across 3 consecutive runs: wins 6.4 vs losses 7.1–7.3). Field kept for display.
- **Delivery score (0–10pts, SOLE component)**: Z-score path (>1.5=max, >0.5=60%, >-0.5=30%); fixed-threshold fallback. **Sim now scores delivery from the bhavcopy DB** (ROADMAP Task 3 — `bootstrap_bulk` backfills the sim window incl. 90d baseline lead). Previously sim got delivery=0 and swing scored out of 90; that's fixed. Requires the sim's date range to be bootstrapped (the `simulate` command does this automatically).

**Momentum scoring (max 35pts)**:
- **60d high proximity (65% = ~23pts)**: PRIMARY signal. At/above 60d high = 65%, within −3% = 45%, within −7% = 15%, below −15% = −15% penalty. (Weight raised 0.40→0.65 — absorbed weight freed by zeroing ATR.)
- **5-day trend (35%/25%/12%/−25%)**: >4% = full, >2% = healthy, >0.5% = mild, flat = 0, <−1% = penalty
- **ATR-normalized 1d move: ZEROED** (was loss predictor — big up day = chasing → pullback). Field kept for correlation tracking.
- **Consolidation breakout: ZEROED for swing** (momentum universe has expanding ATR by definition — compression check never fires). Field kept for display.
- **RS vs Nifty**: Lookback 5d, scored +5/+4/+3/+2/-2/-3
- **RSI slope bonus**: +3 pts when RSI rising >3.0 in sideways/bear regimes

**Technical scoring (max 40pts)**:
- **RSI trending zone (45% = 18pts)**: 55-65 = ideal/full, 65-75 = extended/partial, 50-55 = early, >75 = overbought/negative, <40 = downtrend/hard negative
- **MACD histogram (30% = 12pts)**: Positive + rising = full, positive + flat = partial, negative + improving = minimal, deteriorating = negative
- **SMA50 alignment (35% = 14pts)**: >5% above + rising = full, >2% above + rising = partial, above but flat = minimal, below = negative
- **SMA200 slope (20% = 8pts)**: Rising >1% = structural bull, 0.2-1% = gentle up, -0.2 to 0.2 = flat, <-0.2 = declining, <-1% = bear
- **ADX gate**: <20 → whole technical score forced to 0 (no trend = no breakout setup)
- **ADX crossing-20 bonus**: +3 pts when ADX freshly crosses above 20 (trend confirmation)
- **ADX exhaustion penalty**: −3 pts when ADX falls ≥10pts from peak ≥35 (distribution phase)

**Pattern scoring (max 15pts)**:
- **Close position (6pts)**: Top quarter of day's range = full, top half = partial, lower half = 0
- **Trend alignment (6pts)**: Above SMA50 = +4, above EMA20 = +2, below SMA50 = −3
- **Candlestick bonus (3pts)**: Inside bar, bullish engulfing, **hammer** (sorted by strength, best one counts). **Hammer suppressed when stock is in uptrend** — same shape at top = hanging man, no bonus
- **Bearish reversal penalty**: Doji, shooting star, bearish engulfing at resistance
- **Distribution pattern hard gates (v32)**: Hanging man at resistance, doji at resistance, evening star at resistance → all force HOLD (live) / reject (sim). Swing only, all regimes. Evening star requires `near_resistance` guard — reduced false positives 40% on midcap universe.

#### `scoring_long.py` — Long Mode (20-30d)
**Weights**: Technical 30%, Momentum 40%, Volume 20%, Fundamentals 10%  
**NOTE**: Docstring says "Tech 35 / Fundamentals 30 / Mom 20 / Vol 15" — **WRONG**. Trust `config.py`.

- **Small cap filter**: < ₹20B market cap → `return None` (skip entirely)
- **RSI-21**: 50-62 ideal (70% of momentum weight). **History**: sub-weight 0.60→0.70→0.85 as we removed weaker signals (RS, 60d return) and shifted weight to best discriminator
- **60d return**: **REMOVED** (ret_max=0.00). Consistently inverted in 3/4 sim runs — stocks that moved 5-20% in 60d were as likely to reverse as continue
- **52w high proximity**: 5-15% below best zone (15% of momentum weight, down from 30%)
- **RS vs Nifty**: **DISABLED** (`LONG_MOMENTUM_RS_ENABLED=false`). 25d lookback showed wins 4.1 vs losses 4.1 — zero discrimination
- **SMA200 zones** (primary technical signal):
  - 3%+ above + fresh cross = full (was 1%, raised to avoid ceiling effect)
  - 10-20% above = confirmed breakout (best zone)
  - Below SMA200 = penalty
- **ADX gate**: Graduated penalty (<15=0, 15-20=30%↓, 20-30=20%↓, ≥30=full)
- **+DI/-DI filter**: Confirmed downtrend direction penalizes even high ADX
- **Flat base bonus**: +13 confidence (was 10; 1y sim: 80% WR, strongest pattern signal). **Extension gate**: don't buy if already 8%+ above base pivot (late entry)
- **VCP penalty**: −15 confidence (was −8; 1y sim: 33% WR, −19pp vs baseline)
- **Cup-handle**: Wired into screener (was only in paper_trader)
- **Fundamentals**: Binary gate only (score ≤1/5 → hard exclude, no points contribution)
- **SL multiplier**: 2.0×ATR (was 1.5×). 54% of trades were hitting SL — normal noise was stopping us out too early

#### `indicators/signals.py` — get_dynamic_target()
- **ATR-based targets & stops**: Target = ATR × 0.15 × holding_days, SL = ATR × 1.5
- **Tiered caps**: Short/Mid/Long caps wired up in function (signals.py:87-108) via `market_cap_category` parameter
- **SL floors**: Mid tier ≥ 3.5%, Long tier ≥ 4.0%
- **Support-anchored SL**: Places SL just below nearest swing support with buffer
- **BTST SL**: Anchored to day's low + 0.3% buffer (stock-specific, not uniform ATR cap)

#### `patterns_long.py` — Flat Base Detection
- Detects tight consolidation (3-6 weeks, <15% range, volume drying up)
- Used for long mode bonus (+10 confidence)

### 3. Analysis Layer (`src/analysis/`)

#### `market_regime.py` — RegimeDetector
- **Classification**: Bull = Nifty > EMA50 & EMA200, ADX>25; Bear = Nifty < EMA50 & EMA200, ADX>25; Sideways = else
- **PCR adjustment**: Put-Call Ratio adds ±5pts to threshold
- **Caching**: In-memory (60-min) → disk (5-min) → last-known fallback
- **Nifty history**: Returned for RS calculations (timezone-stripped before alignment)

#### `accuracy_tracker.py`
- Tracks live signal outcomes vs actuals
- Correlates component scores with win rates
- Identifies which sub-scores predict success

#### `fundamentals_fetcher.py`
- Screener.in scraping + yfinance fallback
- Returns 0-5 score (PE, D/E, ROE, promoter holding)
- ROE fallback: `eps / bookValue` when ROE unavailable
- Caches in `stock_meta` table (daily TTL)

### 4. Trading Layer (`src/trading/`)

#### `position_tracker.py` — PositionTracker
- **DB-backed**: SQLite `positions` table (replaced old JSON files)
- **Daily refresh**: Fetches current prices, updates trailing stops, P&L, days held
- **Exit logic**: Hard SL, trailing SL (activates at +6%), target, time expiry
- **Pyramid**: Adds at +4% (50% of original size), max 25% capital in one stock
- **SL grace period**: 7 days (ignores SL to allow recovery from noise)

#### `position_sizer.py` — PositionSizer
- Capital-aware sizing with confidence multiplier (0.5/0.75/1.0)
- Max 8% capital per trade, 60% deployed max, 8 open positions max
- Min position value: ₹10,000

#### `recovery_analyzer.py`
- Assesses underwater positions
- Recommendations: HOLD, AVERAGE, WAIT, EXIT
- Considers: loss depth, days remaining, fundamentals, market regime, sector

### 5. Market Context (`src/market/`)

#### `sector_strength.py` — SectorStrength
- Sector vs Nifty performance (30-day return)
- **Dual cache**: In-memory (30-min) + disk (`data/cache/sector_*.json`)
- **Must pass BOTH sector AND industry** to `get_adjustment()` — industry takes priority
- **Asymmetric adjustment**: −5 pts for weak (below SMA20), +3 pts for strong (above SMA50) — live code uses these exact values

#### `breadth.py` — MarketBreadth
- Advance/decline ratio, % stocks above SMA20
- Penalty applied when breadth is weak (distribution phase detection)

#### `events_calendar.py`
- F&O expiry dates, RBI policy, Fed meetings, Budget dates
- Earnings proximity check (affects signal scoring)

### 6. CLI Layer (`src/cli/`)

#### `scanning.py` — Main scan command
- **Bulk scan path**: `yf.download()` (OHLCV) → parallel ThreadPoolExecutor (15 workers) for delivery+fundamentals → sequential CPU scoring
- **Modes**: `btst` (1-5d), `swing` (7-15d), `long` (20-30d), `auto` (best tier across all 9)
- **Sources**: Symbols, indices, watchlist, file, portfolio positions
- **Filtering**: Min confidence, top N, exact days vs smart-days

#### `report.py` — Unified reporting command
- **`btst report --source live`**: Replaces old `btst accuracy`. Summary stats, breakdowns by mode/tier/regime/confidence band, trade log, component correlation for live signals.
- **`btst report --source sim`**: New capability — same breakdowns on historical simulation data.
- **Deleted**: `accuracy.py` CLI command (old `btst accuracy`).
- **Positions cleanup**: Removed dead outcomes display code from `positions.py` (was shadowed by `outcomes.py` group, unreachable).

#### `_group.py`
- Click group setup, Rich console, accuracy_tracker singleton

### 7. Storage (`src/storage/`)

#### `database.py` — DatabaseManager
- **Single SQLite DB**: `data/btst.db`
- **Tables**: `positions`, `signal_records`, `delivery_history`, `stock_meta`, `watchlist`, `profile`, `cache`
- **Lazy initialization**: Tables created on first access
- **Column migrations**: New columns added via ALTER TABLE (graceful upgrades)

#### `profile.py` — UserProfile
- **SQLite-backed**: Stored in `btst.db` `profile` table (key-value pairs). Migrated from `data/profile.json` on first run.
- Default fields: capital, risk_per_trade_pct, default_indices, default_holding_days, default_scan_mode
- `get_lookback_days()` returns `default_holding_days × 2` (or `PORTFOLIO_LOOKBACK_DAYS` fallback)

#### `cache_store.py` — DiskCache
- Simple JSON-based disk cache with TTL
- Used for: sector data, delivery %, regime, stock metadata

---

## Models (`src/core/models/`)

### BTSTSignal (Primary Signal Model)
- **Fields**: symbol, signal_type, confidence, component scores (volume/momentum/technical/pattern), risk metrics (entry, SL, target, R:R), technical indicators (RSI, MACD, ADX), holding period, RS value, delivery data, market regime
- **Sub-scores**: `volume_spike_score`, `volume_accum_score`, `delivery_score` (for correlation analysis)
- **`is_strong_signal` property**: Checks against `MIN_CONFIDENCE_THRESHOLD`

### Stock (Price Data Model)
- Fields: symbol, price, change, volume, market_cap, sector, industry
- Properties: `is_gain`

### Position (Portfolio Position)
- Tracks: entry, SL, targets, current P&L, days held, trailing stop, pyramid status
- Actions: HOLD, ADD, AVERAGE, EXIT, WATCH

---

## Configuration (`config.py`)

**150+ tunable settings**. Loads `.env` if present.  
**Key thresholds**:
- `MIN_CONFIDENCE_THRESHOLD=75` (btst)
- `MIN_CONFIDENCE_SWING=80`
- `MIN_CONFIDENCE_LONG=60`

**Weight validation**: Must sum to 100 per mode (raises ValueError at import).

**SCORING_VERSION**: 34 (v33 RS determinism, v34 bhavcopy delivery). Bump when scoring logic changes (invalidates caches).

---

## Data Flow (Bulk Scan)

```
1. Resolve symbols (indices → symbol list)
2. Fetch OHLCV bulk via yf.download() (2h cache)
3. Fetch metadata bulk (sector, industry, earnings) — parallel, DB cached
4. Fetch delivery % — parallel (15 workers)
5. Fetch fundamentals — parallel (long/auto mode only)
6. Fetch market regime (cached, 60-min)
7. Fetch sector strength (cached, 30-min)
8. Fetch market breadth
9. For each symbol:
   a. Build Stock object from OHLCV
   b. Calculate all indicators (once)
   c. Calculate S/R levels (once)
   d. Pre-compute RSI for all periods (once)
   e. For each tier (smart-days):
      i. Calculate component scores
      ii. Sum confidence
      iii. Apply post-scoring adjustments
      iv. Determine signal type
   f. Pick best tier via (confidence/threshold) × R:R
   g. Create BTSTSignal
10. Filter by min confidence, sort, display top N
```

---

## Critical Technical Rules

1. **Stateless scoring**: `scoring*.py` functions must NOT make external calls or have side effects
2. **Timezones**: Always strip timezone before `isin()` comparisons between stock and Nifty history
3. **Price fallback**: `fast_info.last_price` → `info.currentPrice` → `info.regularMarketPrice`
4. **Delivery %**: Live-only — backtesting always uses 0
5. **RSI warmup**: Needs 3 months of data (14+ candles for Wilder's smoothing)
6. **Partial candle**: If volume < 60% of 20d avg, use yesterday's completed candle. RS calculations also drop today's partial bar — both stock and Nifty anchored to last closed candle (v33).
7. **Delivery source**: Live delivery % comes from bhavcopy (completed day), not intraday per-symbol fetch. `record_delivery` no longer called during live scan (v34).
8. **Sector strength**: Must pass BOTH `sector` AND `industry` to `get_adjustment()`
9. **Auto mode**: Fetches 1y OHLCV (needs SMA200). BTST/swing fetch 3mo.
10. **Consistency**: `analyze` and `scan` use identical `_best_tier_signal()` dispatch

---

## Known Gotchas & Anti-Patterns

1. **`scoring_long.py` docstring is WRONG**: Says "Tech 35 / Fundamentals 30 / Mom 20 / Vol 15" but config.py defines Tech 30 / Mom 40 / Vol 20 / Fundamentals 10. **Always trust config.py.**
2. **`models/signals.py`**: `delivery_score` max is 17 (Pydantic bound is `le=20` for flexibility, but actual max ~17)
3. **Tiered target caps**: `MAX_TARGET_*_SHORT/MID/LONG` ARE wired up in `get_dynamic_target()` (signals.py:87-108), BUT most callers (screener.py, paper_trader.py, position_tracker.py) omit `market_cap_category`, leaving it at default "large_cap". Mid/small-cap stocks incorrectly use large_cap target caps.
4. **Signal persistence gate**: Was removed; `scan_persistence.py` is dead code
5. **Long mode small-cap filter**: < ₹20B market cap → `return None` (skip entirely)
6. **`get_dynamic_target()` caller mismatch**: screener.py passes `support_level=round(support, 2)` as keyword arg, but omits `market_cap_category`, so mid/small-cap stocks incorrectly use large_cap target caps.
7. **Dual scoring paths (architectural debt)**: `screener.py` and `paper_trader.py` implement gates independently. See **Signal Pipelines** below for exact divergences and update checklist.
8. **Checking sim history — two paths, one trap**:
   - **Files**: `data/sim_results/*.md` contains every sim run (v18→current) with WR, correlation tables, and changelogs. These are the ground truth.
   - **DB**: `btst outcomes --source simulation --mode swing` pulls from `signal_records` table, but **all scoring versions are mixed together** (v18 through v31+) with no version filter. Do not use DB queries for historical sim analysis unless you filter by `scoring_version` column (doesn't exist yet). Always point to `data/sim_results/` files instead.

---

## Testing & Validation

**Test suite exists in `tests/` directory (18 files, pytest-based).**

| Test File | Coverage |
|-----------|----------|
| `test_scoring.py` | BTST mode scoring engine |
| `test_scoring_swing.py` | Swing mode scoring (7-15d) |
| `test_scoring_long.py` | Long mode scoring (20-30d) |
| `test_signal_pipeline.py` | End-to-end signal generation |
| `test_coverage_gaps.py` | SL floor, tier selection, ADX slope bonus |
| `test_consolidation_phase7.py` | Phase 7 consolidation breakout |
| `test_delivery_zscore_phase6.py` | Phase 6 delivery z-score |
| `test_rs_phase5.py` | Phase 5 relative strength |
| `test_swing_sr_phase8.py` | Phase 8 swing S/R |
| `test_futures_premium_phase9.py` | Phase 9 futures premium |
| `test_regime_and_delivery.py` | Regime detection + delivery fetcher |
| `test_accuracy_tracker.py` | Signal outcome tracking |
| `test_paper_trader.py` | Paper trading simulation |
| `test_position_tracker.py` | Position management |
| `test_recovery_analyzer.py` | Underwater position analysis |

**Deterministic fixtures** in `tests/fixtures.py`:
- `bullish_df()` — 90d moderate uptrend, RSI~61, ADX~34
- `bearish_df()` — 90d downtrend ~-20%
- `sideways_df()` — 90d oscillating ±2.5%
- `breakout_df()` — 85d flat + 5d explosive breakout
- `overbought_rsi_df()` — RSI > 90 (overbought test)
- `tight_consolidation_breakout_df()` — triggers consolidation breakout detection
- `bullish_year_df()` — 252d for 52-week high/low tests

**Validation workflow**:
1. `pytest` — Run full test suite
2. `btst test-fetcher` — Verify data connectivity (yfinance, NSE)
3. `btst scan --mode auto --top 5` — End-to-end signal pipeline
4. `btst simulate --indices nifty50 --period 6mo --mode <mode>` — Before tuning thresholds

**After scoring changes**:
- Bump `SCORING_VERSION` in config.py (invalidates caches)
- Run `pytest` to catch regressions
- Run `btst simulate` to validate WR impact

**Validated empirical findings**:
- Volume is the strongest positive signal correlator (highest sub-score correlation with wins)
- RSI zone score is noisy — inverted correlation even when positive side included; overbought penalty does more useful work than positive scoring
- SMA200 slope raise improved win rate by filtering weaker entries
- Lowering RSI weight → fewer marginal entries pass floor = quality filter effect
- **2026-05-28 swing sims**: RSI sub-weight 0.45→0.15 lifted WR 56.8%→66.7%; zeroing RSI positive side (keeping only penalties) lifted to 70.4%. RSI is a level signal that adds noise in Indian markets — only downside (overbought penalty) matters
- **2026-05-31 swing v32**: Bearish distribution hard gates added (hanging man/doji/evening star at resistance). Gate inert on 109-stock universe — WR flat at 57.1% (63 trades). Evening star `near_resistance` guard cut false positives 40% with zero trade count impact.
- **Universe expansion (midcap150)**: Adding 150 midcaps to 109 large-caps dropped WR 57.1%→52.1%. Midcap-only standalone = 53.1% WR. Verdict: do not expand — midcap volatility not calibrated, crowds better large-cap slots.
- **What didn't work**: ADX floor 20→25 worsened WR; pivot proximity replacement regressed; consolidation breakout recalibration never fires (ATR expansion in momentum universe makes 0.70 threshold unreachable for Indian large caps, min observed ~0.76); universe expansion (midcap150) degraded WR
- **Sideways/bear regime**: All 8 losses came from sideways/bear; existing −10 penalty insufficient — needs heavier regime filter
- **Pattern score saturation**: Non-discriminating at 10-12 pts for both wins/losses — low predictive power
- **NSE library v2.1.2 broken**: delivery data was 0 in all previous sims; upgrade to v3.0.0 fixed historical delivery

---

## Long Mode: Evolution & Dead Ends (v14 → v18)

**Status: Frozen at v14 (SCORING_VERSION=18). Not actively tuned.**

### Flow Fixes (correctness, not tuning)

| File | Fix | Why |
|------|-----|-----|
| paper_trader.py | `completed_row` → `completed_df` for pattern detection | Was using partial candle |
| paper_trader.py | `regime` param passed to `calculate_long_momentum_score` | Was always passing "unknown" |
| paper_trader.py | `rs_value` passed to long momentum scorer | Was missing, RS pts always 0 in sim |
| paper_trader.py | SL multiplier uses `ATR_STOP_LOSS_MULTIPLIER_LONG` | Was using BTST multiplier for long trades |
| paper_trader.py | VCP / cup-handle detection wired in | Missing entirely from sim path |
| screener.py | Confidence normalized 0-100 before pattern adjustments | Raw 0-90 scale vs sim 0-100 — divergence |

### Scoring Changes (v14 final)

| What | Change | Evidence |
|------|--------|----------|
| 60d return | Removed (`ret_max` 0.10 → 0.00) | Inverted signal in 3/4 sim runs |
| RSI sub-weight | 0.60 → 0.70 | Best momentum predictor across runs |
| prox52w sub-weight | 0.20 → 0.30 | Mild positive, absorbed freed weight |
| SMA200 best zone | 0.55 → 0.65 of technical weight | Only consistently predictive technical component |
| SMA200 fresh cross | 0.40 → 0.50 | Raised alongside best zone |
| SMA200 extended | 0.20 → 0.25 | Raised proportionally |
| SMA200 below penalty | 0.30 → 0.35 | Harder penalty for sub-200 |
| RSI slope bonus | Removed | After flow fixes, correctly fired and pushed borderline signals past RS gate → 38.4% WR regression in 2y sim |

### Config Additions

| Key | Value | Why |
|-----|-------|-----|
| `ATR_STOP_LOSS_MULTIPLIER_LONG` | 2.0 | 54% SL hit rate at 1.5×; 25d holds hit normal noise |
| `RS_LOOKBACK_LONG` | 25 (was 10) | Short-term RS predicts mean reversion, not continuation |

### Pattern Detection

| What | Change |
|------|--------|
| `detect_flat_base` | Added `max_extension_pct=8.0` gate — reject if >8% above base high (O'Neil late-entry rule) |
| VCP detection | Wired into screener (was only in paper_trader) |
| Cup & handle detection | Added to screener (tracking only, no confidence adjustment) |

### Tests Updated

| Test | Change |
|------|--------|
| `test_scoring_long.py` | `test_strong_20d_return_scores_more` → `test_60d_return_disabled_equal_scores` (ret_max=0) |
| `test_scoring_long.py` | `test_negative_60d_return_penalised` → `test_ret60d_pts_always_zero` |
| `test_consolidation_phase7.py` | 8 tests: bool assertions → int (`detect_consolidation_breakout` returns quality tier 0-3) |

### What Was Tried and Reverted (v16)

| Change | Why reverted |
|--------|--------------|
| RSI sub-weight 0.70→0.85 | Ceiling effect — both winners/losers hit max, no discrimination |
| prox52w 0.30→0.15 | Paired with above |
| RS disabled | 2y sim showed no net benefit |
| Large cap gate 75→65 (tiered) | DB evidence was bull-period only; 2y sim added bad bear-period large-cap trades |
| Flat base bonus +10→+13 | 2y sim showed no improvement with ceiling effect present |
| VCP penalty −8→−15 | Reverted with rest of v16 |
| SMA200 fresh cross 1%→3% | No isolation benefit with ceiling present |

**Net result of v16**: 36.6% WR (2y) vs 41.8% baseline — reverted entirely.

### Root Cause Never Solved

Scoring has a **ceiling effect** — universe (105 index stocks) is too clean. All passing stocks score 95%+ of momentum max. Gates do all discrimination; scores are noise. Flat base (57.9% WR, +21pp) is the only signal that escapes this. Would need universe expansion (Nifty100 + Midcap150) or a fundamentally different signal architecture to fix.

---

## Market-Specific Knowledge

- **NSE settlement**: T+1 (BTST = Buy Today Sell Tomorrow)
- **F&O expiry**: Weekly (Thu) + Monthly (last Thu) — affects volatility
- **Delivery %**: Institutional footprint. Same 45% can be bullish or bearish depending on stock's own history (hence z-score)
- **yfinance delay**: 15-20 min delayed — OK for EOD, not intraday
- **NSE cookie requirement**: Must hit homepage first before API calls
- **Market cap tiers**: Large ≥ ₹2T, Mid ₹20B–₹2T, Small < ₹20B



## File Quick Reference

| File | Purpose |
|------|---------|
| `config.py` | 150+ tunable settings. Source of truth for all weights/thresholds. |
| `src/core/screener.py` | Main orchestrator. `_best_tier_signal()` selects best holding period. |
| `src/core/scoring.py` | BTST mode scoring (stateless pure functions). |
| `src/core/scoring_swing.py` | Swing mode (7-15d). |
| `src/core/scoring_long.py` | Long mode (20-30d). **Docstring weights are wrong; trust config.py.** |
| `src/data/client.py` | `StockClient` coordinates all fetchers. 5-min cache. |
| `src/data/stock_fetcher.py` | OHLCV via yfinance. Bulk fetch via `yf.download()`. |
| `src/data/delivery_fetcher.py` | NSE delivery %. Thread-local sessions. Live-only. |
| `src/analysis/market_regime.py` | Bull/sideways/bear detection from Nifty EMA position. |
| `src/cli/report.py` | Unified live+sim report: summary stats, breakdowns by mode/tier/regime/confidence band, trade log, component correlation |
| `src/analysis/paper_trader.py` | Historical simulation engine (portfolio-aware). |
| `src/trading/position_tracker.py` | DB-backed position management. |
| `src/storage/database.py` | SQLite schema + migrations. |

---

## Signal Pipelines

There are **three separate signal generation paths** in the codebase. Every new gate must be manually mirrored across all paths that should enforce it.

### Pipeline 1: Live Screener (`src/core/screener.py`)

**Entry**: `scan` / `analyze` CLI commands → `BTSTScreener._generate_signal_from_df()`

**Data**: Live `Stock` object (has market_cap, sector, industry) + OHLCV DataFrame with pre-computed indicators

**Gate order** (exact):
1. Long VIX pre-gate (suppress if VIX > gate, before scoring)
2. Base scoring (mode-specific: BTST/Swing/Long scoring modules)
3. ATR volatility filter (−5 warn / −10 heavy)
4. Sector strength (−5 weak, +3 strong)
5. Market breadth penalty
6. Earnings filter (−10 approaching, force HOLD inside window)
7. Reasoning lines (delivery z-score, RS, futures premium, consolidation breakout)
8. Ascending flag bonus (+3 bull, +1 sideways)
9. Weak fundamentals penalty (−10 btst/swing if ≤1/5)
10. R:R penalty (proportional, not hard reject)
11. Signal type determination (`_determine_signal_type` with RS gate)
12. Earnings force HOLD (second check)
13. Swing ADX floor (<20 → force HOLD)
14. Swing VIX gate (>25 → force HOLD, >20 → −10)
15. Long large-cap gate (<75 confidence → force HOLD)
16. FII gate (all modes): sustained FII net selling → confidence penalty (live-only)

**Update rule**: When adding a new gate → add it in `_generate_signal_from_df()` at the appropriate position in the sequence above.

---

### Pipeline 2: Paper Trader (`src/analysis/paper_trader.py`)

**Entry**: `simulate` CLI command → `PaperTrader.run()` → `_try_open_tier()`

**Data**: Historical OHLCV DataFrame (no live `Stock` object; sector/industry in separate `_stock_meta` dict). Delivery from historical bhavcopy.

**Gate order** (exact, post ROADMAP Task 1 alignment — now mirrors live):
1. Base scoring (same scoring functions as live)
2. ATR volatility penalty (−5 / −10)
3. Sector strength (+3 / −5)
4. Market breadth penalty
5. **Ascending flag bonus** (btst/swing, regime-weighted) — *aligned Task 1*
6. **R:R proportional penalty** (`min((floor−rr)*10, 15)`, NOT hard reject) — *aligned Task 1*
7. Signal type gate (`_signal_type` with RS gate)
8. Swing ADX floor (reject if < `SWING_ADX_FLOOR`) — *moved after signal_type, Task 1*
9. Swing VIX gate (reject if > VIX_HIGH, −10 if > VIX_LONG_GATE) — *moved after signal_type*
10. Swing distribution pattern hard gate — *moved after signal_type*
11. Swing sector-sideways gate (reject if sideways & sector_adj<0) — *moved after signal_type*
12. Long large-cap gate (reject if below threshold) — *moved after signal_type*
13. Position sizing

**Still missing (data-blocked — intentionally NOT mirrored)**:
- ❌ **Earnings filter** — no historical earnings source (`earnings_fetcher` fetches only upcoming dates). Would need a historical earnings DB. Deferred.
- ❌ **FII gate** — `fii_fetcher` confirms historical FII is NOT available via free NSE API; `fii_history` only accumulates forward. Permanent sim blind spot.
- ❌ **Weak fundamentals penalty** — skipped to avoid look-ahead (sim only has *current* fundamentals snapshot; applying to past trades = look-ahead bias). Revisit if a fundamentals-history table is built.
- ❌ **Futures premium** (btst-only, live intraday) / **Long VIX pre-gate** — out of swing scope.

**Update rule**: When adding a new gate → add it in `_try_open_tier()` AND mirror the exact ordering from live. If the gate uses live-only data (futures premium, live VIX, FII, earnings), decide if it can be approximated historically or skipped with a comment.

---

### Update Checklist (for any new gate)

When adding a scoring gate or adjustment:

- [ ] **Live screener** (`screener.py:_generate_signal_from_df`) — add at correct position in gate sequence
- [ ] **Paper trader** (`paper_trader.py:_try_open_tier`) — mirror gate, adjust for historical data availability
- [ ] **Config.py** — add any new threshold/constant
- [ ] **Tests** — add test coverage in `test_signal_pipeline.py` or `test_paper_trader.py`
- [ ] **Bump `SCORING_VERSION`** — invalidates caches
- [ ] **Document in CLAUDE.md** — update gate ordering tables above

---

## Swing Trade Algorithm (Summary)

Reproduces `_best_tier_signal()` flow for swing mode (7–15 d).

**1. Base Scoring (max 100)**
- **Volume (10 pts)** — delivery z-score ONLY (live-only; spike + accumulation both zeroed as confirmed loss predictors). Sim = 0.
- **Momentum (35 pts)** — 60d high proximity PRIMARY (~23 pts), 5d trend (~12 pts), RS vs Nifty (±5), RSI slope bonus (+3 in sideways/bear). ATR 1d move + consolidation breakout both zeroed.
- **Technical (40 pts)** — RSI trending zone (18 pts), MACD histogram (12 pts), SMA50 alignment (14 pts), SMA200 slope (8 pts). ADX < 20 gates whole technical score to 0. ADX cross-20 bonus (+3), ADX exhaustion penalty (−3)
- **Pattern (15 pts)** — close position in range (6 pts), trend alignment (6 pts), candlestick bonus (3 pts), bearish reversal penalty

**2. Post-Scoring Adjustments (in order)**
1. Market regime: sideways −10, bear −25
2. ATR volatility filter: −5 (warn) / −10 (heavy)
3. Sector strength: ±3 pts
4. Market breadth penalty
5. Earnings: −10 if approaching; force HOLD if inside window
6. Ascending flag bonus: bull = full, sideways = partial, bear = 0
7. Weak fundamentals (score ≤ 1/5): −10
8. R:R gate: penalty if below 1.5 floor
9. RS gate: must outperform Nifty for BUY in sideways/bear (_determine_signal_type)
10. Distribution pattern gate (swing): Hanging man / doji / evening star at resistance → force HOLD
11. VIX gate: VIX > 25 → force HOLD, VIX > 20 → −10 confidence
12. ADX floor: ADX < 20 → force HOLD
13. FII gate: sustained FII net selling streak → confidence penalty (live-only; sim blind)

---
