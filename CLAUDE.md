# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Active Plan

~~Signal quality improvements (Phases 5–9)~~ — **All complete.** ~~RS gate~~ ✓5, ~~delivery z-score~~ ✓6, ~~consolidation breakout~~ ✓7, ~~swing pivot S/R~~ ✓8, ~~futures premium~~ ✓9.

---

## Project Overview

**BTST Stock Screener** — A Python CLI tool for "Buy Today Sell Tomorrow" stock screening and algorithm-based trading signals for Indian stock markets (NSE/BSE). Generates BUY/HOLD/WATCH signals with confidence scores (0–100) based on technical analysis.

## Commands

```bash
# Install in development mode
pip install -e .

# Run CLI
python main.py <command>
# or (if installed)
btst <command>

# Common commands
btst scan --index nifty50 --min-confidence 75
btst scan --symbols RELIANCE,TCS --holding-days 5
btst scan --mode auto --indices nifty50,niftybank --top 10
btst scan --mode swing --indices nifty50 --debug        # shows all stocks pre-filter
btst analyze INFY --holding-days 3
btst analyze INFY --mode auto                           # smart-days dispatch
btst backtest --index nifty50 --period 6mo
btst fetch --symbols RELIANCE
btst test-fetcher         # Test data connectivity
btst regime               # Current market regime (bull/sideways/bear)
btst events               # Market events calendar
btst dashboard            # Daily overview

# Install dependencies
pip install -r requirements.txt
```

No automated test suite exists. Validation is done via the CLI commands above (especially `btst test-fetcher` and `btst scan`).

## Architecture

### Layered Structure

**Data Layer** (`src/data/`):
- `index_fetcher.py` — NSE index constituents via `nsemine`/`nse` libraries
- `stock_fetcher.py` — OHLCV data via `yfinance` (appends `.NS`/`.BO` suffixes); uses `fast_info.last_price` as primary price source
- `delivery_fetcher.py` — NSE delivery % (live only; backtesting sets this to 0); requires homepage cookie init before API calls
- `delivery_history.py` — Per-stock 60-day delivery % history for z-score baseline (Phase 6)
- `futures_fetcher.py` — Front-month futures premium over spot (Phase 9, BTST mode only)

