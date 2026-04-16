"""Averaging candidate analyzer — identifies portfolio positions ready for averaging down.

Signal-based approach (no hard day/% limits):
  1. Price not making new lower lows in last 5 candles (stabilizing)
  2. RSI was oversold (< 35) and is now turning up
  3. Volume on red days shrinking vs 10-day avg (selling pressure easing)
  4. Price near support — within 2% of swing low or 200 DMA
  5. Nifty not in 3+ consecutive red candles (market not in freefall)
  6. Bullish candlestick pattern detected in last 3 candles

Sizing recommendation:
  0-2 signals → Skip (not ready)
  3 signals   → Small avg (25% of original position size)
  4 signals   → Moderate avg (50%)
  5-6 signals → Full avg (100%)
"""

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import List, Optional

import pandas as pd

from src.data import StockDataFetcher
from src.trading.position_tracker import PositionTracker
from src.core.indicators.momentum import calculate_rsi
from src.core.indicators.volatility import calculate_atr
from src.core.indicators.trend import calculate_sma, calculate_support_resistance, is_near_support
from src.core.indicators.signals import detect_reversal_signal
from src.analysis.market_regime import RegimeDetector
from src.analysis.fundamentals_fetcher import fetch_fundamentals


@dataclass
class AvgSignalDetail:
    name: str
    met: bool
    reason: str


@dataclass
class AvgCandidate:
    symbol: str
    entry_price: float
    current_price: float
    down_pct: float
    original_shares: int = 0
    entry_date: date = None
    signals: List[AvgSignalDetail] = field(default_factory=list)
    signals_met: int = 0
    sizing_recommendation: str = "Skip"
    sizing_pct: int = 0
    post_avg_stop: float = 0.0
    skip_reason: str = ""
    next_check_days: int = 0  # estimated days until conditions may be met
    fundamentals_score: Optional[int] = None   # 0–5
    fundamentals_detail: str = ""              # "PE✓ D/E✓ Rev✗ Mgn✓ ROE✗"
    fundamentals_source: str = ""              # "screener", "yfinance", "unavailable"

    @property
    def original_investment(self) -> float:
        return self.entry_price * self.original_shares

    @property
    def avg_amount(self) -> float:
        """₹ amount to deploy when averaging."""
        return round(self.original_investment * self.sizing_pct / 100, 0)

    @property
    def avg_shares(self) -> int:
        """Shares to buy when averaging."""
        if self.current_price <= 0:
            return 0
        return int(self.avg_amount / self.current_price)

    @property
    def display_symbol(self) -> str:
        return self.symbol.replace(".NS", "").replace(".BO", "")


