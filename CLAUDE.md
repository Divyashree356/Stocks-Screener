# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

**BTST Stock Screener** — A Python CLI tool for "Buy Today Sell Tomorrow" stock screening and algorithm-based trading signals for Indian stock markets (NSE/BSE). Generates BUY/HOLD signals with confidence scores (0–100) based on technical analysis.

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
btst analyze INFY --holding-days 3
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
- `stock_fetcher.py` — OHLCV data via `yfinance` (appends `.NS`/`.BO` suffixes)
- `delivery_fetcher.py` — NSE delivery % (live only; backtesting sets this to 0)

**Core Business Logic** (`src/core/`):
- `indicators/momentum.py` — RSI (Wilder's), MACD
- `indicators/trend.py` — SMA, EMA, ADX, Support/Resistance
- `indicators/volatility.py` — ATR, Bollinger Bands, Volume Spike
- `indicators/signals.py` — Composite signals (close_position, dynamic_target, trailing_stop)
- `models/market.py` — `Stock`, `StockList`, `SearchResult` (Pydantic)
- `models/signals.py` — `BTSTSignal`, `SignalRecord`, `BacktestSignal`, `BacktestRun`
- `models/positions.py` — `Position`, `Portfolio`, `PositionSizing`, `RecoveryAssessment`

**Signal Engine** (`src/core/screener.py` + `src/core/scoring.py`):
- `BTSTScreener` — 4-component scoring: Volume (35%) + Technical (28%) + Momentum (25%) + Pattern (12%)
- Applies market regime adjustment: bull (+0%), sideways (−10%), bear (−25%)
- Dynamic targets/stop-losses calculated from ATR × market-cap-based multipliers
- Pure scoring functions in `scoring.py` (stateless); orchestration in `screener.py`

**High-Level API** (`src/data/client.py`):
- `StockClient` — Coordinates IndexFetcher + StockDataFetcher + yfinance; 5-min cache TTL for stocks, 24-hr for index lists

**CLI** (`src/cli/` package):
- Split by domain: `scanning.py`, `positions.py`, `market.py`, `profile.py`, `watchlist.py`, `accuracy.py`, `dashboard.py`
- Shared setup in `_group.py` (Click group, console, accuracy_tracker); helpers in `_helpers.py`
- Entry point: `main.py` → `src/cli/__init__.py`

**Position & Risk Management** (`src/trading/`):
- `position_sizer.py` — Capital-aware sizing with pyramid strategy
- `position_tracker.py` — JSON-backed open positions (`data/positions.json`); supports multiple portfolios
- `recovery_analyzer.py` — HOLD/AVERAGE/EXIT recommendations
- `portfolio_importer.py` — Import broker CSV exports (Zerodha format) into position tracker

**Analysis & Backtesting** (`src/analysis/`):
- `backtester.py` — `BacktestRunner` (6mo–3y historical periods)
- `accuracy_tracker.py` — Tracks signal vs. actual outcomes
- `market_regime.py` — Bull/sideways/bear detection (60-min cache); bull = Nifty above 200d EMA, bear = below 50d EMA
- `avg_candidates.py` — Signal-based averaging analysis (6 signals, 0–100% sizing recommendation)
- `fundamentals_fetcher.py` — Screener.in scrape + yfinance fallback; returns 0–5 score (PE, D/E, Rev growth, Margin, ROE)
- `backtest_report.py` — `BreakdownStats`; `avg_return_pct`/`avg_loss_pct` return None (not 0) when no data

**Market Context** (`src/market/`):
- `sector_strength.py` — Sector performance relative to Nifty
- `breadth.py` — Market breadth (advance/decline, % above SMA)
- `events_calendar.py` — F&O expiry, RBI, Fed, Budget dates
- `market_hours.py` — IST market hours validation

**Storage** (`src/storage/`):
- `database.py` — SQLite `DatabaseManager` (`data/backtest.db`)
- `profile.py` — Read/write user profile (`data/profile.json`); exposes `get_lookback_days()`

**Helpers** (`src/helpers/`):
- `formatters.py`, `display.py`, `validators.py`, `exporters.py`, `watchlist.py`

**Configuration** (`config.py`):
- 150+ settings; loads `.env` if present
- Key thresholds: `MIN_CONFIDENCE_THRESHOLD=75`, `VOLUME_SPIKE_THRESHOLD=1.5`, `ATR_STOP_LOSS_MULTIPLIER=1.5`
- Scoring weights: `VOLUME_WEIGHT=35`, `TECHNICAL_WEIGHT=28`, `MOMENTUM_WEIGHT=25`, `PATTERN_WEIGHT=12`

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
| `data/cache/` | 5-min/24-hr cached data |

### External Data Sources

- **Yahoo Finance** (`yfinance`) — OHLCV + fundamentals; free, no key needed, 15–20 min delayed
- **NSE** (`nse`, `nsemine`) — Index constituents, delivery %, real-time index levels

### Important Technical Notes

- RSI requires 3 months of historical data minimum (14+ candles for Wilder's smoothing warmup)
- Delivery % is live-only; backtesting always uses 0 for this component
- Market cap tiers: Large Cap ≥ ₹2T, Mid Cap ₹20B–₹2T, Small Cap < ₹20B (affects target % ranges)
- Variable holding periods 1–30 days change signal strictness: 1 day = strict BTST, 30 days = position trading
