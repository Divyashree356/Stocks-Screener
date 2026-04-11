# BTST Screener — TODO

Last updated: 2026-04-11

---

## Immediate / Housekeeping

- [x] **Commit all pending changes** — handled manually by user.

- [x] **End-to-end smoke test after refactor** — confirmed working via `btst analyze RELIANCE --holding-days 1`.

- [ ] **Update `PROJECT_KT.md`** — skipped for now, will revisit later.

---

## Signal Quality / Validation

- [x] **Backtest the new scoring changes** — run `btst backtest --index nifty50 --period 6mo`
  to measure whether ADX, candlestick patterns, ATR filter, volume accumulation, MACD slope,
  and breakout detection actually improve signal accuracy vs. the pre-refactor baseline.

- [x] **Tune scoring weights based on backtest** — changed to 25/25/25/25. Raised MIN_RISK_REWARD 1.5→1.8. Raised short-tier sideways adj 5→12 (4/5 worst losses were sideways BTST).

- [x] **Earnings filter in signal generation** — earnings within holding window → force HOLD; within +2 days → −10 confidence. Uses yfinance calendar data.

---

## Testing

- [x] **Unit tests for `scoring.py`** — 39 tests, all passing (`tests/test_scoring.py`). Also caught and fixed NaN bug in `calculate_period_rsi` for flat price series.

- [x] **Regression test for R:R fix** — included in `TestRRVariance::test_btst_rr_not_uniform`.

---

## Architecture / Cleanup

- [x] **Remove `_generate_signal` legacy wrapper** — confirmed no callers, removed.

- [ ] **Export scoring functions from `src/core/__init__.py`** — currently `src/core/__init__.py`
  only has a docstring. If external modules ever need individual scoring functions, add exports.
  Not urgent — scoring.py is already importable directly.

---

## Feature Enhancements

- [x] **Sector strength filter** — `src/market/sector_strength.py`. Weak sector (below SMA20) → −5; strong (above SMA20 & SMA50) → +3. 60-min cache per sector index.

- [x] **VWAP as support/resistance** — 20-day rolling VWAP added to `calculate_all_indicators`. Used in `calculate_technical_score`: above → +2pts, at → +1pt, below → −2pts.

- [x] **Market breadth gate** — `src/market/breadth.py`. < 40% above SMA20 → −5 confidence; < 25% → −10. Cached 60 min. Wired into BTSTScreener.

- [x] **Trailing stop update for open positions** — `update_trailing_stops()` in `PositionTracker`, `btst update-stops` CLI command. Ratchets stops up only, shows table of changes.

- [x] **Code cleanup audit** — removed 4 unused imports from cli.py, 17 orphaned config keys removed from config.py.

- [x] **CLI cleanup — remove redundant commands** — removed `opportunities`, `portfolio`, `report`, `pending`, `fetch`, `test-fetcher`; folded `events` into `regime`; merged `backtest-history`/`backtest-report` as `--history`/`--report` flags on `backtest`.

- [x] **Overhaul `btst dashboard`** — removed emojis/box-drawing, clean layout with Portfolio/Signals/Positions/WatchList/NextActions sections.

- [x] **Enhance `btst accuracy` with breakdown analysis** — breakdowns by holding tier, regime, and confidence band added. Regime stored on SignalRecord at save time.

- [ ] **Paper trading feedback loop** — manual outcome logging (`btst outcome TITAN --entry 4505 --exit 4750`) + auto price-check after holding period expires. Aggregate outcomes to retune scoring weights. Build after 20-30 real forward-test trades.

---

## Known Weak Spots (revisit after 20-30 logged trades)

Each item below is a hypothesis. Pick it only if outcome data confirms the pattern.

- [ ] **Relative strength vs Nifty** — stock +2% when Nifty is -0.5% is a completely different
  signal from stock +2% when Nifty is +2%. Currently not measured at all. Add
  `stock_change - nifty_change` as a momentum input. *Pick if: wins cluster on days where
  relative strength is positive.*

- [ ] **Delivery % as stock-specific z-score** — fixed thresholds (20/40/60%) ignore that a
  normally 70%-delivery stock at 45% is bearish, not bullish. Replace with rolling 20-day
  average delivery per symbol; score the deviation. *Pick if: delivery score correlates weakly
  with outcomes at current fixed thresholds.*

- [ ] **Futures premium for BTST tier** — futures trading at premium to spot = market expects
  overnight move up. Best BTST-specific edge we don't currently use. NSE futures data is
  available via `nse` library. *Pick if: BTST win rate is below 55% on short-tier signals.*

- [ ] **Momentum scoring hard cliffs** — a +5.1% move is penalised vs +4.9%. A +1% breakout
  from a 3-week consolidation scores lower than a random +3% gap-up. Add consolidation
  detection (low ATR over last 10d + breakout today). *Pick if: losses cluster on gap-up days
  with no prior consolidation.*

- [ ] **Support/resistance quality** — current S/R uses simple recent highs/lows, not swing
  points or volume nodes. SL placed just below a real support level is more accurate than
  ATR × 1.5 alone. *Pick if: stop losses are hit within 1 ATR of entry (too tight).*

- [ ] **Smart-days misses 1d and 3d tiers** — tier representatives are 5d/15d/25d. Pure BTST
  (1d) and 3d setups are never scored. *Pick if: manual 1d analysis consistently outperforms
  the 5d smart-days pick.*


# IGNORE

# add parameters to doc, whatever we are updating in our algo
# remove 👀 WATCH 
# does todo list go away if we close claude
# simplify addition of stocks to watchlist
# add stop loss
# btst scan --index nifty50 --top 3 this command is taking much time then expected   
# hwo does accuracy tracker works currenlty