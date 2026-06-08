"""Swing diagnostic — slice closed trades to find WHERE the strategy bleeds.

Runs PaperTrader (swing) over 2y full period, then tabulates trades by:
  - win / loss
  - market regime (bull / sideways / bear)   ← prime suspect: losses in sideways/bear
  - confidence band (80-84 / 85-89 / 90+)
  - exit reason (hit_target / hit_stoploss / expired / regime_exit)
  - entry dip-depth bucket

Default = baseline A (SWING_PULLBACK_ENABLED off). Flip env to inspect pullback.

Run:
  .venv/bin/python scripts/diag_swing.py                          # baseline A
  SWING_PULLBACK_ENABLED=true .venv/bin/python scripts/diag_swing.py
"""
import os
import sys
from datetime import date, timedelta
from statistics import mean

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
from src.data.client import StockClient
from src.data.delivery_history import bootstrap_bulk
from src.analysis.paper_trader import PaperTrader


def _avg(xs):
    xs = [x for x in xs if x is not None]
    return mean(xs) if xs else 0.0


HDR = (f"{'bucket':<16} {'n':>5}  {'WR':>7}  {'avgRet':>7}  {'net%':>8}  "
       f"{'dip':>7}  {'peak':>7}")


def _row(label, trades):
    if not trades:
        return f"{label:<16} {'0':>5}  {'—':>7}  {'—':>7}  {'—':>8}  {'—':>7}  {'—':>7}"
    n = len(trades)
    wr = sum(1 for t in trades if t["outcome"] == "win") / n * 100
    ret = _avg([t["actual_return_pct"] for t in trades])
    net = sum(t["actual_return_pct"] for t in trades)   # total % summed = bleed/gain
    dip = _avg([t.get("entry_dip_pct") for t in trades])
    peak = _avg([t.get("peak_return_pct") for t in trades])
    return (f"{label:<16} {n:>5}  {wr:>6.1f}%  {ret:>+6.2f}%  {net:>+7.1f}%  "
            f"{dip:>6.2f}%  {peak:>+6.2f}%")


def _section(title, groups):
    print("\n" + title)
    print("-" * len(HDR))
    for label, trades in groups:
        print(_row(label, trades))


def main():
    pb = config.SWING_PULLBACK_ENABLED
    period, period_days = "2y", 730
    start_date = date.today() - timedelta(days=period_days)
    end_date = date.today() - timedelta(days=1)

    client = StockClient()
    symbols, seen = [], set()
    for sym in client.get_index_stocks("nifty50"):
        if sym not in seen:
            symbols.append(sym)
            seen.add(sym)

    print(f"\nSwing diagnostic  |  PULLBACK={pb}  |  v{config.SCORING_VERSION}  |  "
          f"{start_date} → {end_date}  |  {len(symbols)} symbols")
    print("Bootstrapping delivery (bhavcopy)...")
    bootstrap_bulk(symbols, start_date)

    t = PaperTrader(mode="swing", max_positions=10,
                    min_confidence=config.MIN_CONFIDENCE_SWING, use_cache=False)
    t.run(symbols=symbols, holding_days=10, start_date=start_date,
          end_date=end_date, capital=123456, fetch_period=period)
    tr = t._closed_trades
    print(f"\nTotal closed trades: {len(tr)}   (net% = sum of trade returns = total bleed/gain)")
    print("\n" + HDR)

    _section("── win / loss ──", [
        ("WINS", [x for x in tr if x["outcome"] == "win"]),
        ("LOSSES", [x for x in tr if x["outcome"] == "loss"]),
    ])

    _section("── by regime ──", [
        (rg, [x for x in tr if x["market_regime"] == rg])
        for rg in ("bull", "sideways", "bear", "unknown")
    ])

    bands = [("conf80-84", 80, 85), ("conf85-89", 85, 90),
             ("conf90-94", 90, 95), ("conf95+", 95, 999)]
    _section("── by confidence band ──", [
        (lbl, [x for x in tr if lo <= x["confidence_score"] < hi])
        for lbl, lo, hi in bands
    ])

    _section("── by exit reason ──", [
        (st, [x for x in tr if x["status"] == st])
        for st in ("hit_target", "hit_stoploss", "expired", "regime_exit")
    ])

    dipb = [("dip<2%", 0, 2), ("dip2-4%", 2, 4), ("dip4-7%", 4, 7),
            ("dip7-12%", 7, 12), ("dip>12%", 12, 999)]
    _section("── by entry dip-depth ──", [
        (lbl, [x for x in tr if lo <= (x.get("entry_dip_pct") or 0) < hi])
        for lbl, lo, hi in dipb
    ])

    # regime × win/loss cross — does sideways/bear hold the losses?
    print("\n── regime × outcome (loss share) ──")
    for rg in ("bull", "sideways", "bear", "unknown"):
        sub = [x for x in tr if x["market_regime"] == rg]
        if not sub:
            continue
        losses = [x for x in sub if x["outcome"] == "loss"]
        loss_pnl = sum(x["actual_return_pct"] for x in losses)
        print(f"  {rg:<10} {len(sub):>4} trades  {len(losses):>4} losses  "
              f"loss net {loss_pnl:>+7.1f}%")
    print()


if __name__ == "__main__":
    main()