class AvgCandidateAnalyzer:
    """Analyze open positions for averaging opportunities."""

    @property
    def LONG_TERM_CUTOFF_DAYS(self) -> int:
        from src.storage.profile import get_lookback_days
        return get_lookback_days()

    def __init__(self, portfolio: str = "paper"):
        self.portfolio = portfolio
        self.fetcher = StockDataFetcher()
        self.regime_detector = RegimeDetector()

    def analyze(self) -> List[AvgCandidate]:
        """Return list of averaging candidates from the portfolio, sorted by signals met."""
        tracker = PositionTracker(portfolio=self.portfolio)
        open_pos = tracker.get_open_positions()

        if not open_pos:
            return []

        # Skip long-term holdings
        cutoff = date.today() - timedelta(days=self.LONG_TERM_CUTOFF_DAYS)
        open_pos = [p for p in open_pos if p.entry_date >= cutoff]

        # Market signal 5 — check once for all stocks
        nifty_freefall = self._check_nifty_freefall()

        results = []
        for pos in open_pos:
            candidate = self._analyze_position(pos, nifty_freefall)
            if candidate:
                results.append(candidate)

        results.sort(key=lambda x: x.signals_met, reverse=True)
        return results

    def _analyze_position(self, pos, nifty_freefall: bool) -> Optional[AvgCandidate]:
        """Analyze a single position for averaging readiness."""
        df = self.fetcher.fetch_ohlcv([pos.symbol], period="3mo", interval="1d")
        if df is None or df.empty:
            return None

        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.droplevel(1)

        if len(df) < 20:
            return None

        current_price = float(df["Close"].iloc[-1])
        entry_price = pos.entry_price

        # Skip if not in loss (use fresh price, not stored value)
        if current_price >= entry_price:
            return None

        # Over-averaging guard — max 2 times
        if pos.avg_count >= 2:
            return AvgCandidate(
                symbol=pos.symbol,
                entry_price=entry_price,
                current_price=current_price,
                down_pct=round(((current_price - entry_price) / entry_price) * 100, 2),
                original_shares=pos.shares,
                entry_date=pos.entry_date,
                sizing_recommendation="Skip",
                sizing_pct=0,
                skip_reason=f"Already averaged {pos.avg_count} times — no more averaging allowed",
            )

        down_pct = ((current_price - entry_price) / entry_price) * 100

        signals = [
            self._signal_no_new_lows(df),
            self._signal_rsi_turning_up(df),
            self._signal_volume_shrinking(df),
            self._signal_near_support(df, current_price),
            AvgSignalDetail(
                name="Market not in freefall",
                met=not nifty_freefall,
                reason="Nifty 3+ consecutive red days" if nifty_freefall else "Market stable"
            ),
            self._signal_bullish_pattern(df),
        ]

        signals_met = sum(1 for s in signals if s.met)

        if signals_met <= 2:
            sizing_recommendation = "Skip"
            sizing_pct = 0
        elif signals_met == 3:
            sizing_recommendation = "Small (25%)"
            sizing_pct = 25
        elif signals_met == 4:
            sizing_recommendation = "Moderate (50%)"
            sizing_pct = 50
        else:
            sizing_recommendation = "Full (100%)"
            sizing_pct = 100

        # Post-avg stop: current_price - 1.5 × ATR
        atr_series = calculate_atr(df["High"], df["Low"], df["Close"], period=14)
        atr = float(atr_series.iloc[-1])
        post_avg_stop = round(current_price - 1.5 * atr, 2) if not pd.isna(atr) else 0.0

        # Next check estimate — based on RSI rate of change toward oversold (<35)
        next_check_days = self._estimate_next_check(df)

        # Fundamentals — screener.in primary, yfinance fallback
        fund = fetch_fundamentals(pos.symbol)

        return AvgCandidate(
            symbol=pos.symbol,
            entry_price=entry_price,
            current_price=current_price,
            down_pct=round(down_pct, 2),
            original_shares=pos.shares,
            entry_date=pos.entry_date,
            signals=signals,
            signals_met=signals_met,
            sizing_recommendation=sizing_recommendation,
            sizing_pct=sizing_pct,
            post_avg_stop=post_avg_stop,
            next_check_days=next_check_days,
            fundamentals_score=fund.score,
            fundamentals_detail=fund.detail,
            fundamentals_source=fund.source,
        )

    def _signal_no_new_lows(self, df: pd.DataFrame) -> AvgSignalDetail:
        """Price not making new lower lows in last 5 candles."""
        lows = df["Low"].iloc[-5:]
        making_new_lows = lows.iloc[-1] < lows.min() * 1.001  # within 0.1% of recent low
        met = not making_new_lows
        return AvgSignalDetail(
            name="Price stabilizing (no new lows)",
            met=met,
            reason="No new lows in last 5 candles" if met else "Still making lower lows"
        )

    def _signal_rsi_turning_up(self, df: pd.DataFrame) -> AvgSignalDetail:
        """RSI was oversold (< 35) and is now turning up."""
        rsi = calculate_rsi(df["Close"], period=14)
        if len(rsi) < 3:
            return AvgSignalDetail(name="RSI oversold & turning up", met=False, reason="Insufficient data")

        current_rsi = float(rsi.iloc[-1])
        prev_rsi = float(rsi.iloc[-3])  # 3 days ago to smooth noise

        was_oversold = prev_rsi < 35
        turning_up = current_rsi > prev_rsi
        met = was_oversold and turning_up

        if met:
            reason = f"RSI was {prev_rsi:.0f} (oversold), now {current_rsi:.0f} (turning up)"
        elif not was_oversold:
            reason = f"RSI {current_rsi:.0f} — not oversold (need < 35)"
        else:
            reason = f"RSI {current_rsi:.0f} still falling"

        return AvgSignalDetail(name="RSI oversold & turning up", met=met, reason=reason)

    def _signal_volume_shrinking(self, df: pd.DataFrame) -> AvgSignalDetail:
        """Volume on red days shrinking vs 10-day avg (selling pressure easing)."""
        avg_vol = float(df["Volume"].iloc[-10:].mean())
        red_days = df[df["Close"] < df["Open"]].iloc[-5:]

        if red_days.empty:
            return AvgSignalDetail(
                name="Selling pressure easing",
                met=True,
                reason="No red days in last 5 candles"
            )

        avg_red_vol = float(red_days["Volume"].mean())
        met = avg_red_vol < avg_vol * 0.8  # red day volume < 80% of avg

        if met:
            ratio = avg_red_vol / avg_vol
            reason = f"Sell volume {ratio:.0%} of avg — easing"
        else:
            ratio = avg_red_vol / avg_vol
            reason = f"Sell volume {ratio:.0%} of avg — still elevated"

        return AvgSignalDetail(name="Selling pressure easing", met=met, reason=reason)

    def _signal_near_support(self, df: pd.DataFrame, current_price: float) -> AvgSignalDetail:
        """Price near swing low support or 200 DMA."""
        support, _ = calculate_support_resistance(df, window=20)
        near_swing = is_near_support(current_price, support, tolerance=0.02)

        # Check 200 DMA if enough data
        near_200dma = False
        if len(df) >= 200:
            sma200 = float(calculate_sma(df["Close"], 200).iloc[-1])
            if not pd.isna(sma200):
                near_200dma = is_near_support(current_price, sma200, tolerance=0.02)

        met = near_swing or near_200dma

        if near_swing:
            reason = f"Near swing low support ₹{support:.0f}"
        elif near_200dma:
            sma200 = float(calculate_sma(df["Close"], 200).iloc[-1])
            reason = f"Near 200 DMA ₹{sma200:.0f}"
        else:
            reason = f"Not near support (swing low ₹{support:.0f})"

        return AvgSignalDetail(name="Near support level", met=met, reason=reason)

    def _signal_bullish_pattern(self, df: pd.DataFrame) -> AvgSignalDetail:
        """Bullish candlestick pattern in last 3 candles."""
        reversal = detect_reversal_signal(df)
        met = reversal["reversal_detected"] and reversal["reversal_type"] == "bullish"
        patterns = reversal.get("signals", [])
        reason = ", ".join(patterns) if patterns else "No bullish pattern detected"
        return AvgSignalDetail(name="Bullish candlestick pattern", met=met, reason=reason)

    def _estimate_next_check(self, df: pd.DataFrame) -> int:
        """Estimate days until RSI conditions may be met, based on RSI rate of change."""
        rsi = calculate_rsi(df["Close"], period=14)
        if len(rsi) < 6:
            return 5  # not enough data, default

        current_rsi = float(rsi.iloc[-1])
        rsi_5d_ago = float(rsi.iloc[-6])

        if pd.isna(current_rsi) or pd.isna(rsi_5d_ago):
            return 5

        daily_rate = (current_rsi - rsi_5d_ago) / 5  # pts per day, negative = falling

        if current_rsi >= 35:
            # Not oversold yet — estimate days to reach 35
            if daily_rate < -0.5:  # falling meaningfully
                days = int((current_rsi - 35) / abs(daily_rate))
                return max(3, min(days, 30))
            elif daily_rate > 0.5:  # rising — moving away from oversold
                return 7
            else:  # flat
                return 7
        else:
            # Already oversold — waiting for it to turn up
            if daily_rate > 0:
                return 2  # already turning, check soon
            else:
                return 3  # still falling, check in a few days

    def _check_nifty_freefall(self) -> bool:
        """Check if Nifty has 3+ consecutive red candles."""
        try:
            import yfinance as yf
            nifty = yf.Ticker("^NSEI")
            hist = nifty.history(period="10d")
            if len(hist) < 3:
                return False
            last_3 = hist["Close"].iloc[-3:]
            opens = hist["Open"].iloc[-3:]
            consecutive_red = all(
                float(last_3.iloc[i]) < float(opens.iloc[i]) for i in range(3)
            )
            return consecutive_red
        except Exception:
            return False
