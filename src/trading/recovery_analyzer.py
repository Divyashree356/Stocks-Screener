"""Position recovery assessment engine.

Research-backed scoring model (6 factors):
  Fundamentals        25pts  — Piotroski-style: D/E, FCF, ROE, margins
  Relative Strength   20pts  — vs sector index (falls back to Nifty 50)
  Volume Pattern      20pts  — climactic selling + declining sell volume
  RSI Divergence      15pts  — price new low + RSI higher low
  Support Structure   15pts  — higher lows + near support
  Market Regime        5pts  — context only, not a gate

Verdict logic (evidence-based):
  EXIT  only when score < 35 AND fundamentals weak (score <= 2)
  WAIT  when score < 35 AND fundamentals intact (score >= 3)
  AVERAGE when score >= 60 AND fundamentals strong (score >= 3)
  HOLD  otherwise
"""

import logging
from datetime import date

import pandas as pd

from src.core.indicators import (
    calculate_relative_strength,
    calculate_rsi,
    calculate_support_resistance,
)
from src.analysis.market_regime import RegimeDetector
from src.analysis.fundamentals_fetcher import fetch_fundamentals
from src.analysis.avg_candidates import check_avg_signals, check_nifty_freefall
from src.core.models import RecoveryAssessment

logger = logging.getLogger(__name__)

_FACTOR_LABELS = {
    "fundamentals":      ("Fundamentals", 25),
    "relative_strength": ("Rel. Strength", 20),
    "volume":            ("Volume",        20),
    "rsi_divergence":    ("RSI Divergence", 15),
    "support_structure": ("Support",        15),
    "regime":            ("Regime",          5),
}


def _score_factors(breakdown: dict) -> str:
    """Return dragging factors (scored 0 or below half max)."""
    zero_factors = []
    weak_factors = []
    for key, (label, max_pts) in _FACTOR_LABELS.items():
        score = breakdown.get(key, 0)
        entry = f"{label} {score}/{max_pts}"
        if score == 0:
            zero_factors.append(entry)
        elif score < max_pts // 2:
            weak_factors.append(entry)
    parts = zero_factors or weak_factors
    return ", ".join(parts) if parts else "no dominant weak factor"


