# BTST Stock Screener

## 1. What It Does

A Python CLI that scans NSE/BSE stocks and generates BUY / WATCH / HOLD signals with 0–100 confidence scores. It combines volume analysis, momentum, technical indicators, and (in long mode) fundamentals to surface short-term BTST trades, swing positions, or positional holds — with ATR-based targets and stop losses already calculated.

## 2. Quick Start

```bash
# Install
pip install -e .

# Scan top 10 auto-mode signals across Nifty 50
btst scan --mode auto --indices nifty50 --top 10

# Deep-dive a single stock
btst analyze RELIANCE

# Backtest across two indices, 6-month window
btst backtest --indices nifty50,niftybank --period 6mo --mode auto

# Validate hypotheses on the 2 most recent backtest runs
btst hypothesis --latest 2
```

First run prompts for capital setup. All data is fetched from Yahoo Finance and NSE — no API keys required.

## 3. All CLI Commands

| Command | What It Does | Key Options |
|---------|-------------|-------------|
| `scan` | Scan indices / watchlist / symbols for signals | `--mode auto\|btst\|swing\|long`, `--top N`, `--min-confidence`, `--fresh` |
| `analyze SYMBOL` | Deep analysis of a single stock with full indicator breakdown | `--mode auto`, `--holding-days`, `--explain` |
| `explain SYMBOL` | Plain-English signal reasoning via Groq LLM | `--mode`, `--holding-days` |
| `backtest` | Paper-trade historical period, store results in SQLite | `--indices`, `--period 6mo\|1y\|3y`, `--mode auto\|btst\|swing\|long` |
| `hypothesis` | Test algo weak-spot hypotheses (ADX bands, SL tightness) against backtest data | `--run-id`, `--run-ids`, `--latest N` |
| `regime` | Current market regime (bull / sideways / bear) + upcoming events | `--days 30` |
| `dashboard` | Daily overview — capital, positions, win rate, unrealized P&L | `--capital` |
| `positions` | Open positions with HOLD / AVERAGE / EXIT recommendations | `--portfolio paper` |
| `watchlist` | View / add / remove watchlist symbols | `add SYMBOLS`, `remove SYMBOLS`, `--list NAME` |
| `events` | Upcoming F&O expiry, RBI policy, Budget dates | `--days` |
| `fetch --symbols` | Pre-fetch and cache OHLCV data for symbols | |
| `simulate` | Historical simulation with configurable parameters | `--index`, `--period`, `--mode`, `--sl-grace-days` |
| `compare A B` | Side-by-side signal comparison of two stocks | `--mode`, `--holding-days` |
| `accuracy` | Tracked signal outcome report | |
| `stocks INDEX` | List constituents of an NSE index | |
| `setup` | One-time capital and preferences setup | `--capital`, `--index`, `--holding-days` |
| `profile` | View current profile settings | |
| `announcements` | Today's NSE bulk and block deals | |
| `sector-rotation` | Sector momentum — gaining vs losing institutional money | |

## 4. Scan Modes

| Mode | Holding Period | Use Case | Confidence Threshold |
|------|---------------|----------|---------------------|
| `btst` | 1–5 days | Overnight momentum plays | 75 (65 in bull) |
| `swing` | 7–15 days | Multi-day swing trades | 80 |
| `long` | 20–30 days | Positional holds with fundamentals | 70 (bull only) |
| `auto` | 1–30 days | Best tier picked across all modes — evaluates all 9 tiers, selects highest-ranked | min(75, 80, 70) = 70 |

Auto mode scores each stock at every tier (1, 3, 5, 7, 10, 15, 20, 25, 30d), applies mode-appropriate weights per tier, then picks the tier with the best confidence-to-threshold × risk-reward ratio.

## 5. Signal Score Breakdown

