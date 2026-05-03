# BTST Screener — TODO

Last updated: 2026-05-02

---

## Signal Quality Fixes (backtest-driven, priority order)


Backtest on Nifty50/100 over 6mo revealed 3 structural issues. Fix in order.

- [ ] 🔴 **Backtest gap — BTST bull win rate 51% vs 55% target** — Phase 2 did NOT close this gap (swing is separate mode). BTST-specific: scoring doesn't differentiate setups well enough in 80-90 confidence band. Needs dedicated scoring research via `btst outcomes` component correlation after 20-30 logged trades. *(Revisit after Phase 3 or with outcome data.)*


## Bugs to Fix
- [ ] 🟡 **Fundamentals fallback: add Trendlyne/Moneycontrol scraper** — when screener.in fails, yfinance D/E and ROE are unreliable for Indian companies (different balance sheet format). Add a second scraping fallback (Trendlyne or Moneycontrol) before yfinance fallback. ~3-4h.

- [ ] 🟢 **Fundamentals source warning in analyze** — when yfinance is used as fundamentals source (not screener.in), show a dim warning in `btst analyze` output: "D/E and ROE from yfinance — verify manually for Indian cos." ~30min.

---

## To Discuss Before Changing

---

## Scoring Improvements

---

## Feature Enhancements

- [ ] 🟡 **Tests: integration — `_generate_signal_from_df` end-to-end** — OHLCV fixture → full signal generation → assert signal fields (signal_type, confidence, component scores, support_level, adx, week_52_high). Catches scoring regressions no unit test covers. ~4-6h.

- [ ] 🟢 **Tests: edge case fixtures** — known patterns as OHLCV fixtures: overbought RSI (>75), no delivery data, earnings tomorrow, bear regime penalty, consolidation breakout. Assert correct signal_type + confidence change. ~3h.

- [ ] 🟢 **Tests: `_best_tier_signal` dispatch** — smart-days picks highest-ranked tier. Mock `_generate_signal_from_df` per tier, verify selection logic. ~3-4h.

- [ ] 🟢 **Tests: futures premium scoring path** — mock `FuturesFetcher`, test 3 premium bands (+3pts, +1pt, -3pts impact on momentum_score). ~2h.

- [ ] 🟢 **Tests: `record_average()` MFE reset** — after average-down, `peak_return_pct=0`, new entry price correct. ~2h.

- [ ] 🟢 **Outcome weight retuning** — after 20–30 logged trades with component scores, use `btst outcomes` component correlation to decide if scoring weights (35/28/25/12) need rebalancing.

- [ ] 🟡 **Alerts / notifications** — push alerts when position hits SL or target. Currently all pull-based (run command to check). Telegram bot or email. Especially useful for overnight BTST positions — no need to watch screen.

- [ ] 🟡 **LLM explain layer** — `btst explain <symbol>` — passes structured score breakdown (confidence, component scores, RS, VIX, regime) to Claude API, streams plain-English reasoning. LLM narrates algo output, does not decide. Foundation for future agent.

- [ ] 🟡 **Position graduation (short → long)** — positions held > 30d get `graduated` status in `btst positions`. Adjusted rules: SL widens to 7–10%, target increases to 20–30%+, recovery analyzer runs long-mode fundamentals analysis. Shown in separate section. *(Deferred — discuss execution separately.)*

- [ ] 🟢 **Long-term wealth module** — `btst wealth --symbols TCS,INFY` — Buffett-style scoring: PE vs sector, dividend yield, 5y revenue CAGR, promoter holding trend, debt reduction. Separate module, not mixed with BTST scoring.

---

## Simulator Improvements (simulation-confirmed findings, priority order)

---

## Algo Weak Spots (identified via full flow review 2026-05-02)

- [ ] 🟡 **Fundamentals as filter in BTST/swing** — currently fundamentals only score in long mode. For short holds they add noise as a scorer, but stocks with terrible fundamentals (high debt, negative ROE) carry extra gap-down risk on bad news. Proposal: add a hard filter (not score) in BTST/swing — if fundamentals_score < threshold (e.g. 1/5), apply confidence penalty or downgrade to WATCH. *Pick if: BTST losses cluster on stocks with weak fundamentals.*



These are structural issues visible in the code, not yet validated by outcome data. Pick only after sim or live trade data confirms the hypothesis.

- [ ] 🟡 **Regime ADX gate is binary** — ADX=24 = sideways, ADX=26 = bull, no gradient. A stock in a strong uptrend with ADX=24 gets sideways penalty. Fix: graduated ADX scoring (e.g. ADX 20-25 = partial bull, not full sideways). *Pick if: sideways rejections cluster on days where ADX is 20-26.*

- [ ] 🟡 **SL not anchored to support** — hard stop is `entry - ATR×1.5`, ignores actual support levels. SL may sit in the middle of a consolidation zone. Fix: use swing S/R to snap SL to nearest support below entry. *Pick if: SL hits cluster within 1 ATR of entry (too tight).*

- [ ] 🟡 **Recovery AVERAGE requires avg_signals ≥ 3** — avg_signals counts recent scan BUY signals, which only exist if you ran `btst scan` that day. Stale or missing scan = AVERAGE never fires. Fix: decouple or cache last-known signal count per symbol. *Pick if: AVERAGE recommendation rarely appears despite high recovery score.*

- [ ] 🟢 **No re-entry in live scan** — `_recently_stopped` cooldown exists in sim only. Live `btst scan` has no memory of past SL exits. Low-risk to add (stateless scan), but needs position tracker integration to know which symbols recently stopped out.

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


- [] should we add conversion of btst trades to swing or long in sim to check if it actually makes any impact 

- [] can we check how reliable is data provided by yfin
  