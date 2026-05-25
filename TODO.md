# BTST Screener — TODO

Last updated: 2026-05-25

---

## Pending

- [ ] 🟡 **Alerts / notifications** — Telegram bot: SL hit, target hit, new signal. BTST requires 9:15am exit — alert removes need to watch screen. ~4h work.

- [ ] 🟡 **Position graduation (short → long)** — positions held >30d get `graduated` status: widen SL (7-10%), raise target (20-30%+), run long-mode recovery analysis. ~1 day. Park until you have actual graduated positions.

- [ ] 🟡 **Re-entry cooldown in live scan** — SL-hit symbol shouldn't appear as BUY next day. Build together with Telegram bot + automated daily `btst accuracy` run.

- [ ] 🟢 **Outcome weight retuning** — use component correlation to rebalance weights (35/28/25/12) after 20-30 logged trades. Blocked on outcome data.

- [ ] 🟢 **Regime ADX gradient** — ADX=24=sideways, ADX=26=bull, no gradient. Wait for 30+ outcomes to validate whether binary threshold is too coarse.

- [ ] 🟢 **Ascending flag — validate `flag_range < pole * 0.35` threshold** — intuition, not researched. After 30-50 logged flag trades, check if threshold correlates with WR. Consider ATR-relative threshold for volatile mid/small caps. Blocked on outcome pipeline.

- [ ] 🟢 **Survivorship bias fix in backtest** — backtests on current constituents; dropped stocks excluded. Inflates absolute WR ~5-10pp. Low priority until absolute P&L accuracy matters.

- [~] 🟢 **Multi-week pattern score in long mode** — PARKED. No validated edge for VCP/Flat Base/Ascending Triangle on NSE. Revisit only if 5y sim shows 100+ trades per pattern with WR >base+10pp.
