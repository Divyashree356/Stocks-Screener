# BTST Screener — TODO

Last updated: 2026-04-28

---

## Signal Quality Fixes (backtest-driven, priority order)


Backtest on Nifty50/100 over 6mo revealed 3 structural issues. Fix in order.

- [ ] 🔴 **Backtest gap — BTST bull win rate 51% vs 55% target** — Phase 2 did NOT close this gap (swing is separate mode). BTST-specific: scoring doesn't differentiate setups well enough in 80-90 confidence band. Needs dedicated scoring research via `btst outcomes` component correlation after 20-30 logged trades. *(Revisit after Phase 3 or with outcome data.)*


## Bugs to Fix

- [x] **Sector name normalization** — `_normalize_sector()` in `positions.py` maps broker/yfinance variants → canonical names (Technology, Financial Services, Industrials, etc.). Title-case fallback for unknown sectors.

- [x] **"Delivery % unavailable" message not user-readable** — currently prints raw debug-style text (e.g. `Delivery % unavailable: M&M`) after scan. Replace with single clean footer line listing symbols missing delivery data. Example: `ℹ Delivery data unavailable for: M&M, BAJAJ-AUTO`

- [x] **Recovery Assessment score legend unreadable** — compact inline text at bottom of `btst positions` recovery section. Replaced with Rich table showing score ranges, fundamentals condition, action, and plain-English meaning. `_print_recovery_legend()` in `positions.py`.

---

## To Discuss Before Changing

---

## Scoring Improvements

---

## Feature Enhancements

- [x] **Unit tests for scoring functions** — `scoring_long.py` (53), `scoring.py` BTST (123), `scoring_swing.py` (55). All 178 passing.

- [ ] 🟡 **Integration tests for signal pipeline** — unit tests don't catch caller bugs (e.g. wrong params to scoring, wrong field in display). Add integration tests: realistic OHLCV fixture → full `_generate_signal_from_df` → assert signal fields (confidence range, signal type, rs_value wired, delivery_zscore wired). Also snapshot test for `btst analyze` output shape to catch CLI regressions.

- [ ] 🟡 **Fixture data design for integration tests** — before writing integration tests, design generated OHLCV fixtures (not CSV files). Use `np.linspace` / `pd.DataFrame` to build scenarios in code: bullish (trending up, RSI ~60, ADX > 30), bearish (below SMA200), sideways (low ATR, ADX < 20), 52w high breakout. Generated fixtures = deterministic, no real API calls, controllable indicator values. Store in `tests/fixtures.py`.

- [ ] 🟢 **Outcome weight retuning** — after 20–30 logged trades with component scores, use `btst outcomes` component correlation to decide if scoring weights (35/28/25/12) need rebalancing.

- [ ] 🟡 **Alerts / notifications** — push alerts when position hits SL or target. Currently all pull-based (run command to check). Telegram bot or email. Especially useful for overnight BTST positions — no need to watch screen.

- [x] **Pre-market gap signal (Nifty Futures)** — front-month Nifty futures vs prev close = expected gap %. Shown in BTST scan, `btst positions`, and `btst dashboard`. 15-min cache. CAUTION warning if gap ≤ -0.5%.

- [x] **Sector rotation tracker** — `btst sector-rotation` command. Shows 1W%, 1M%, vs Nifty, trend per NSE sector index. Daily cache. Sector list hardcoded in `_SECTOR_LABELS` in `sector_strength.py`.

- [x] **Outcome logging UX** — scan shows `btst position-add SYM --price X -c CONF --sl Y` hints after signals table. Frictionless single-command logging.

- [x] **Component score storage + outcome correlation** — `position-add` silently fetches V/M/T/P scores via screener at entry. `btst outcomes` shows per-trade scores + win rate by confidence tier + component correlation (needs 10+ scored trades). Blocked on data — need 20-30 closed trades to use correlation.

- [x] **Portfolio concentration check** — sector breakdown table in `btst positions`. Sectors backfilled via parallel yfinance on first run (stored in position JSON). Warns if 3+ positions in same sector or >50% weight in one sector.