| Component | Weight (BTST) | Weight (Swing) | Weight (Long) | What It Measures |
|-----------|:---:|:---:|:---:|---|
| Volume | 35 | 20 | 15 | Volume spike (vs 20d avg), delivery % z-score, accumulation ratio |
| Momentum | 25 | 25 | 20 | Intraday change %, relative strength vs Nifty, futures premium (BTST only), consolidation breakout |
| Technical | 28 | 40 | 35 | RSI, MACD, support/resistance proximity, ADX trend strength, close position in day range |
| Pattern | 12 | 15 | — | Reversal / continuation patterns, close position, detected setup quality |
| Fundamentals | — | — | 30 | PE vs sector, D/E ratio, revenue growth, margin trend, ROE (0–5 scale) |

Post-scoring adjustments applied on top:
- **Market regime**: sideways −10, bear −25 (tier-aware: short-term less penalised)
- **Earnings gate**: −10 if earnings within holding period + 2 days; force HOLD if earnings inside window
- **ATR volatility filter**: −5 / −10 for warn / heavy thresholds (tier-scaled)
- **Sector strength**: ±3 pts for strong / weak sector
- **Market breadth gate**: penalty when few stocks above SMA20 (distribution phase)
- **RS gate**: stock must outperform Nifty (>+2% for BUY, >0% for WATCH in sideways/bear)
- **Weak fundamentals filter**: −10 confidence in btst/swing if fundamentals score ≤ 1/5
- **R:R gate**: signal downgraded to HOLD if risk:reward < 1.8

## 6. Configuration

All settings live in `config.py` and can be overridden via environment variables (`.env` file supported).

### Confidence Thresholds

| Setting | Default | Purpose |
|---------|---------|---------|
| `MIN_CONFIDENCE_THRESHOLD` | 75 | Base BUY threshold (btst mode) |
| `MIN_CONFIDENCE_BULL` | 65 | Relaxed threshold in confirmed bull market |
| `MIN_CONFIDENCE_SWING` | 80 | Swing mode threshold (sim-confirmed) |
| `MIN_CONFIDENCE_LONG` | 70 | Long mode threshold (bull only) |

### Scoring Weights

| Setting | BTST | Swing | Long |
|---------|------|-------|------|
| `VOLUME_WEIGHT` | 35 | 20 | 15 |
| `MOMENTUM_WEIGHT` | 25 | 25 | 20 |
| `TECHNICAL_WEIGHT` | 28 | 40 | 35 |
| `PATTERN_WEIGHT` | 12 | 15 | — |
| `FUNDAMENTALS_WEIGHT` | — | — | 30 |

Weights must sum to 100 per mode.

### Stop Loss & Targets

| Setting | Default | Purpose |
|---------|---------|---------|
| `ATR_STOP_LOSS_MULTIPLIER` | 1.5 | SL distance = ATR × this |
| `MAX_STOP_LOSS_LARGE_CAP` | 2.5% | Hard cap for large-cap BTST/swing |
| `MAX_STOP_LOSS_MIDSMALL_CAP` | 4.0% | Hard cap for mid/small-cap BTST/swing |
| `MAX_STOP_LOSS_LARGE_CAP_LONG` | 5.0% | Wider cap for long mode |
| `MAX_STOP_LOSS_MIDSMALL_CAP_LONG` | 7.0% | Wider cap for long mode |
| `ATR_TARGET_MULTIPLIER` | 0.15 | Per-day target multiplier |
| `MAX_TARGET_LARGE_CAP` | 7.0% | Target ceiling for large-cap |
| `MAX_TARGET_MIDSMALL_CAP` | 10.0% | Target ceiling for mid/small-cap |
| `MIN_RISK_REWARD` | 1.8 | Minimum R:R for BUY signal |

### VIX Thresholds (BTST / Swing only)

