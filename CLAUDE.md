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

**Signal Engine** (`src/screener.py`):
- `BTSTScreener` — 4-component scoring: Volume (30%) + Technical (25%) + Momentum (25%) + Pattern (20%)
- Applies market regime adjustment: bull (+0%), sideways (−10%), bear (−25%)
- Dynamic targets/stop-losses calculated from ATR × market-cap-based multipliers

**High-Level API** (`src/client.py`):
- `StockClient` — Coordinates IndexFetcher + StockDataFetcher + yfinance; 5-min cache TTL for stocks, 24-hr for index lists

**CLI** (`src/cli.py`):
- 30+ Click commands with Rich terminal output
- Entry point: `main.py` → `cli.py`

**Position & Risk Management**:
- `src/position_sizer.py` — Capital-aware sizing with pyramid strategy
- `src/position_tracker.py` — JSON-backed open positions (`data/positions.json`)
- `src/recovery_analyzer.py` — HOLD/AVERAGE/EXIT recommendations

**Backtesting & Analytics**:
- `src/backtester.py` — `BacktestRunner` (6mo–3y historical periods)
- `src/database.py` — SQLite `DatabaseManager` (`data/backtest.db`)
- `src/accuracy_tracker.py` — Tracks signal vs. actual outcomes

**Market Context**:
- `src/market_regime.py` — Bull/sideways/bear detection (60-min cache); bull = Nifty above 200d EMA, bear = below 50d EMA
- `src/events_calendar.py` — F&O expiry, RBI, Fed, Budget dates
- `src/market_hours.py` — IST market hours validation

**Configuration** (`config.py`):
- 150+ settings; loads `.env` if present
- Key thresholds: `MIN_CONFIDENCE_THRESHOLD=75`, `VOLUME_SPIKE_THRESHOLD=1.5`, `ATR_STOP_LOSS_MULTIPLIER=1.5`

### Backward Compatibility

`src/models.py`, `src/indicators.py`, `src/data_fetcher.py`, `src/delivery_fetcher.py`, and `src/utils.py` are thin re-export shims. The real implementations live in `src/core/` and `src/data/`. The `src/trading/`, `src/storage/`, `src/analysis/`, and `src/market/` directories are currently empty stubs.

### Data Files

| Path | Purpose |
|---|---|
| `data/profile.json` | User capital and preferences |
| `data/watchlist.txt` | Stock symbols (one per line) |
| `data/positions.json` | Active trading positions |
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