- [x] **NSE bulk/block deal scraper** — `src/market/bulk_deals.py` + `btst announcements` command. ★ flag in scan for BUY signals with institutional activity. Daily cache.

- [x] **NSE corporate announcements** — `btst announcements` command shows bulk + block deal table. Auto-fetched on scan (daily cache, no extra latency).

- [x] **SQLite migration** — all storage (positions, portfolios, accuracy, caches, watchlist, profile) in `data/btst.db`. Eliminated 140+ JSON files. Migration script: `scripts/migrate_to_sqlite.py`.

- [ ] 🟡 **LLM explain layer** — `btst explain <symbol>` — passes structured score breakdown (confidence, component scores, RS, VIX, regime) to Claude API, streams plain-English reasoning. LLM narrates algo output, does not decide. Foundation for future agent.

- [ ] 🟡 **Position graduation (short → long)** — positions held > 30d get `graduated` status in `btst positions`. Adjusted rules: SL widens to 7–10%, target increases to 20–30%+, recovery analyzer runs long-mode fundamentals analysis. Shown in separate section. *(Deferred — discuss execution separately.)*

- [x] **Pyramid surfacing** — wired to `btst positions`: shows ADD MORE section when `position.action == "ADD"`, with pyramid sizing and new SL = entry price.

- [x] **Stock compare command** — `btst compare RELIANCE TCS [--mode btst|swing|long|auto]` — side-by-side table with price, signal, confidence, RS, scoring breakdown, RSI, ADX, MACD, delivery %, trade setup, fundamentals.

- [ ] 🟢 **Long-term wealth module** — `btst wealth --symbols TCS,INFY` — Buffett-style scoring: PE vs sector, dividend yield, 5y revenue CAGR, promoter holding trend, debt reduction. Separate module, not mixed with BTST scoring.

- [ ] 🟢 **Paper trading / simulation** — virtual portfolio with given capital, runs signals on historical data, tracks P&L, drawdown, win rate across concurrent positions. Discuss execution separately.

---

## Simulator Improvements (simulation-confirmed findings, priority order)

- [ ] 🔴 **VIX gate — skip new entries when VIX > 20** — Mar 2026 and Jun-Aug 2025 had 11-22% win rates during market crashes. VIX constants already exist in config, not wired to simulator. Add gate: if India VIX > 20, skip `_try_open()` entirely. Low effort, high crash protection.

- [ ] 🔴 **Midcap universe expansion** — current 109 symbols → ~12 trades/month. Adding niftymidcap150 (~260 symbols total) increases trade frequency. Mid caps have wider ATR targets (up to 10%) → higher avg win potential. Testing in progress.

- [ ] 🟡 **Regime-aware exit** — currently same exit for all market conditions ("hit target or wait 15 days"). In sideways/bear, exit at day 10 if position floating near 0%. In bull, hold full 15d. No code exists for this — new logic in `_close_expired()`.

- [ ] 🟡 **Re-entry after SL** — stock hits SL on day 8, recovers to entry by day 12 — second setup missed. Flag symbol for re-scan 5 days after SL exit. Add `_recently_stopped` set in `PaperTrader`, skip symbol for 5 days after SL hit.

- [ ] 🟢 **Component scoring research** — no component (volume/momentum/technical/pattern) predicts wins. All neutral in correlation. Research what raw indicators actually separate winners from losers in closed trades: entry-day RSI, volume spike ratio, distance from SMA20. May reveal better scoring weights.

- [ ] 🟢 **Position sizing in crashes** — in bear/high-VIX months, reduce position size from 8% → 4% of capital automatically. Limits drawdown in bad months without missing all signals.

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

- [x] **Smart-days misses 1d and 3d tiers** — resolved by `--mode auto` which evaluates all 9 tiers (1,3,5,7,10,15,20,25,30d). Pure BTST (1d) and 3d now scored.


❯ update claude md with new architectire and all changes , include the once which we have not committed will commit them later  