| Setting | Default | Effect |
|---------|---------|--------|
| `VIX_LOW` | 15 | Below = calm, full position size |
| `VIX_MODERATE` | 22 | Above = reduce size 50% |
| `VIX_HIGH` | 25 | Above = high risk warning |
| `VIX_HALVE_POSITION_THRESHOLD` | 20 | Halve position size above this |

### Relative Strength

| Setting | Default | Purpose |
|---------|---------|---------|
| `RS_STRONG_THRESHOLD` | +2.0% | Outperformance needed for BUY gate |
| `RS_WEAK_THRESHOLD` | 0.0% | Outperformance needed for WATCH gate |
| `RS_BULL_DRAG_THRESHOLD` | −3.0% | Underperformance in bull → downgrade |

### Delivery Z-Score (Phase 6)

| Setting | Default | Purpose |
|---------|---------|---------|
| `DELIVERY_ZSCORE_HIGH` | 1.5 | z > 1.5 → max delivery points |
| `DELIVERY_ZSCORE_MID` | 0.5 | z > 0.5 → 60% points |
| `DELIVERY_ZSCORE_LOW` | −0.5 | z > −0.5 → 30% points |
| `DELIVERY_MIN_HISTORY` | 10 | Days needed for valid z-score |

### Futures Premium (Phase 9, BTST only)

| Setting | Default | Effect |
|---------|---------|--------|
| `FUTURES_PREMIUM_HIGH` | 0.3% | Above → +3 pts to momentum |
| `FUTURES_PREMIUM_MID` | 0.1% | Above → +1 pt |
| `FUTURES_DISCOUNT_THRESHOLD` | −0.2% | Below → −3 pts penalty |

### Position Sizing

| Setting | Default | Purpose |
|---------|---------|---------|
| `MAX_CAPITAL_PER_TRADE_PCT` | 8% | Max capital per single trade |
| `MAX_CAPITAL_DEPLOYED_PCT` | 60% | Max total capital deployed |
| `MAX_OPEN_POSITIONS` | 8 | Concurrent open positions |
| `SL_GRACE_DAYS` | 7 | Days to ignore SL (let position recover) |
| `TRAILING_ACTIVATE_PCT` | 6.0% | Activate trailing stop at this gain |
| `TRAILING_STOP_PCT` | 4.0% | Trail stop this % below peak |

## 7. Architecture

**Data Layer** (`src/data/`) fetches market data from external sources. `stock_fetcher.py` pulls OHLCV from yfinance with a fallback price chain (`fast_info.last_price` → `currentPrice` → `regularMarketPrice`). `delivery_fetcher.py` and `futures_fetcher.py` use the `nse` / `nsemine` libraries for NSE-specific data (delivery %, front-month futures premium). `delivery_history.py` maintains a per-stock 60-day rolling baseline for z-score calculation. `StockClient` coordinates all fetchers with 5-min stock cache and 24-hr index cache. Bulk scans use `ThreadPoolExecutor(max_workers=15)` for parallel delivery + fundamentals fetches.

**Core Layer** (`src/core/`) contains the signal engine. `screener.py` orchestrates multi-mode scoring: for each stock, it computes indicators once via `indicators/`, evaluates all applicable tiers in auto mode, and picks the best via `_best_tier_signal`. `scoring.py` and mode-specific files (`scoring_swing.py`, `scoring_long.py`) contain pure stateless scoring functions. Post-scoring adjustments (regime, earnings, VIX, sector, breadth, RS gate, fundamentals filter) are applied in `screener.py`. ATR-based targets and stop losses are computed per holding period and market-cap tier.

**Analysis Layer** (`src/analysis/`) handles backtesting and validation. `backtester.py` runs historical paper trades across configurable periods. `hypothesis_checker.py` validates weak-spot hypotheses (ADX band win rates, SL tightness) against stored backtest results. `market_regime.py` detects bull/sideways/bear from Nifty EMA position. `fundamentals_fetcher.py` scrapes screener.in with yfinance fallback. `llm_explainer.py` streams plain-English reasoning via Groq (Qwen 3 32B).

