# Project KT - BTST Stock Screener

  > **Quick Context for AI Agents:** This is a Python-based BTST (Buy Today Sell Tomorrow) stock screener for Indian stock markets. It fetches real-time data from NSE (National Stock Exchange) and generates trading signals based on technical analysis.

  ---

  ## 🚀 Quick Start

  ### Option 1: Global CLI Installation (Recommended)

  Install `btst` globally so you can use it from anywhere:

  ```bash
  # Clone/navigate to project
  cd /Users/divyashree.agrawal/Projects/self/Indian-Stock-Market-API

  # Install globally (editable mode)
  pip install -e .

  # Now use btst anywhere
  btst --help
  btst scan --index nifty50
  btst analyze RELIANCE
  ```

  ### Option 2: Virtual Environment (Development)

  ```bash
  # Create virtual environment (one-time setup)
  python3 -m venv .venv
  source .venv/bin/activate   # macOS/Linux
  # .venv\Scripts\activate    # Windows

  # Install dependencies
  pip install -r requirements.txt

  # Run the application
  ./btst --help               # Using the CLI wrapper
  # OR
  python main.py --help       # Direct Python execution

  ### Quick Examples

  btst fetch -s RELIANCE,TCS,INFY        # Fetch stock info
  btst scan --index nifty50              # Scan Nifty 50 for signals
  btst analyze RELIANCE                  # Deep analysis
  btst events                            # Show market events calendar
  btst dashboard                         # Daily overview

  ---

  ## 📁 Project Structure

  ```
  Indian-Stock-Market-API/
  ├── main.py                 # Entry point
  ├── config.py              # Configuration settings
  ├── requirements.txt       # Dependencies
  ├── data/                  # Static data files
  │   ├── indices.json       # Index constituents
  │   ├── watchlist.json     # User's watchlist
  │   ├── profile.json       # User profile (capital, preferences)
  │   ├── accuracy/          # Signal accuracy tracking
  │   ├── cache/             # Cached index data
  │   ├── history/           # Historical price data
  │   └── backtest.db        # Backtesting database (SQLite)
  └── src/
      ├── __init__.py
      │
      ├── core/                      # Core business logic
      │   ├── models/                # Data models (split by domain)
      │   │   ├── market.py          # Stock, StockList, SearchResult
      │   │   ├── signals.py         # BTSTSignal, SignalRecord, BacktestSignal, BacktestRun
      │   │   └── positions.py       # Position, Portfolio, PositionSizing, RecoveryAssessment
      │   ├── indicators/            # Technical indicators (split by category)
      │   │   ├── momentum.py        # RSI, MACD, momentum, get_rsi_signal, get_macd_signal
      │   │   ├── trend.py           # SMA, EMA, ADX, support/resistance
      │   │   ├── volatility.py      # ATR, Bollinger Bands, volume spike, volatility
      │   │   └── signals.py         # close_position, dynamic_target, trailing_stop, pyramid, reversal, relative_strength
      │   └── screener.py            # BTSTScreener - signal generation engine
      │
      ├── data/                      # Data fetching layer
      │   ├── index_fetcher.py       # IndexFetcher (NSE index constituents)
      │   ├── stock_fetcher.py       # StockDataFetcher (OHLCV via yfinance)
      │   └── delivery_fetcher.py    # DeliveryFetcher (NSE delivery %)
      │
      ├── trading/                   # Trading & position management
      │   # → PositionSizer, PositionTracker, RecoveryAnalyzer
      │
      ├── analysis/                  # Analysis & backtesting
      │   # → BacktestRunner, BacktestReportGenerator, AccuracyTracker, RegimeDetector
      │
      ├── market/                    # Market context
      │   # → EventsCalendar, market hours functions
      │
      ├── storage/                   # Persistence layer
      │   # → DatabaseManager, UserProfile
      │
      ├── helpers/                   # Shared utility/helper functions
      │   ├── formatters.py          # format_currency, format_number, format_percentage
      │   ├── validators.py          # validate_symbol, parse_symbol_list
      │   ├── exporters.py           # export_signals_to_csv/json
      │   ├── display.py             # print_banner, get_signal_emoji, get_trend_emoji
      │   └── watchlist.py           # load/save/add/remove watchlist
      │
      ├── cli.py            # Command-line interface (click)
      ├── client.py         # StockClient (high-level API)
      ├── database.py       # DatabaseManager for backtesting
      ├── backtester.py     # BacktestRunner - core backtesting engine
      ├── backtest_report.py # BacktestReportGenerator - detailed reports
      ├── profile.py        # UserProfile class (capital, preferences)
      ├── position_sizer.py # PositionSizer (capital-aware position sizing + pyramid)
      ├── position_tracker.py # PositionTracker (open/close/refresh positions with exit logic)
      ├── recovery_analyzer.py # RecoveryAnalyzer (HOLD/AVERAGE/EXIT recommendations)
      ├── market_regime.py  # RegimeDetector (bull/sideways/bear)
      ├── events_calendar.py # Market events calendar (F&O, RBI, Fed, Budget)
      └── market_hours.py   # Market hours checker
  ```

  ---

  ## ✅ Current Capabilities

  ### 1. Stock Information Fetching (`fetch` command)
  - Fetch current price, day range, volume, market cap, P/E ratio, sector info
  - Input methods:
    - `--symbols / -s`: Comma-separated symbols
    - `--index / -i`: Entire index (nifty50, nifty100, etc.)
    - `--file / -f`: File with symbols (one per line)
    - Default: Uses watchlist
  - Export to CSV or JSON

  ### 2. Signal Scanning (`scan` command)
  - Scans stocks and generates BUY/HOLD/SELL signals
  - Configurable holding period (1-30 days)
  - Confidence threshold filtering
  - Multiple symbol sources:
    - `--symbols / -s`: Comma-separated symbols
    - `--index / -i`: Single index (e.g., nifty50)
    - `--indices`: Comma-separated multiple indices (e.g., nifty50,niftybank) — stocks deduplicated across indices
    - `--file / -f`: File with symbols (one per line)
    - Default: Uses profile `default_indices` (nifty50, niftybank, niftyit)
  - Market regime context display
  - Upcoming events warnings
  - Export results
  
  **Scan Examples:**
  ```bash
  python main.py scan                                # Scan profile default indices
  python main.py scan --index nifty50                # Scan single index
  python main.py scan --indices nifty50,niftybank    # Scan multiple indices (deduplicated)
  python main.py scan -s RELIANCE,TCS,INFY          # Specific stocks
  python main.py scan --index nifty50 -d 5          # 5-day holding period
  python main.py scan --fresh                        # Force fresh data fetch (bypass cache)
  ```

  ### 3. Deep Analysis (`analyze` command)
  - Detailed single-stock analysis
  - Technical indicator breakdown
  - Entry/Stop-loss/Target suggestions
  - Risk/Reward ratio calculation
  - **Applies regime threshold** — shows WATCH instead of BUY when regime blocks entry
  - **Component scores show correct max values** (Volume /30, Momentum /25, Technical /25, Pattern /20)
  
  **Analyze Examples:**
  ```bash
  python main.py analyze RELIANCE                  # Standard analysis
  python main.py analyze TCS -d 10                 # 10-day holding period
  python main.py analyze INFY --fresh              # Force fresh data fetch
  ```

  ### 4. Market Events Calendar (`events` command)
  - Shows F&O expiry dates, RBI policy decisions, US Fed meetings, Union Budget
  - Warning levels based on event proximity (high/medium impact)
  - Integrated into scan command header

  ### 5. Index Management (`stocks` command)
  - List available NSE indices
  - Dynamically fetch index constituents

  ### 6. Watchlist Management
  - `watchlist`: View current watchlist
  - `add`: Add symbols to watchlist
  - `remove`: Remove symbols from watchlist

  ### 7. Testing
  - `test-fetcher`: Verify data fetcher functionality

  ### 8. Backtesting (Fully Implemented)
  - **SQLite database** for storing backtest runs and signals
  - **BacktestRunner** engine with historical replay
  - Progress bars for all steps (symbols, data, replay, resolve, stats)
  - **Outcome resolution**: Checks for target hit, stop-loss hit, or expiry
  - **Aggregate statistics**: Win rate, avg return/loss, risk/reward, best holding period
  - **Validation**: Period minimum 6mo, holding days 1-30
  - **Limitation note**: Delivery % = 0 for historical signals (NSE doesn't provide historical data)

  ### 9. Paper Trading Performance Report (`report` command)
  - **P&L Summary**: Starting capital, realized/unrealized P&L, total return %, current value
  - **Trade Statistics**: Total trades, wins/losses with percentages, avg return/loss, risk/reward ratio
  - **Win Rate by Confidence Band**: Breakdown of performance across confidence levels (75-80, 80-90, 90+)
  - **Best/Worst Trades**: Top 3 best and worst performing trades with details
  - **Key Insights**: Auto-generated insights based on performance patterns
  - **Configurable period**: Default 30 days, customizable via `--days` flag
  - **Note**: Report covers closed positions for realized P&L — open positions shown as unrealized

  ---

  **Report Usage:**
  ```bash
  python main.py report              # Last 30 days, uses profile capital
  python main.py report -d 60        # Last 60 days
  python main.py report -C 1000000   # Override capital
  ```


  ## 🛠️ Available Commands

| Command | Description |
|---------|-------------|
| `setup` | **NEW** — One-time setup for capital and preferences. Stores capital so you don't need `--capital` every time |
| `profile` | **NEW** — View current profile settings (capital, risk %, default index, etc.) |
| `opportunities` | **NEW** — Multi-index scanner showing BUY, WATCH, and AVOID lists across indices |
| `dashboard` | **NEW** — Complete paper trading overview (daily 5-minute check) |
| `report` | **NEW** — Paper trading performance report (last N days with P&L summary, win rates, insights) |
| `fetch` | Fetch stock information |
| `scan` | Scan for trading signals (auto-saves BUY signals to tracker). Uses profile capital if set |
| `analyze` | Deep analysis of single stock |
| `events` | Show market events calendar |
| `stocks` | List index stocks |
| `watchlist` | View watchlist |
| `add` | Add to watchlist |
| `remove` | Remove from watchlist |
| `accuracy` | Show accuracy report for tracked signals |
| `pending` | Show pending (unresolved) signals |
| `backtest` | Run historical backtesting |
| `backtest-report` | View detailed backtest report |
| `backtest-history` | View all past backtest runs |
| `portfolio` | **Alias for `positions` with capital**. Uses profile capital if set |
| `positions` | Show all tracked positions with daily action recommendations. Uses profile capital if set |
| `position-add` | Add a new tracked position (symbol, entry, shares, SL, targets) |
| `position-close` | Manually close a tracked position |
| `regime` | Show current market regime (bull/sideways/bear) with Nifty EMA & ADX values |
| `test-fetcher` | Test data fetcher |

  ---

  ## 🔧 Technical Components

  ### Data Fetcher Layer
  - `IndexFetcher`: Fetches index constituents from NSE/NiftyIndices
    - `classify_market_cap(symbol)`: Classifies stocks by index membership:
      - Symbol in Nifty 100 → `"large_cap"`
      - Symbol in Nifty Midcap 150 → `"mid_cap"`
      - Anything else → `"small_cap"`
    - Uses cached index lists (no extra network calls if cache is warm)
  - `StockDataFetcher`: Fetches OHLCV and stock info using yfinance
  - Caching for index data (24-hour TTL)

  ### Screener Layer
  - `BTSTScreener`: Main screener class
  - Signal scoring based on (total 100 pts):
    - **Volume analysis (30 pts)** — split into:
      - Volume spike sub-score (0-15 pts): spike ratio vs 20-day avg
      - Delivery % sub-score (0-15 pts): ≥60% → 15, ≥40% → 10, ≥20% → 5, <20% → 0
    - Momentum indicators (25 pts): MACD, price change %, intraday momentum
    - Technical patterns (25 pts): RSI zones, S/R levels, Bollinger Bands, MACD crossover
    - Candlestick/setup patterns (20 pts): close position (12 pts) + trend alignment (8 pts)
      - `close_position` metric (0.0–1.0): where price closed within day's range
      - ≥0.8 → 12 pts, ≥0.6 → 8 pts, ≥0.4 → 4 pts, <0.4 → 0 pts
      - Trend alignment: price > SMA 20 (+4), price > EMA 20 (+4)
  - Configurable holding periods

  ### Delivery % Fetcher (`src/data/delivery_fetcher.py`)
  - `DeliveryFetcher` class with dual-source fallback:
    1. **Primary**: `nsemine` library (`NSEMine().get_quote()`)
    2. **Fallback**: Direct NSE API (`/api/quote-equity?section=trade_info`)
  - Handles `.NS` / `.BO` suffix stripping automatically
  - Returns `None` when both sources fail (volume sub-score capped at 15/30)
  - CLI shows `⚠ Delivery % unavailable` warning for failed symbols

  ### Market Regime Detection (`src/market_regime.py`)
  - `RegimeDetector` class analyzes Nifty 50 index (^NSEI) to determine market regime
  - Uses EMA 50, EMA 200, and ADX (14) for classification:
    - **BULL**: Price > EMA 50 & EMA 200, ADX > 25 → Confidence adjustment: 0
    - **SIDEWAYS**: Mixed signals → Confidence adjustment: +10
    - **BEAR**: Price < EMA 50 & EMA 200, ADX > 20 → Confidence adjustment: +25
  - **ADX Calculation**: Implemented in `src/core/indicators/trend.py` using Wilder's smoothing
  - Results cached in-memory for 1 hour (configurable via `REGIME_CACHE_MINUTES`)
  - Regime header displayed in CLI before scan results
  - Effective confidence threshold = `min_confidence + regime_adjustment`

  ### Events Calendar (`src/events_calendar.py`)
  - `EventsCalendar` class tracks market-moving events for Indian markets
  - **Recurring events** (auto-calculated):
    - F&O Expiry: Last Thursday of every month
    - Union Budget: February 1st (or next Monday if weekend)
  - **Fixed 2026 events** (hardcoded):
    - RBI MPC meetings: 6 dates in 2026
    - US Fed FOMC meetings: 8 dates in 2026
  - **Warning levels by proximity:**
    - `days_away == 0`: 🔴 high impact — "TODAY — signals unreliable"
    - `days_away == 1`: 🟡 high impact — "TOMORROW — elevated volatility"
    - `days_away == 2`: 🟡 medium impact — "in 2 days — pre-event positioning"
    - `days_away >= 3`: ℹ medium impact — "monitor closely"
  - Integrated into scan command regime header
  - Standalone `events` command for full calendar view

  ### Database Layer (`src/database.py`)
  - `DatabaseManager` class for SQLite backtesting database
  - **Tables:**
    - `backtest_runs`: Stores backtest run metadata (id, date, index, period, holding_days, min_confidence, stats)
    - `backtest_signals`: Stores individual signals with outcomes (id, run_id, symbol, scores, prices, outcome)
  - **Indexes:**
    - `idx_signals_run_id`: Fast lookup by run
    - `idx_signals_symbol`: Fast lookup by symbol
    - `idx_signals_outcome`: Fast lookup by outcome
  - **Methods:**
    - `initialize()`: Creates tables if not exist
    - `save_backtest_run(run)`: Save run metadata
    - `get_backtest_runs()`: Get all runs (most recent first)
    - `get_backtest_run(id)`: Get specific run
    - `save_backtest_signals(signals)`: Save multiple signals
    - `get_backtest_signals(run_id)`: Get signals for a run
  - Auto-initialized in `main.py` on app startup

  ### Backtesting Engine (`src/backtester.py`)
  - `BacktestRunner` class for historical signal analysis with **trailing stop simulation**
  - **Initialization:**
    ```python
    runner = BacktestRunner(
        index_name="nifty50",    # or "all" for all indices
        period="1y",             # 6mo, 1y, 2y, 3y (min 6mo)
        holding_days=[1, 3, 5],  # 1-30 days each
        min_confidence=60
    )
    ```
  - **Run process:**
    1. Fetch symbols (supports "all" for cross-index)
    2. Download OHLCV history (period + 30d buffer) — includes ^NSEI for regime
    3. Replay each trading day with lookback (no future leak)
    4. Calculate **historical market regime** from Nifty slice up to that day
    5. Generate signals for each symbol with min 30 candles
    6. Create signal copies for each holding period
    7. **Simulate daily position management** (see 6 exit conditions below)
    8. Calculate aggregate statistics
    9. Save to SQLite database
  - **Historical regime detection** (`_calculate_historical_regime`):
    - Uses Nifty 50 data sliced up to the signal day (no future leak)
    - Uses EMA50+ADX when < 200 candles available (early backtest periods)
    - Uses EMA50+EMA200+ADX when >= 200 candles (full regime detection)
    - Returns "bull", "bear", or "sideways"
    - Enables accurate regime-based breakdowns in backtest reports
  - **ATR debug logging**: Enabled at DEBUG level — run with `--log-level DEBUG` to see per-stock ATR values
  - **Daily Position Simulation** (`_simulate_position`):
    - Max hold: 30 days regardless of holding_days param
    - Uses simplified ATR approximation (1.5% of price) for speed — live positions use full ATR calculation
    - **Time-based stop filter**: SL not checked for first 3 days (configurable via `BACKTEST_MIN_HOLD_DAYS`)
    - **Catastrophic drop exception**: immediate exit if price drops >5% in single day regardless of time filter
    - **6 Exit Conditions (checked in order):**
      | # | Condition | Action |
      |---|-----------|--------|
      | 1 | **Hard stop hit** | Exit immediately (loss if below entry, win if above). *Skipped for first 3 days unless catastrophic drop >5%* |
      | 2 | **First target hit (+4%)** | Move SL to breakeven (pyramid triggered) |
      | 3 | **Second target hit (+8%)** | Activate trailing stop (2×ATR below recent high) |
      | 4 | **Trailing stop update** | Move SL up as price rises (never down) |
      | 5 | **Reversal signal** | Exit if 2% below 5-day SMA (only after pyramid + trailing active) |
      | 6 | **Time stop (30 days)** | Exit at close, outcome depends on P&L |
  - **Statistics calculated:**
    - `total_signals`: Total generated
    - `win_rate`: % of wins
    - `avg_return_pct`: Average return on wins
    - `avg_loss_pct`: Average return on losses (negative)
    - `risk_reward_ratio`: |avg_return / avg_loss|
    - `best_holding_days`: Holding period with highest win rate
    - `avg_days_to_exit_wins`: Average days held for winning trades
    - `avg_days_to_exit_losses`: Average days held for losing trades
    - `early_exits`: Count of trades exited within < 10 days
    - `full_runs`: Count of trades held >= 25 days (near max)
  - **Progress bars:** All steps with Rich progress display
  - **Validation:** Raises ValueError for invalid periods or holding days
  - **Note:** Backtester uses simplified ATR approximation (1.5% of price) for speed — live positions use full ATR calculation

  ### Backtest Report Generator (`src/backtest_report.py`)
  - `BacktestReportGenerator` class for detailed backtest analysis
  - **Report sections:**
    - Summary panel (run date, index, period, holding days, confidence)
    - Overall statistics table (signals, win rate, avg return/loss, R:R, best holding)
    - Breakdown by holding period (win rate per period)
    - Breakdown by market regime (win rate per regime)
    - Top winners and losers tables
    - Outcome distribution (win/loss/expired counts)
  - **CLI Commands:**
    ```bash
    python main.py backtest -i nifty50 -p 1y -d 1,3,5 -c 60   # Run backtest
    python main.py backtest-report                                # Latest report
    python main.py backtest-report --run-id <uuid>                # Specific run
    python main.py backtest-history                               # All past runs
    ```

  ### Position Sizing Engine (`src/position_sizer.py`)
  - `PositionSizer` class for capital-aware trade sizing
  - **Initialization:**
    ```python
    sizer = PositionSizer(total_capital=1000000, risk_per_trade_pct=1.0)
    ```

  ### Recovery Analyzer (`src/recovery_analyzer.py`)
  - `RecoveryAnalyzer` class for assessing underwater positions
  - **Purpose**: Recommend HOLD, AVERAGE, or EXIT for losing trades
  - **Bear Type Classification**:
    - `mild_dip`: < 5% loss
    - `moderate_correction`: 5-10% loss
    - `severe_bear`: > 10% loss
  - **Recovery Score (0-100)** based on:
    | Factor | Weight | Description |
    |--------|--------|-------------|
    | Market Regime | 30 | Bullish regime favors holding |
    | Relative Strength | 20 | Outperforming Nifty = higher score |
    | RSI (Oversold) | 20 | RSI < 30 suggests bounce likely |
    | Volume Pattern | 15 | High volume on down days = bearish |
    | Support Proximity | 15 | Near support = favorable for holding |
  - **Recommendations**:
    - **EXIT**: Score < 30 OR severe bear with score < 50 OR days_remaining < 3
    - **AVERAGE**: Score 50-70, mild/moderate dip, days remaining > 5, RSI oversold
    - **HOLD**: Default, reassess in 3 days
  - **Usage:**
    ```python
    from src.recovery_analyzer import RecoveryAnalyzer
    analyzer = RecoveryAnalyzer()
    assessment = analyzer.assess(
        symbol="RELIANCE.NS",
        entry_price=2500.0,
        current_price=2425.0,
        entry_date=date.today() - timedelta(days=8),
        stock_df=stock_dataframe,
        nifty_df=nifty_dataframe,
        holding_days=30
    )
    print(f"Recommendation: {assessment.recommendation}")  # HOLD, AVERAGE, EXIT
    ```
  - **CLI Command:**
    ```bash
    python main.py test-recovery HDFCBANK --capital 1000000
    ```
  - **`calculate_position()`**: Risk-based position sizing
    - Confidence multiplier: ≥80 → 1.0×, ≥70 → 0.75×, <70 → 0.50×
    - Formula: `position_value = (max_risk_amount / stop_loss_pct) × multiplier`
    - Hard caps: max `MAX_CAPITAL_PER_TRADE_PCT` (15%) per trade, min `MIN_POSITION_VALUE` (₹10,000)
    - Calculates: shares, hard stop price, max loss amount, 1st/2nd target prices
  - **`can_open_position()`**: Validates before opening a new position
    - Rule 1: Confidence must be ≥ `MIN_CONFIDENCE_THRESHOLD` (70)
    - Rule 2: Total deployed capital must be < `MAX_CAPITAL_DEPLOYED_PCT` (60%)
    - Rule 3: Number of open positions must be < `MAX_OPEN_POSITIONS` (8)
  - **`calculate_pyramid()`**: Add-on to winning positions
    - Triggers at `PYRAMID_TRIGGER_PCT` gain (+4%)
    - Size: `PYRAMID_SIZE_PCT` (50%) of original position
    - SL at original entry (breakeven — risk-free add)
    - Hard cap: total in one stock ≤ `PYRAMID_MAX_POSITION_PCT` (25%) of capital
    - Only one pyramid per position (pyramid_level ≤ 1)
  - **CLI Integration**: `--capital` / `-C` flag on `scan` command
    - When provided: shows Position ₹, Shares, Hard SL, Max Loss, 1st Target columns
    - Shows capital summary: total deployed, remaining free, max loss if all SL hit
    - When not provided: shows tip to use `--capital` flag

  ### Indicators
  - RSI, MACD, EMA, SMA
  - Volume spike detection
  - Support/resistance levels
  - Candlestick pattern recognition
  - `calculate_close_position(df)`: Returns 0.0–1.0 showing where price closed within day's range (1.0 = at high)
  - `calculate_adx(df, period)`: Average Directional Index via Wilder's smoothing
  - `get_dynamic_target()`: ATR-based target/stop-loss calculation (asymmetric caps, holding-period-aware)
    - **Target**: ATR × multiplier × holding_days, capped by market cap category AND holding period tier
      - Tier: short (1-5d), mid (6-15d), long (16-30d)
      - `large_cap` → short: 4%, mid: 8%, long: 15%
      - `mid_cap` / `small_cap` → short: 6%, mid: 12%, long: 20%
    - **Stop Loss**: ATR × `ATR_STOP_LOSS_MULTIPLIER`, capped by market cap category
      - `large_cap` → max stop loss capped at `MAX_STOP_LOSS_LARGE_CAP` (default 2%)
      - `mid_cap` / `small_cap` → max stop loss capped at `MAX_STOP_LOSS_MIDSMALL_CAP` (default 3%)
    - **Asymmetric by design**: Target caps are higher than stop-loss caps to enforce favorable R:R
    - No price-based proxy — classification is data-driven via NSE index lists
    - Replaces legacy fixed `STOP_LOSS_PERCENT` — stop loss is now fully ATR-driven

  ---

  ## 📊 Data Models

  ### Core Models

  **`Stock`** - Real-time stock data
  - symbol, company_name, exchange, current_price, volume, market_cap, etc.

  **`BTSTSignal`** - Live trading signal
  - symbol, signal_type, confidence, component scores, entry/target/stop-loss, delivery %

  **`PositionSizing`** - Position sizing calculation result
  - symbol, entry_price, position_value, shares, hard_stop_price/pct, max_loss_amount
  - confidence_multiplier, is_pyramid, pyramid_level, capital_deployed_pct
  - breakeven_price, first_target_price (+4%), second_target_price (+8%)

  **`Portfolio`** - Aggregated portfolio state
  - open_positions, closed_positions, total_invested
  - current_value, unrealised_pnl, win_rate for closed positions

  **`SignalRecord`** - Tracked signal for accuracy monitoring
  - Tracks pending/resolved signals with actual outcomes
  - Stored in `data/accuracy/signals.json`

  ### Backtesting Models (New)

  **`BacktestRun`** - Backtest run metadata
  ```python
  id: str                    # UUID
  run_date: datetime         # When backtest was run
  index_name: str            # Index tested
  period: str                # Historical period (e.g., "1y")
  holding_days: str          # Comma-separated periods (e.g., "1,3,5")
  min_confidence: int        # Threshold used
  total_signals: int         # Total signals generated
  win_rate: float            # Win percentage
  avg_return_pct: float      # Average return
  avg_loss_pct: float        # Average loss
  risk_reward_ratio: float   # R:R ratio
  best_holding_days: int     # Optimal holding period
  notes: str                 # Additional notes
  
  # New fields for trailing stop simulation (added 2026-03-18)
  avg_days_to_exit_wins: float    # Average days held for winning trades
  avg_days_to_exit_losses: float  # Average days held for losing trades
  early_exits: int                # Count of exits within < 10 days
  full_runs: int                  # Count of exits >= 25 days (near max)
  ```

  **`BacktestSignal`** - Historical signal with outcome
  ```python
  id: str                    # UUID
  run_id: str                # Reference to backtest run
  symbol: str                # Stock symbol
  signal_date: date          # Date generated
  holding_days: int          # Expected holding period
  confidence_score: int      # Overall confidence
  volume_score: int          # Volume component
  technical_score: int       # Technical component
  momentum_score: int        # Momentum component
  pattern_score: int         # Pattern component
  market_regime: str         # Regime at signal time
  market_cap_category: str   # large_cap/mid_cap/small_cap
  entry_price: float         # Entry price
  target_price: float        # Target price
  stop_loss: float           # Stop loss
  exit_price: float          # Actual exit price
  exit_date: date            # Actual exit date
  actual_return_pct: float   # Realized return
  outcome: str               # win/loss/expired
  days_to_exit: int          # Days to exit
  ```

  ---

  ## 🎯 For AI Agents - Common Tasks

  ### Task 1: Fetch Stock Info
  ```python
  from src.data_fetcher import StockDataFetcher

  fetcher = StockDataFetcher()
  info = fetcher.fetch_single_stock_info("RELIANCE.NS")
  ```

  ### Task 2: Add New Command
  1. Add function in `src/cli.py` with `@cli.command()` decorator
  2. Use `click.option()` or `click.argument()` for parameters
  3. Import needed modules from `src/`
  4. Use `console.print()` for output (Rich library)

  ### Task 3: Modify Signal Logic
  - Edit `src/screener.py` - `BTSTScreener` class
  - Adjust scoring weights in `calculate_signal()`
  - Add new indicators in `src/core/indicators/`

  ### Task 4: Add New Data Source
  - Extend `src/data/`
  - Add new fetcher class
  - Update `config.py` with new settings

  ### Task 5: Update Indices
  - Edit `data/indices.json` to add/modify indices
  - Each index needs `nse_index_id` and `description`
  - `niftymidcap150` is used for market cap classification — do not remove it

  ### Task 6: Update Events Calendar
  - Edit `src/events_calendar.py` to add new event types
  - Update hardcoded dates for new years
  - Modify warning messages or impact levels as needed

  ### Task 7: Run a Backtest
  ```python
  from src.backtester import BacktestRunner

  runner = BacktestRunner(
      index_name="nifty50",    # or "all" for all indices
      period="1y",             # 6mo, 1y, 2y, 3y
      holding_days=[1, 3, 5],  # Test multiple holding periods
      min_confidence=60
  )
  result = runner.run()  # Returns BacktestRun with stats
  ```

  **Key Methods:**
  - `run()`: Execute full backtest with progress bars
  - `_fetch_symbols()`: Get symbols (supports "all" for cross-index)
  - `_process_trading_day(day)`: Replay each day, generate signals
  - `_resolve_outcomes()`: Check target/SL hits, calculate returns
  - `_calculate_stats()`: Aggregate win rate, R:R, best holding period

  ### Task 8: Use User Profile
  ### Task 8: Use User Profile
  ```python
  from src.profile import UserProfile, get_effective_capital

  # Load profile
  profile = UserProfile()

  # Check if setup complete
  if not profile.is_setup():
      print("Run: python main.py setup")

  # Get capital
  capital = profile.get_capital()  # Returns float or None

  # Set capital
  profile.set_capital(1000000)  # ₹10L

  # Get any setting
  risk_pct = profile.get("risk_per_trade_pct", 1.0)
  default_index = profile.get("default_index", "nifty50")

  # Get capital with CLI flag override
  effective = get_effective_capital(cli_flag_value)  # flag or profile
  ```

  **Profile Fields:**
  - `capital`: Total paper trading capital (₹)
  - `risk_per_trade_pct`: Risk per trade as % of capital (default: 1.0)
  - `default_index`: Default index for scanning (default: nifty50)
  - `default_indices`: Default indices for opportunities scanner (default: ["nifty50", "niftybank", "niftyit"])
  - `default_holding_days`: Default holding period (default: 30)
  - `paper_trading_mode`: Always true for safety
  - `name`: Optional user name for dashboard greeting
  - `setup_date`: When profile was created

  **Note:** Profile uses absolute path relative to project root for reliability.
  **Profile Fields:**
  - `capital`: Total paper trading capital (₹)
  - `risk_per_trade_pct`: Risk per trade as % of capital (default: 1.0)
  - `default_index`: Default index for scanning (default: nifty50)
  - `default_indices`: Default indices for opportunities scanner (default: ["nifty50", "niftybank", "niftyit"])
  - `default_holding_days`: Default holding period (default: 30)
  - `paper_trading_mode`: Always true for safety
  - `name`: Optional user name for dashboard greeting
  - `setup_date`: When profile was created

  **Profile Path:** Uses absolute path relative to project root for reliability:
  ```python
  PROFILE_PATH = Path(os.path.join(
      os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
      "data", "profile.json"
  ))
  ```

  ---

  ## 🔌 External Dependencies

  - **yfinance**: Yahoo Finance data
  - **requests**: HTTP requests for NSE data
  - **nsemine**: NSE delivery/trade data (primary source for delivery %)
  - **pandas**: Data manipulation
  - **numpy**: Numerical computations (used heavily in indicators)
  - **click**: CLI framework
  - **rich**: Terminal output formatting
  - **pytz**: Timezone handling (IST for market hours)
  - **sqlite3**: Database engine for backtesting storage (Python stdlib)
  
  ---

  ## 📝 User Requirements (To Be Implemented)

  > **Note:** Add new requirements here as they come up. Check off when complete.

  - [x] Fetch stock info from list input
  - [x] Export results to CSV/JSON
  - [x] Support for multiple indices
  - [x] Watchlist management
  - [x] **Signal Accuracy Tracking** - Track BTST signal outcomes (win/loss rates, returns)
  - [x] **Delivery % Integration** - Fetch delivery % from NSE, add to volume scoring (15 pts), display in scan table
  - [x] **Market Regime Detection** - Analyze Nifty 50 trend to adjust confidence thresholds
  - [x] **Events Calendar** - Track F&O expiry, RBI/Fed meetings, Budget with warnings
  - [x] **Backtesting Database** - SQLite infrastructure for storing backtest runs and signals
  - [x] **Backtesting Engine** - Core backtest logic (iterate dates, simulate signals, calculate outcomes)
  - [x] **Backtest Reporting** - Detailed reports with breakdowns by holding period, regime, top winners/losers
  - [ ] **LLM Signal Explanation** - Use LLM to generate human-readable explanations for why a signal was triggered
  - [ ] **Migrate Accuracy Tracker to SQLite** - Currently uses JSON (`data/accuracy/signals.json`), should migrate to SQLite for consistency with backtesting storage
  - [ ] Real-time websocket data (currently polling-based)
  - [ ] Alerting/notifications
  - [ ] Web dashboard
  - [x] **Position Tracking** - Track open positions with daily refresh, trailing stops, exit conditions, and HOLD/ADD/EXIT recommendations
  - [ ] Options chain analysis

  ### Accuracy Tracking System (NEW)

  The accuracy tracker provides feedback loop for improving the algorithm:

  ```bash
  # After running scan, check accuracy
  python main.py accuracy

  # View pending signals
  python main.py pending
  ```

  **Features:**
  - Auto-saves all BUY signals when scanning
  - Tracks entry price, target, stop-loss
  - Resolves signals when: target hit, stop-loss hit, or holding period expires
  - Calculates win rate, average return, confidence comparison
  - Shows top 3 best and worst performing signals

  **Data Storage:**
  - Stored in `data/accuracy/signals.json`
  - Simple JSON file — ⚠️ planned migration to SQLite for consistency with backtesting storage

  ---

  ## 🧪 Testing

  ```bash
  # Test data fetcher
  python main.py test-fetcher

  # Test fetch command
  python main.py fetch -s RELIANCE

  # Test scan command
  python main.py scan --index nifty50 -d 5

  # Test events command
  python main.py events -d 60
  ```

  ---

  ## 📊 Data Sources

  1. **NSE Official**: https://www.nseindia.com (Index constituents)
  2. **NiftyIndices**: https://www.niftyindices.com (Alternative index data)
  3. **Yahoo Finance**: https://finance.yahoo.com (Stock prices via yfinance)

  ---

  ## ⚙️ Configuration (config.py)

  - `MIN_CONFIDENCE_THRESHOLD`: Minimum signal confidence (default: 75 — raised from 70 for higher quality signals only)
  - `DEFAULT_HOLDING_PERIOD`: Default holding days (default: 1)
  - `CACHE_TTL_HOURS`: Cache validity (default: 24)
  - `DATA_DIR`: Data directory path
  - `DEFAULT_PERIOD`: Historical data period (default: 3mo)
  - `RATE_LIMIT_DELAY`: API rate limiting (default: 0.5s)
  - **Delivery % thresholds:**
    - `DELIVERY_HIGH_THRESHOLD`: 60 → 15 pts
    - `DELIVERY_MID_THRESHOLD`: 40 → 10 pts
    - `DELIVERY_LOW_THRESHOLD`: 20 → 5 pts
  - **Market Regime Settings:**
    - `REGIME_SIDEWAYS_ADJUSTMENT`: 10 (points added to threshold)
    - `REGIME_BEAR_ADJUSTMENT`: 25 (points added to threshold — effectively filters bear market signals)
    - `REGIME_CACHE_MINUTES`: 60 (regime cache TTL)
  - **Events Calendar Settings:**
    - `EVENTS_LOOKAHEAD_DAYS`: 3 (how many days ahead to warn in scan)
  - **ATR Target Settings:**
    - `ATR_TARGET_MULTIPLIER`: Target multiplier per holding day (default: 0.15)
    - `MAX_TARGET_LARGE_CAP`: Legacy single cap (default: 4.0) — replaced by tiered caps below
    - `MAX_TARGET_MIDSMALL_CAP`: Legacy single cap (default: 6.0) — replaced by tiered caps below
  - **Tiered Target Caps (by holding period):**
    - Large Cap: `MAX_TARGET_LARGE_CAP_SHORT`: 4.0% (1-5d), `_MID`: 8.0% (6-15d), `_LONG`: 15.0% (16-30d)
    - Mid/Small Cap: `MAX_TARGET_MIDSMALL_CAP_SHORT`: 6.0% (1-5d), `_MID`: 12.0% (6-15d), `_LONG`: 20.0% (16-30d)
  - **ATR Stop Loss Settings (asymmetric — tighter than targets):**
    - `ATR_STOP_LOSS_MULTIPLIER`: ATR multiplier for stop loss (default: 1.5 — increased from 1.0)
    - `MAX_STOP_LOSS_LARGE_CAP`: Max stop loss % for large caps (default: 2.5)
    - `MAX_STOP_LOSS_MIDSMALL_CAP`: Max stop loss % for mid/small caps (default: 4.0)
  - **Backtesting Settings:**
    - `BACKTEST_DB_PATH`: SQLite database path (default: data/backtest.db)
    - `BACKTEST_MIN_PERIOD`: Minimum historical period for backtests (default: 6mo)
    - `BACKTEST_MAX_HOLDING_DAYS`: Maximum holding period (default: 30)
    - `BACKTEST_MIN_HOLD_DAYS`: Days to skip SL check (default: 3 — gives positions time to breathe)
    - `CATASTROPHIC_DROP_PCT`: Single-day drop % for immediate exit (default: 5.0% — bypasses time filter)
  - **Position Sizing Settings:**
    - `MAX_CAPITAL_PER_TRADE_PCT`: Max % of capital per single trade (default: 15.0)
    - `MAX_CAPITAL_DEPLOYED_PCT`: Max % of total capital deployed at once (default: 60.0)
    - `MAX_OPEN_POSITIONS`: Max number of open positions (default: 8)
    - `MIN_POSITION_VALUE`: Minimum ₹ per position (default: 10,000)
  - **Pyramid Settings:**
    - `PYRAMID_TRIGGER_PCT`: Add to winning position at +X% gain (default: 4.0)
    - `PYRAMID_SIZE_PCT`: Pyramid = X% of original position (default: 50.0)
    - `PYRAMID_MAX_POSITION_PCT`: Max % of capital in one stock incl. pyramid (default: 25.0)

> Hidden test commands (not shown in --help):
> `test-position-sizer` — Test position sizing engine with mock data
> `test-recovery` — Test recovery analyzer for a stock at simulated -3% loss

  ---

## 🚧 Known Limitations

1. **Data Freshness**: Yahoo Finance may cache data locally — use `--fresh` flag to force re-fetch if RSI/prices seem stale
2. **EOD Data Only**: During market hours, current day's candle updates every 15-20 minutes — run scan after 3:30pm for complete EOD data
3. NSE website scraping may break if NSE changes their site
4. No real-time websocket connection
5. Limited to NSE stocks (no BSE support yet)
6. Delivery % is only available during/after market hours — NSE does not publish it outside trading hours
7. Market cap classification covers Nifty 100 + Midcap 150 universe only — stocks outside this are assumed small cap by default
8. RBI/Fed meeting dates are hardcoded for 2026 — need annual updates
9. Backtester historical regime uses Nifty 50 only — may not represent broader market for midcap/smallcap stocks
10. Win rate improves significantly above confidence 70 — default threshold set accordingly
11. Bear market signals are effectively filtered (confidence adjustment +30) — algo is designed for bull and sideways markets only
12. Unknown regime (insufficient historical data) treated same as bear — filtered from signals
13. Algo is viable at 5-day hold (51% win rate, R/R 1.03) — 1-day BTST win rate is 20% and not recommended
14. Backtester uses day open price for gap-down exits (realistic) rather than SL price (impossible fill)

  ---

  ### Position Tracker (`src/position_tracker.py`)
  - `PositionTracker` class manages open positions with daily exit recommendations
  - **Persistence**: `data/positions.json` (auto-created)
  - **CLI Commands:**
    ```bash
    python main.py position-add RELIANCE 1395.50 10 --sl 1374        # Open position
    python main.py positions                                          # View & refresh all
    python main.py position-close RELIANCE 1425.00 -r "target hit"   # Close position
    ```
  - **Daily Refresh (`refresh()`)**: Fetches current price, updates P&L, checks exit conditions
  - **Exit Conditions (priority order):**
    1. Hard stop hit → EXIT
    2. Trailing stop hit (activates at +3% gain) → EXIT
    3. SL moves to breakeven at +2% gain (risk-free position)
    4. Pyramid triggered at +4% gain → ADD
    5. At -3% loss → RecoveryAnalyzer → HOLD/AVERAGE/EXIT
    6. Time expiry (30 days) → EXIT
  - **Position Management:**
    - SL moves to breakeven at +2% gain
    - Trailing stop activates at +3% gain
    - Pyramid triggered at +4% gain
  - **Daily Actions**: HOLD, ADD, AVERAGE, EXIT, WATCH — with plain-English reasons
  - **Portfolio Summary**: Total invested, current value, unrealised P&L, win rate for closed positions

  **Last Updated:** 2026-03-19
  **Version:** 2.4.0
  **Maintainer:** AI Agent / Developer
