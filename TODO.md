# BTST Screener — TODO

Last updated: 2026-05-01

---

## Signal Quality Fixes (backtest-driven, priority order)


Backtest on Nifty50/100 over 6mo revealed 3 structural issues. Fix in order.

- [ ] 🔴 **Backtest gap — BTST bull win rate 51% vs 55% target** — Phase 2 did NOT close this gap (swing is separate mode). BTST-specific: scoring doesn't differentiate setups well enough in 80-90 confidence band. Needs dedicated scoring research via `btst outcomes` component correlation after 20-30 logged trades. *(Revisit after Phase 3 or with outcome data.)*


## Bugs to Fix

- [x] **`VIX_SKIP_ENTRY_THRESHOLD` name misleads** — renamed to `VIX_HALVE_POSITION_THRESHOLD` in `config.py` and `paper_trader.py`.

- [x] **Earnings date comparison silent bug** — normalized `datetime` → `date` via `.date()` before comparison in `_fetch_one`; earnings penalty now fires correctly.

- [x] **SL grace no depth check** — three-tier depth check added: ≤3% breach → HOLD, 3-8% → WATCH, >8% → EXIT. Thresholds in `config.SL_GRACE_SOFT_BREACH`/`SL_GRACE_HARD_BREACH`.

- [x] **`regime_exit` checks return from entry, not from peak** — added `peak_return_pct` field tracked daily in `_close_expired`; regime_exit now gates on `peak_return_pct < REGIME_EXIT_FLOAT_BAND` so positions that ran +5% and pulled back are not exited. Peak also tracked in `Position` model, `_refresh_single`, recovery_analyzer (EXIT→WAIT if peak ≥3%), and displayed in `btst positions` table.

- [x] **VIX halving skipped when sizer=None** — moved `vix_high` halving outside `if sizer is not None` block; fallback path now also halves on high VIX.

- [x] **`"TAKE PROFIT"` dead guard** — NOT dead. Tracker sets it at `position_tracker.py:272` (target 2 hit). Skip list in `_apply_regime_exit_flags` is correct; no change needed.

- [x] **Recovery analyzer overrides EXIT in `btst positions`** — moved recovery fetch+assess before table render; stored in `assessments` dict; overrides `pos.action` if EXIT + not trailing/breakeven SL + recovery disagrees. Recovery table reuses stored assessments (no double fetch).

---

## To Discuss Before Changing

---

## Scoring Improvements

---

## Feature Enhancements

- [ ] 🟡 **Integration tests for signal pipeline** — unit tests don't catch caller bugs (e.g. wrong params to scoring, wrong field in display). Add integration tests: realistic OHLCV fixture → full `_generate_signal_from_df` → assert signal fields (confidence range, signal type, rs_value wired, delivery_zscore wired). Also snapshot test for `btst analyze` output shape to catch CLI regressions.

- [ ] 🟡 **Fixture data design for integration tests** — before writing integration tests, design generated OHLCV fixtures (not CSV files). Use `np.linspace` / `pd.DataFrame` to build scenarios in code: bullish (trending up, RSI ~60, ADX > 30), bearish (below SMA200), sideways (low ATR, ADX < 20), 52w high breakout. Generated fixtures = deterministic, no real API calls, controllable indicator values. Store in `tests/fixtures.py`.

- [ ] 🟢 **Outcome weight retuning** — after 20–30 logged trades with component scores, use `btst outcomes` component correlation to decide if scoring weights (35/28/25/12) need rebalancing.

- [ ] 🟡 **Alerts / notifications** — push alerts when position hits SL or target. Currently all pull-based (run command to check). Telegram bot or email. Especially useful for overnight BTST positions — no need to watch screen.

- [ ] 🟡 **LLM explain layer** — `btst explain <symbol>` — passes structured score breakdown (confidence, component scores, RS, VIX, regime) to Claude API, streams plain-English reasoning. LLM narrates algo output, does not decide. Foundation for future agent.

- [ ] 🟡 **Position graduation (short → long)** — positions held > 30d get `graduated` status in `btst positions`. Adjusted rules: SL widens to 7–10%, target increases to 20–30%+, recovery analyzer runs long-mode fundamentals analysis. Shown in separate section. *(Deferred — discuss execution separately.)*

- [ ] 🟢 **Long-term wealth module** — `btst wealth --symbols TCS,INFY` — Buffett-style scoring: PE vs sector, dividend yield, 5y revenue CAGR, promoter holding trend, debt reduction. Separate module, not mixed with BTST scoring.

---

## Simulator Improvements (simulation-confirmed findings, priority order)

- [ ] 🟡 **Re-entry after SL** — stock hits SL on day 8, recovers to entry by day 12 — second setup missed. Flag symbol for re-scan 5 days after SL exit. Add `_recently_stopped` set in `PaperTrader`, skip symbol for 5 days after SL hit.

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


  