**CLI Layer** (`src/cli/`) exposes all commands through Click. `scanning.py` handles `scan`, `analyze`, `explain`, `simulate`, and `hypothesis`. `market.py` handles `backtest`, `regime`, `announcements`, `sector-rotation`. `positions.py` manages paper trading portfolios with recovery analysis and averaging recommendations. All output uses Rich for formatted tables and colored text. Data is persisted in SQLite (`data/backtest.db`) for backtest results and JSON files for positions and profiles.

## 8. Key Design Decisions

- **ATR-based SL (not fixed %)**: A 2.5% stop on a ₹200 stock with 1% daily ATR is meaningless. ATR × 1.5 adapts to each stock's actual volatility. Capped at market-cap-tier maximums to prevent absurd stops on volatile small-caps.

- **SL floor = 1× ATR (H2 hypothesis result)**: Backtesting showed that medium/long losses clustered where SL was within 1× ATR of entry — the cap was firing and placing stops in the noise zone. The fix ensures SL is never tighter than 1× ATR from entry.

- **Auto mode picks best tier, not all tiers**: Scanning all 9 tiers per stock and showing every signal would flood the user with near-duplicate entries (same stock at 7d, 10d, 15d). Instead, `_best_tier_signal` scores all tiers, filters by minimum target % and regime-aware max days, then returns the single best signal ranked by (confidence / threshold) × risk-reward.

- **RS gate purpose**: A stock +2% on a day when Nifty is +3% is actually underperforming. The RS gate requires stocks to outperform Nifty for BUY signals in sideways/bear markets (>+2% for BUY, >0% for WATCH), and penalises stocks dragging in bull markets (<−3% vs Nifty → downgrade to WATCH).

- **Delivery z-score purpose**: A stock that normally delivers 70% at 45% delivery is bearish (institutions selling), not bullish. Fixed thresholds (20/40/60%) miss this entirely. Phase 6 replaced them with a per-stock z-score vs 60-day rolling baseline — same delivery % scores differently depending on the stock's own history.

- **Hypothesis checker workflow**: Rather than guessing which algo weaknesses matter, the hypothesis checker tests specific hypotheses against backtest data. H1: "Are ADX 20-25 signals (penalised as sideways) actually profitable?" → if yes, graduated ADX scoring is warranted. H2: "Do losses cluster where SL < 1× ATR?" → if yes, SL anchoring to support is needed. Run `btst hypothesis --latest N` after backtesting to validate before coding changes.

## 9. Data Files

| Path | Purpose |
|------|---------|
| `data/profile.json` | User capital, preferences, default indices |
| `data/watchlist.txt` | Stock symbols (one per line) |
| `data/positions.json` | Active trading positions (default portfolio) |
| `data/portfolios/` | Per-portfolio position JSON (e.g. `divyashree-zerodha.json`) |
| `data/backtest.db` | SQLite — backtest runs, signals, outcomes |
| `data/indices.json` | Cached NSE index constituents |
| `data/accuracy/` | Signal performance history |
| `data/cache/` | Disk cache for OHLCV (5-min TTL) and sector strength (30-min TTL) |

## 10. Known Limitations

- **Delivery % is live-only** — backtesting always uses 0 for the delivery component. NSE delivery API requires session cookies and only returns current-day data.
- **yfinance D/E and ROE are unreliable for Indian companies** — different balance sheet formats. Screener.in is the primary fundamentals source; yfinance is fallback. A warning is shown when yfinance is used.
- **15–20 minute delayed prices** — yfinance free tier is not real-time. Sufficient for end-of-day scanning but not for intraday execution.
- **No alerts / notifications** — all position monitoring is pull-based (run `btst positions` to check). No Telegram or email integration yet.
- **Futures premium is market-hours only** — NSE futures data is unavailable outside trading hours, so the premium component is 0 in pre/post-market scans.