class RecoveryAnalyzer:
    """Assess whether a losing position is likely to recover."""

    def __init__(self) -> None:
        self._regime_detector = RegimeDetector()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def assess(
        self,
        symbol: str,
        entry_price: float,
        current_price: float,
        entry_date: date,
        stock_df: pd.DataFrame,
        nifty_df: pd.DataFrame,
        max_holding_days: int = 30,
        peak_return_pct: float = 0.0,
    ) -> RecoveryAssessment:
        loss_pct = ((current_price - entry_price) / entry_price) * 100
        days_held = (date.today() - entry_date).days
        days_remaining = max(0, max_holding_days - days_held)

        # Bear-type: context only, stays on Nifty 50
        bear_type = self._classify_bear_type(nifty_df)

        # Sector benchmark for RS
        benchmark_df, benchmark_name = self._get_sector_benchmark(symbol, nifty_df)

        # Fundamentals
        fund = fetch_fundamentals(symbol)
        fundamentals_score = fund.score  # 0-5 or None

        # Score
        score_breakdown = self._calculate_recovery_score(
            symbol, stock_df, benchmark_df, fundamentals_score
        )
        recovery_score = score_breakdown["total"]

        # Support / hard exit
        support = self._get_support_level(stock_df)
        hard_exit = max(support * 0.99, current_price * 0.95)

        # RS context for reason strings
        stock_ret = loss_pct
        benchmark_ret = self._benchmark_return_since(benchmark_df, entry_date)
        rs_diff = stock_ret - benchmark_ret

        # ── Verdict logic ──────────────────────────────────────────
        fundamentals_weak   = fundamentals_score is not None and fundamentals_score <= 2
        fundamentals_strong = fundamentals_score is not None and fundamentals_score >= 3

        if recovery_score < 35:
            if fundamentals_weak:
                recommendation = "EXIT"
                reason = (
                    f"Score {recovery_score}/100 — weak technicals AND weak fundamentals "
                    f"({fund.detail}). Dragging: {_score_factors(score_breakdown)}."
                )
            else:
                recommendation = "WAIT"
                fund_note = f"Fundamentals intact ({fund.score}/5 — {fund.detail})." if fundamentals_strong else "Fundamentals data unavailable."
                reason = (
                    f"Score {recovery_score}/100 — weak technicals but {fund_note} "
                    f"Dragging: {_score_factors(score_breakdown)}. Wait for technical improvement."
                )

        elif recovery_score >= 60 and fundamentals_strong:
            # Use same 6-signal gate as avg-candidates — single source of truth
            nifty_ff = check_nifty_freefall()
            avg_signals_met, _ = check_avg_signals(stock_df, nifty_ff)

            if avg_signals_met >= 3:
                recommendation = "AVERAGE"
                near_support = support > 0
                average_price = round(support, 2) if near_support else None
                reason = (
                    f"Score {recovery_score}/100 — strong recovery setup ({avg_signals_met}/6 reversal signals). "
                    f"Fundamentals solid ({fund.score}/5). "
                    f"Stock {stock_ret:+.1f}% vs {benchmark_name} {benchmark_ret:+.1f}%."
                )
                return RecoveryAssessment(
                    symbol=symbol,
                    current_loss_pct=round(loss_pct, 2),
                    bear_type=bear_type,
                    recovery_score=recovery_score,
                    recommendation=recommendation,
                    action_reason=reason,
                    hard_exit_price=round(hard_exit, 2),
                    average_price=average_price,
                    days_remaining=days_remaining,
                    score_breakdown=score_breakdown,
                    fundamentals_score=fundamentals_score,
                    fundamentals_detail=fund.detail,
                    benchmark_name=benchmark_name,
                )
            else:
                recommendation = "HOLD"
                reason = (
                    f"Score {recovery_score}/100 — recovery score strong but reversal signals not confirmed "
                    f"({avg_signals_met}/6, need 3). Run `btst avg-candidates` to track. "
                    f"Fundamentals solid ({fund.score}/5)."
                )

        else:
            recommendation = "HOLD"
            weak = _score_factors(score_breakdown)
            reason = (
                f"Score {recovery_score}/100. "
                f"Stock {stock_ret:+.1f}% vs {benchmark_name} {benchmark_ret:+.1f}%. "
                f"Weak: {weak}. Reassess in 3 days."
            )

        # Peak override: position that ran +3%+ is a pullback, not a dead thesis
        if recommendation == "EXIT" and peak_return_pct >= 3.0:
            recommendation = "WAIT"
            reason = (
                f"Peak was +{peak_return_pct:.1f}% — thesis showed strength before reversal. "
                f"Downgraded from EXIT to WAIT. {reason}"
            )

        return RecoveryAssessment(
            symbol=symbol,
            current_loss_pct=round(loss_pct, 2),
            bear_type=bear_type,
            recovery_score=recovery_score,
            recommendation=recommendation,
            action_reason=reason,
            hard_exit_price=round(hard_exit, 2),
            average_price=None,
            days_remaining=days_remaining,
            score_breakdown=score_breakdown,
            fundamentals_score=fundamentals_score,
            fundamentals_detail=fund.detail,
            benchmark_name=benchmark_name,
        )

    # ------------------------------------------------------------------
    # Scoring
    # ------------------------------------------------------------------
    def _calculate_recovery_score(
        self,
        symbol: str,
        stock_df: pd.DataFrame,
        benchmark_df: pd.DataFrame,
        fundamentals_score,
    ) -> dict:
        score = 0
        breakdown: dict[str, int] = {}

        # Factor 1: Fundamentals (25pts) — 0-5 mapped to 0-25
        if fundamentals_score is not None:
            f_pts = fundamentals_score * 5
        else:
            f_pts = 10  # neutral when unavailable
        breakdown["fundamentals"] = f_pts
        score += f_pts

        # Factor 2: Relative strength vs benchmark (20pts)
        rs = calculate_relative_strength(stock_df, benchmark_df, period=5)
        if rs.get("outperforming", False):
            breakdown["relative_strength"] = 20
        elif rs.get("rs_ratio", 0) >= 0.97:
            breakdown["relative_strength"] = 10
        else:
            breakdown["relative_strength"] = 0
        score += breakdown["relative_strength"]

        # Factor 3: Volume pattern — climax + declining sell volume (20pts)
        breakdown["volume"] = self._score_volume_pattern(stock_df)
        score += breakdown["volume"]

        # Factor 4: RSI divergence (15pts)
        breakdown["rsi_divergence"] = self._score_rsi_divergence(stock_df)
        score += breakdown["rsi_divergence"]

        # Factor 5: Support structure + higher lows (15pts)
        breakdown["support_structure"] = self._score_support_structure(stock_df)
        score += breakdown["support_structure"]

        # Factor 6: Market regime (5pts — context only)
        try:
            regime_result = self._regime_detector.get_regime()
            regime = regime_result.get("regime", "unknown")
        except Exception:
            regime = "unknown"
        if regime == "bull":
            breakdown["regime"] = 5
        elif regime == "sideways":
            breakdown["regime"] = 3
        else:
            breakdown["regime"] = 0
        score += breakdown["regime"]

        breakdown["total"] = min(score, 100)
        return breakdown

    def _score_volume_pattern(self, df: pd.DataFrame) -> int:
        """Volume climax (2-3× avg on down day) + declining sell volume → 20pts."""
        if len(df) < 15:
            return 0

        avg_vol = float(df["Volume"].iloc[-20:].mean()) if len(df) >= 20 else float(df["Volume"].mean())

        # Check for climactic selling: any down day in last 10 with volume >= 2× avg
        recent = df.iloc[-10:]
        down_days = recent[recent["Close"] < recent["Open"]]
        climax = (
            not down_days.empty
            and float(down_days["Volume"].max()) >= avg_vol * 2.0
        )

        # Declining sell volume: red day volume in last 5d < 80% of 10d avg
        red_5d = df[df["Close"] < df["Open"]].iloc[-5:]
        if red_5d.empty:
            sell_easing = True
        else:
            sell_easing = float(red_5d["Volume"].mean()) < avg_vol * 0.8

        if climax and sell_easing:
            return 20
        elif sell_easing:
            return 10
        else:
            return 0

    def _score_rsi_divergence(self, df: pd.DataFrame) -> int:
        """Bullish RSI divergence: price new low + RSI higher low → 15pts.
        Fallback: RSI oversold (<30) and turning up → 8pts."""
        if len(df) < 20:
            return 0

        rsi = calculate_rsi(df["Close"], period=14)
        if len(rsi) < 10:
            return 0

        current_rsi = float(rsi.iloc[-1]) if not pd.isna(rsi.iloc[-1]) else 50.0

        # Check divergence: compare last 2 price lows vs RSI at those points
        # Use 5-day windows to find local lows
        prices = df["Close"]
        if len(prices) >= 20 and len(rsi) >= 20:
            # Recent low (last 5 candles)
            recent_low_idx = prices.iloc[-10:-1].idxmin()
            prior_low_idx  = prices.iloc[-20:-10].idxmin()

            recent_price_low = float(prices.loc[recent_low_idx])
            prior_price_low  = float(prices.loc[prior_low_idx])

            # RSI at those same points
            try:
                recent_rsi_at_low = float(rsi.loc[recent_low_idx])
                prior_rsi_at_low  = float(rsi.loc[prior_low_idx])

                if (not pd.isna(recent_rsi_at_low) and not pd.isna(prior_rsi_at_low)
                        and recent_price_low < prior_price_low   # price: lower low
                        and recent_rsi_at_low > prior_rsi_at_low):  # RSI: higher low
                    return 15
            except (KeyError, TypeError):
                pass

        # Fallback: raw RSI oversold and turning up
        if len(rsi) >= 3:
            prev_rsi = float(rsi.iloc[-3]) if not pd.isna(rsi.iloc[-3]) else 50.0
            if current_rsi < 30 and current_rsi > prev_rsi:
                return 8
            elif current_rsi < 35 and current_rsi > prev_rsi:
                return 5

        return 0

    def _score_support_structure(self, df: pd.DataFrame) -> int:
        """Higher lows + near support → 15pts. Either alone → 8pts."""
        if len(df) < 15:
            return 0

        current_price = float(df["Close"].dropna().iloc[-1])
        support, _ = calculate_support_resistance(df)

        near_support = (
            support > 0
            and current_price > 0
            and ((current_price - support) / current_price) < 0.03
        )

        # Higher lows: last 2 swing lows are ascending
        lows = df["Low"]
        higher_lows = False
        if len(lows) >= 10:
            recent_low  = float(lows.iloc[-5:].min())
            prior_low   = float(lows.iloc[-10:-5].min())
            higher_lows = recent_low > prior_low * 1.001

        if higher_lows and near_support:
            return 15
        elif higher_lows or near_support:
            return 8
        return 0

    # ------------------------------------------------------------------
    # Bear-type classification (Nifty 50 only — context, not verdict gate)
    # ------------------------------------------------------------------
    def _classify_bear_type(self, nifty_df: pd.DataFrame) -> str:
        if nifty_df.empty or len(nifty_df) < 10:
            return "correction"

        close = nifty_df["Close"]
        current = float(close.iloc[-1])

        lookback = min(252, len(close))
        high_52w = float(close.tail(lookback).max())
        fall_from_peak = ((current - high_52w) / high_52w) * 100

        if len(close) >= 200:
            ema200 = close.ewm(span=200, adjust=False).mean()
            check_window = min(60, len(close))
            days_below_200 = int((close.tail(check_window) < ema200.tail(check_window)).sum())
        else:
            days_below_200 = 0

        if len(close) >= 4:
            fall_3d = ((current - float(close.iloc[-4])) / float(close.iloc[-4])) * 100
        else:
            fall_3d = 0.0

        if len(close) >= 4:
            last_3_up = all(
                float(close.iloc[-i]) > float(close.iloc[-i - 1]) for i in range(1, 4)
            )
        else:
            last_3_up = False

        if fall_3d < -3.0 and days_below_200 < 5:
            return "news_driven"
        elif fall_from_peak < -20 and days_below_200 > 40:
            return "sustained"
        elif fall_from_peak > -10 and days_below_200 < 30:
            return "mild_dip" if last_3_up else "correction"
        elif last_3_up:
            return "mild_dip"
        else:
            return "correction"

    # ------------------------------------------------------------------
    # Sector benchmark for RS
    # ------------------------------------------------------------------
    def _get_sector_benchmark(
        self, symbol: str, nifty_df: pd.DataFrame
    ) -> tuple[pd.DataFrame, str]:
        """Return (benchmark_df, benchmark_name). Falls back to Nifty 50."""
        try:
            import yfinance as yf
            from src.market.sector_strength import SECTOR_INDEX_MAP, INDUSTRY_INDEX_MAP

            info = yf.Ticker(f"{symbol}.NS").info
            industry = info.get("industry")
            sector = info.get("sector")

            # Industry takes priority (more specific); None means "no NSE index"
            if industry and industry in INDUSTRY_INDEX_MAP:
                ticker = INDUSTRY_INDEX_MAP[industry]
            else:
                ticker = SECTOR_INDEX_MAP.get(sector) if sector else None

            if not ticker:
                return nifty_df, "Nifty 50"

            df = yf.Ticker(ticker).history(period="6mo", auto_adjust=True, actions=False)
            if df is None or df.empty or len(df) < 10:
                return nifty_df, "Nifty 50"

            name = (
                ticker.replace("^", "")
                .replace("CNXIT", "Nifty IT")
                .replace("NSEBANK", "Nifty Bank")
                .replace("CNXPHARMA", "Nifty Pharma")
                .replace("CNXAUTO", "Nifty Auto")
                .replace("CNXFMCG", "Nifty FMCG")
                .replace("CNXMETAL", "Nifty Metal")
                .replace("CNXENERGY", "Nifty Energy")
                .replace("CNXREALTY", "Nifty Realty")
                .replace("CNXMEDIA", "Nifty Media")
                .replace("CNXINFRA", "Nifty Infra")
            )
            return df, name
        except Exception:
            return nifty_df, "Nifty 50"

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _benchmark_return_since(self, benchmark_df: pd.DataFrame, entry_date: date) -> float:
        """Benchmark return % from entry_date to today."""
        if benchmark_df.empty:
            return 0.0
        try:
            date_index = benchmark_df.index.normalize().date
            entry_positions = [i for i, d in enumerate(date_index) if d >= entry_date]
            if not entry_positions:
                return 0.0
            idx = entry_positions[0]
            bench_at_entry = float(benchmark_df["Close"].iloc[idx])
            bench_now = float(benchmark_df["Close"].dropna().iloc[-1])
            if bench_at_entry <= 0:
                return 0.0
            return (bench_now - bench_at_entry) / bench_at_entry * 100
        except Exception:
            return 0.0

    def _get_support_level(self, stock_df: pd.DataFrame) -> float:
        if stock_df.empty:
            return 0.0
        current = float(stock_df["Close"].dropna().iloc[-1])
        support, _ = calculate_support_resistance(stock_df)
        if support < current:
            return float(support)
        return current * 0.95
