# BTST Screener — TODO

Last updated: 2026-05-07

---

## P1 — Directly affects trading decisions

- [ ] 🔴 **Outcome tracking pipeline** — `btst outcomes log <symbol> <entry> <exit> <date>` stores trades with component scores at signal time. `btst outcomes correlate` add which component (volume/momentum/technical/pattern) predicts wins. Enables weight retuning. Without this, V=35/M=25/T=28/P=12 are unvalidated guesses. ~1 day work.

- [ ] 🔴 **Transaction costs in backtest** — add brokerage (0.03%), STT (0.1% sell side), slippage (0.1% estimate) per round trip. Add net return column to backtest output. Currently showing gross returns — overstates edge by 0.3-0.4% per trade. ~2h work.

- [ ] 🟡 **Alerts / notifications** — Telegram bot: SL hit, target hit, new signal. BTST requires 9:15am exit — alert removes need to watch screen. ~4h work.

- [ ] 🟡 **Persist default scan mode in profile** — `btst profile set default-mode swing`. Currently no way to persist mode preference. Swing recommended for ₹5L capital (lower cost drag). ~1h work.

- [ ] 🔴 **Backtest gap — BTST bull win rate 51% vs 55% target** — needs component correlation after 20-30 logged trades via outcome tracking pipeline above. *(Revisit after outcomes data.)*

---

## P2 — Improves signal quality

- [ ] 🔴 **Benchmark comparison in backtest** — compare strategy returns vs Nifty buy-and-hold over same period. Show alpha, Sharpe ratio. Currently no way to know if algo beats passive investing. ~2h work.

- [ ] 🔴 **Position sizing in backtest** — all signals currently equal-weight, ignores capital limits. Add max 2-3 concurrent positions, 1% risk per trade. Realistic P&L curve vs current idealized. ~3h work.

- [ ] 🟡 **Fundamentals for Indian cos — fix yfinance gap** — D/E and ROE from yfinance wrong for Indian balance sheets (different format). Tickertape JSON API partially built — wire fully. Long mode fundamentals unreliable without this. ~3h work.

- [ ] 🟡 **Survivorship bias fix in backtest** — currently backtests on current index constituents. Stocks dropped from index 3-6mo ago excluded. NSE provides historical constituent lists — fetch and use correct constituents per signal date. ~1 day work.

- [ ] 🟡 **Delivery z-score baseline — min candles gate** — skip z-score if fewer than 20 non-zero delivery days in 60d window, fall back to fixed thresholds. Z-score on sparse data is noise. ~30min work.

- [ ] 🟡 **Fundamentals as hard filter in BTST/swing** — stocks with terrible fundamentals (high debt, negative ROE) carry gap-down risk. Add confidence penalty if fundamentals_score < 1/5. *Pick if: losses cluster on weak-fundamental stocks.*

- [x] 🟡 **ADX Task 1 — fix normalization bug** — replace binary gate (`return 0` when ADX < 20) with linear penalty in `calculate_technical_score`. ADX < 15 → −14 pts, ADX 15–20 → −7 pts, ADX ≥ 20 → 0. Denominator `_BACKTEST_MAX_SCORE=92` becomes mathematically correct. Affects live screener + backtest. ~30min.

- [x] 🟡 **ADX Task 2 — slope signal for BTST** — rising ADX below 20 = trend forming → halve penalty. Catches Phase 7 breakout moment before ADX clears gate. Needs slope computed from last 5 days of ADX history (requires `df` param). ~1h.

- [x] 🟡 **ADX Task 3 — slope signal for Swing** — ADX rising through 20 over 5d = sweet spot entry → small bonus. Flat ADX ≥ 20 → neutral. Differentiates early-trend entry from stale confirmed trend. ~1h.

- [ ] 🟡 **ADX Task 4 — slope signal for Long** — falling ADX from high (e.g. 42→28) = trend exhaustion → penalty. Protects against entering distribution phase on 20-30d hold. ~1h.

---

## P3 — Code review findings (prioritised)

### 🔴 Critical — fix before trusting backtest results

### 🔴 Critical (code review — unfixed)

### 🟡 Warning (code review — unfixed)

### 🟢 Suggestions

## P3 — Code quality / robustness

- [ ] 🟢 **Outcome weight retuning** — after 20–30 logged trades, use component correlation to decide if weights (35/28/25/12) need rebalancing. *(Blocked on outcome tracking pipeline.)*

- [ ] 🟡 **Position graduation (short → long)** — positions held >30d get `graduated` status. Adjusted SL (7-10%), target (20-30%+), long-mode recovery analysis. ~1 day work.

---

## P5 — Features (after validation)

- [ ] 🟡 **Re-entry cooldown in live scan** — recently stopped-out symbol shouldn't appear as BUY next day. Currently sim-only. ~2h work.

- [ ] 🟡 **Regime ADX gradient** — ADX=24=sideways, ADX=26=bull, no gradient. H1 confirmed penalty is correct but could be graduated. *Wait for 30+ outcomes first.*

- [ ] 🟢 **Long-term wealth module** — `btst wealth --symbols TCS,INFY` — Buffett-style: PE vs sector, dividend yield, 5y revenue CAGR, promoter holding, debt reduction.

- [ ] 🟢 **BTST→swing conversion in sim** — check if holding BTST signals longer (swing) improves R:R. Sim experiment only.

- [ ] 🟢 **yfinance data reliability audit** — cross-check OHLCV against NSE/BSE for sample symbols. Quantify error rate.

