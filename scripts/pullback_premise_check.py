"""Step 0 premise check (read-only, no scoring touched).

Question: in the nifty50 universe, do DIP-in-uptrend setups beat AT-60d-high
(breakout) setups on raw forward returns over the next 7/10/15 days?

If dips do NOT beat breakouts here, we do NOT build pullback-entry scoring.

Method: for every stock, every day with enough history, tag the day as a
"breakout" setup and/or a "pullback" setup, then record what the stock did
over the next N days. Compare avg forward return + win rate per bucket.

No portfolio, no 10-slot cap, no confidence gate — pure setup→outcome.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from src.data.stock_fetcher import StockDataFetcher
from src.data.index_fetcher import IndexFetcher
from src.core.indicators import signals as ind

FORWARD_DAYS = [7, 10, 15]
NIFTY = "^NSEI"


def sma(s: pd.Series, n: int) -> pd.Series:
    return s.rolling(n).mean()


def main() -> None:
    idx = IndexFetcher()
    syms = idx.get_index_symbols("nifty50")
    ns = [s if s.endswith(".NS") else f"{s}.NS" for s in syms]

    fetcher = StockDataFetcher()
    print(f"Fetching 2y OHLCV for {len(ns)} symbols + Nifty...")
    data = fetcher.fetch_ohlcv_bulk(ns + [NIFTY], period="2y")

    nifty = data.get(NIFTY)
    if nifty is None or nifty.empty:
        print("No Nifty data — abort.")
        return
    nifty_close = nifty["Close"].reset_index(drop=True)
    nifty_ret20 = nifty_close.pct_change(20)

    # buckets: list of forward returns per setup type, per horizon
    rows = {("breakout", d): [] for d in FORWARD_DAYS}
    rows.update({("pullback", d): [] for d in FORWARD_DAYS})

    n_stocks = 0
    for sym in ns:
        df = data.get(sym)
        if df is None or len(df) < 230:
            continue
        df = df.reset_index(drop=True)
        full = ind.calculate_all_indicators(df.copy())
        close = full["Close"]
        high = full["High"]
        rsi = full["RSI"]
        atr = full["ATR"]
        ema20 = full["EMA_20"]
        sma50 = full["SMA_50"]
        sma200 = sma(close, 200)
        high60 = high.rolling(60).max()
        ret20 = close.pct_change(20)

        # align nifty 20d return by position (both reset to 0..len). Use tail overlap.
        # nifty and stock share trading calendar; align on last min(len) bars.
        m = min(len(close), len(nifty_ret20))
        n_ret20 = nifty_ret20.iloc[-m:].reset_index(drop=True)
        s_off = len(close) - m  # stock index offset to map into n_ret20

        last_testable = len(close) - (max(FORWARD_DAYS) + 1)
        if last_testable <= 205:
            continue
        n_stocks += 1

        for t in range(205, last_testable):
            price = close.iloc[t]
            if pd.isna(price) or price <= 0:
                continue
            if pd.isna(sma50.iloc[t]) or pd.isna(sma200.iloc[t]) or pd.isna(atr.iloc[t]):
                continue

            # --- uptrend-intact filter (shared falling-knife guard) ---
            sma50_rising = sma50.iloc[t] > sma50.iloc[t - 10]
            sma200_rising = sma200.iloc[t] > sma200.iloc[t - 20]
            ni = t - s_off
            rs_pos = (ni >= 0 and not pd.isna(n_ret20.iloc[ni])
                      and not pd.isna(ret20.iloc[t])
                      and ret20.iloc[t] > n_ret20.iloc[ni])
            uptrend = (price > sma50.iloc[t]) and sma50_rising and sma200_rising and rs_pos

            atr_pct = atr.iloc[t] / price

            # --- breakout setup: within 1% of 60d high ---
            is_breakout = (not pd.isna(high60.iloc[t])) and price >= 0.99 * high60.iloc[t]

            # --- pullback setup: uptrend + dipped near rising EMA20/SMA50 + RSI cooled ---
            near_ma = (abs(price - ema20.iloc[t]) / price < atr_pct) or \
                      (abs(price - sma50.iloc[t]) / price < atr_pct)
            rsi_cooled = (not pd.isna(rsi.iloc[t])) and 40.0 <= rsi.iloc[t] <= 50.0
            is_pullback = uptrend and near_ma and rsi_cooled

            if not (is_breakout or is_pullback):
                continue

            for d in FORWARD_DAYS:
                fwd = (close.iloc[t + d] - price) / price
                if pd.isna(fwd):
                    continue
                if is_breakout:
                    rows[("breakout", d)].append(fwd)
                if is_pullback:
                    rows[("pullback", d)].append(fwd)

    print(f"\nStocks used: {n_stocks}\n")
    print(f"{'setup':<10}{'horizon':<9}{'n':>6}{'avg ret':>10}{'win rate':>10}{'median':>9}")
    print("-" * 54)
    for setup in ("breakout", "pullback"):
        for d in FORWARD_DAYS:
            v = np.array(rows[(setup, d)], dtype=float)
            if len(v) == 0:
                print(f"{setup:<10}{d:<9}{0:>6}{'—':>10}{'—':>10}{'—':>9}")
                continue
            avg = v.mean() * 100
            wr = (v > 0).mean() * 100
            med = np.median(v) * 100
            print(f"{setup:<10}{str(d)+'d':<9}{len(v):>6}{avg:>9.2f}%{wr:>9.1f}%{med:>8.2f}%")
    print("\nVerdict cue: pullback avg ret + win rate must beat breakout at the")
    print("same horizon to justify building pullback-entry scoring.")


if __name__ == "__main__":
    main()