**Core Business Logic** (`src/core/`):
- `indicators/momentum.py` — RSI (Wilder's), MACD
- `indicators/trend.py` — SMA, EMA, ADX, Support/Resistance
- `indicators/volatility.py` — ATR, Bollinger Bands, Volume Spike
- `indicators/signals.py` — Composite signals (close_position, dynamic_target, trailing_stop)
- `models/market.py` — `Stock`, `StockList`, `SearchResult` (Pydantic)
- `models/signals.py` — `BTSTSignal`, `SignalRecord`, `BacktestSignal`, `BacktestRun`; `delivery_score` max is 20 (le=20)
- `models/positions.py` — `Position`, `Portfolio`, `PositionSizing`, `RecoveryAssessment`

**Signal Engine** (`src/core/screener.py` + `src/core/scoring.py`):
- `BTSTScreener` — multi-mode scoring with mode-specific weights:
  - BTST: Volume 35% + Momentum 25% + Technical 28% + Pattern 12%
  - Swing: Volume 20% + Momentum 25% + Technical 40% + Pattern 15%
  - Long: Volume 15% + Momentum 20% + Technical 35% + Fundamentals 30%
- Market regime adjustment: bull (+0%), sideways (−10%), bear (−25%)
- Smart-days dispatch: `_best_tier_signal` tries tier representatives and picks the highest-ranked signal; used by both `scan` and `analyze` (consistent behavior)
- `analyze_stock` uses `_best_tier_signal` unless `--exact-days` — matches scan logic exactly
- Dynamic targets/stop-losses calculated from ATR × market-cap-based multipliers
- Pure scoring functions in `scoring.py` (stateless); orchestration in `screener.py`
- RS gate (Phase 5 ✓): stock must outperform Nifty (>+2% for BUY, >0% for WATCH in sideways/bear) — timezone-normalized before comparison
- RS delta 1d (BTST short tier only): `stock_change_1d - nifty_change_1d` scored as momentum bonus (+2/+1/-1 pts); differentiates alpha from beta riding
- Earnings penalty: −10 confidence if earnings within `hold_gate + 2` days; force HOLD if earnings inside holding window
- Delivery z-score (Phase 6 ✓): z-score of delivery % vs per-stock 60d rolling baseline
- Consolidation breakout (Phase 7 ✓): ATR 10d avg < 0.7× ATR 20d avg = consolidation; close > 10d range high = breakout; +3 pts momentum bonus (BTST + swing)
- Futures premium (Phase 9 ✓, BTST only): front-month futures premium over spot

**Smart-tiers by mode:**
- btst: `[1, 3, 5]`
- swing: `[7, 10, 15]`
- long: `[20, 25, 30]`
- auto: `[1, 3, 5, 7, 10, 15, 20, 25, 30]`

**High-Level API** (`src/data/client.py`):
- `StockClient` — Coordinates IndexFetcher + StockDataFetcher + yfinance; 5-min cache TTL for stocks, 24-hr for index lists
- Price: `fast_info.last_price` → `currentPrice` → `regularMarketPrice` (fallback chain)

**CLI** (`src/cli/` package):
- Split by domain: `scanning.py`, `positions.py`, `market.py`, `profile.py`, `watchlist.py`, `accuracy.py`, `dashboard.py`
- Shared setup in `_group.py` (Click group, console, accuracy_tracker); helpers in `_helpers.py`
- Entry point: `main.py` → `src/cli/__init__.py`
- `scan` supports `--mode [btst|swing|long|auto]`, `--debug` (pre-filter table), `--top N`, `--indices` (comma-separated)
- Score display derives effective mode from signal's actual holding period (correct weights for auto mode)
- Volume max displayed as `/27 (no delivery data)` when delivery unavailable in btst mode
- RSI displayed as `RSI(14):` with explicit period label
- No signal persistence gate — all signals that pass threshold + RS gate shown directly

**Position & Risk Management** (`src/trading/`):
- `position_sizer.py` — Capital-aware sizing with pyramid strategy
- `position_tracker.py` — JSON-backed open positions (`data/positions.json`); supports multiple portfolios
- `recovery_analyzer.py` — HOLD/AVERAGE/EXIT recommendations
- `portfolio_importer.py` — Import broker CSV exports (Zerodha format) into position tracker

**Analysis & Backtesting** (`src/analysis/`):
- `backtester.py` — `BacktestRunner` (6mo–3y historical periods)
- `accuracy_tracker.py` — Tracks signal vs. actual outcomes
- `market_regime.py` — Bull/sideways/bear detection (60-min cache); bull = Nifty above 200d EMA, bear = below 50d EMA; nifty_history stored tz-naive (stripped before store)
- `avg_candidates.py` — Signal-based averaging analysis (6 signals, 0–100% sizing recommendation)
- `fundamentals_fetcher.py` — Screener.in scrape + yfinance fallback; returns 0–5 score (PE, D/E, Rev growth, Margin, ROE); ROE fallback: `eps / bookValue` when `returnOnEquity` is None
- `backtest_report.py` — `BreakdownStats`; `avg_return_pct`/`avg_loss_pct` return None (not 0) when no data

**Market Context** (`src/market/`):
- `sector_strength.py` — Sector performance relative to Nifty; dual cache: in-memory (30-min) + disk (`data/cache/sector_*.json`, 30-min TTL) — survives process restarts; passes `industry` param to `get_adjustment` for precise index mapping
- `breadth.py` — Market breadth (advance/decline, % above SMA)
- `events_calendar.py` — F&O expiry, RBI, Fed, Budget dates
- `market_hours.py` — IST market hours validation

**Storage** (`src/storage/`):
- `database.py` — SQLite `DatabaseManager` (`data/backtest.db`)
- `profile.py` — Read/write user profile (`data/profile.json`); exposes `get_lookback_days()`

**Helpers** (`src/helpers/`):
- `formatters.py`, `display.py`, `validators.py`, `exporters.py`, `watchlist.py`
- `scan_persistence.py` — exists but unused; signal persistence gate removed (was hiding valid signals)

**Configuration** (`config.py`):
- 150+ settings; loads `.env` if present
- Key thresholds: `MIN_CONFIDENCE_THRESHOLD=75`, `VOLUME_SPIKE_THRESHOLD=1.5`, `ATR_STOP_LOSS_MULTIPLIER=1.5`
- BTST weights: `VOLUME_WEIGHT=35`, `TECHNICAL_WEIGHT=28`, `MOMENTUM_WEIGHT=25`, `PATTERN_WEIGHT=12`
- Swing weights: `SWING_VOLUME_WEIGHT=20`, `SWING_TECHNICAL_WEIGHT=40`, `SWING_MOMENTUM_WEIGHT=25`, `SWING_PATTERN_WEIGHT=15`
- Long weights: `LONG_VOLUME_WEIGHT=15`, `LONG_TECHNICAL_WEIGHT=35`, `LONG_MOMENTUM_WEIGHT=25`, `LONG_FUNDAMENTALS_WEIGHT=25`
- `DEFAULT_HOLDING_PERIOD=30`

### Shims (Backward Compatibility)

`src/models.py`, `src/indicators.py`, `src/data_fetcher.py`, `src/delivery_fetcher.py`, and `src/utils.py` are thin re-export shims. The real implementations live in `src/core/` and `src/data/`.

### Data Files

| Path | Purpose |
|---|---|
| `data/profile.json` | User capital and preferences |
| `data/watchlist.txt` | Stock symbols (one per line) |
| `data/positions.json` | Active trading positions (default portfolio) |
| `data/portfolios/` | Per-portfolio position JSON files (e.g. `divyashree-zerodha.json`) |
| `data/backtest.db` | SQLite backtesting results |
| `data/indices.json` | NSE index constituents |
| `data/accuracy/` | Signal performance history |
| `data/cache/` | 5-min/24-hr cached OHLCV + sector strength disk cache |

### External Data Sources

- **Yahoo Finance** (`yfinance`) — OHLCV + fundamentals; free, no key needed, 15–20 min delayed
- **NSE** (`nse`, `nsemine`) — Index constituents, delivery %, real-time index levels

### Important Technical Notes

- RSI requires 3 months of historical data minimum (14+ candles for Wilder's smoothing warmup)
- Delivery % is live-only; backtesting always uses 0 for this component
- Delivery fetcher requires NSE session cookie — `_init_cookies()` hits homepage first
- Market cap tiers: Large Cap ≥ ₹2T, Mid Cap ₹20B–₹2T, Small Cap < ₹20B (affects target % ranges)
- Variable holding periods 1–30 days change signal strictness: 1 day = strict BTST, 30 days = position trading
- Long/auto mode fetches 1y OHLCV (needs SMA200); btst/swing fetches 3mo
- Scan uses bulk OHLCV fetch + parallel metadata (stock info, earnings, delivery) via `ThreadPoolExecutor(max_workers=10)`
- RS calculation: stock df tz stripped before `isin()` comparison with nifty_history (both tz-naive)
- Sector strength `get_adjustment` must receive both `sector` and `industry` params — industry takes priority for precise NSE index mapping
- `analyze` and `scan` use identical signal dispatch (`_best_tier_signal`) — scores are consistent between the two commands
- Signal persistence gate removed: consistency now comes from deterministic scores (fixed timezone + sector cache bugs), not scan history
