"""Position recovery assessment engine.

Evaluates whether a losing position should be held, averaged down, or exited
based on market regime, relative strength, RSI, volume, and support levels.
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
from src.core.models import RecoveryAssessment

logger = logging.getLogger(__name__)


class RecoveryAnalyzer:
    """Assess whether a losing position is likely to recover within a time window."""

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
    ) -> RecoveryAssessment:
        """Run full recovery assessment and return a recommendation.

        Args:
            symbol: Stock ticker (without .NS suffix)
            entry_price: Original buy price
            current_price: Latest market price
            entry_date: Date position was opened
            stock_df: Stock OHLCV history (≥60 rows recommended)
            nifty_df: Nifty 50 OHLCV history (≥60 rows recommended)
            max_holding_days: Maximum days willing to hold (default 30)

        Returns:
            RecoveryAssessment with recommendation, score, and reasoning.
        """
        loss_pct = ((current_price - entry_price) / entry_price) * 100
        days_held = (date.today() - entry_date).days
        days_remaining = max(0, max_holding_days - days_held)

        bear_type = self._classify_bear_type(nifty_df)
        score_breakdown = self._calculate_recovery_score(symbol, stock_df, nifty_df)
        recovery_score = score_breakdown["total"]

        support = self._get_support_level(stock_df)
        rs = calculate_relative_strength(stock_df, nifty_df, period=5)

        distance_to_support = ((current_price - support) / current_price) * 100 if current_price > 0 else 0

        # ---- Decision logic ----
        if bear_type == "sustained":
            recommendation = "EXIT"
            reason = (
                f"Sustained bear market (Nifty well below 200 EMA). "
                f"Recovery unlikely within {days_remaining} days. "
                f"Preserve capital."
            )

        elif bear_type == "news_driven":
            recommendation = "HOLD"
            reason = (
                f"News-driven crash — sharp falls recover fastest. "
                f"RSI factor {score_breakdown.get('rsi', 0)} pts, "
                f"wait for stabilization."
            )

        elif not rs.get("outperforming", True) and rs.get("rs_ratio", 1) < 0.95:
            # Significantly underperforming Nifty
            recommendation = "EXIT"
            diff = rs.get("stock_return_pct", 0) - rs.get("benchmark_return_pct", 0)
            reason = (
                f"Stock underperforming Nifty by {abs(diff):.1f}% "
                f"— stock-specific weakness, not market-driven. "
                f"Do not average."
            )

        elif recovery_score >= 60 and bear_type in ("correction", "mild_dip"):
            if score_breakdown.get("rsi", 0) >= 20 and distance_to_support < 2.0:
                recommendation = "AVERAGE"
                reason = (
                    f"Recovery score {recovery_score}/100. "
                    f"RSI oversold, near support ₹{support:.0f}. "
                    f"Market correction not stock-specific. "
                    f"Averaging recommended at support."
                )
            else:
                recommendation = "HOLD"
                reason = (
                    f"Recovery score {recovery_score}/100. "
                    f"Market-driven selloff, stock inline with Nifty. "
                    f"Hold — recovery likely within {days_remaining} days."
                )

        elif recovery_score >= 40:
            recommendation = "HOLD"
            reason = (
                f"Recovery score {recovery_score}/100 — moderate. "
                f"Hold for now, reassess in 3 days."
            )

        else:
            recommendation = "EXIT"
            reason = (
                f"Recovery score {recovery_score}/100 — low. "
                f"Multiple weak signals. Exit to preserve capital."
            )

        # Hard exit = max(support × 0.99, current × 0.95) — whichever is higher
        hard_exit = max(support * 0.99, current_price * 0.95)

        # Averaging price = at or near support (only when AVERAGE)
        average_price = round(support, 2) if recommendation == "AVERAGE" else None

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
        )

    # ------------------------------------------------------------------
    # Bear-type classification
    # ------------------------------------------------------------------
    def _classify_bear_type(self, nifty_df: pd.DataFrame) -> str:
        """Determine the type of market weakness from Nifty history.

        Returns one of: "news_driven", "sustained", "correction", "mild_dip".
        """
        if nifty_df.empty or len(nifty_df) < 10:
            return "correction"

        close = nifty_df["Close"]
        current = float(close.iloc[-1])

        # 52-week high (or whatever data is available, up to 252 bars)
        lookback = min(252, len(close))
        high_52w = float(close.tail(lookback).max())
        fall_from_peak = ((current - high_52w) / high_52w) * 100

        # Days below 200 EMA (use available data)
        if len(close) >= 200:
            ema200 = close.ewm(span=200, adjust=False).mean()
            check_window = min(60, len(close))
            days_below_200 = int((close.tail(check_window) < ema200.tail(check_window)).sum())
        else:
            days_below_200 = 0

        # Sharp recent fall (news-driven) — 3-day move
        if len(close) >= 4:
            fall_3d = ((current - float(close.iloc[-4])) / float(close.iloc[-4])) * 100
        else:
            fall_3d = 0.0

        # 3 consecutive up days (recovery starting)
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
            if last_3_up:
                return "mild_dip"
            return "correction"
        elif last_3_up:
            return "mild_dip"
        else:
            return "correction"

    # ------------------------------------------------------------------
    # Recovery score (0-100)
    # ------------------------------------------------------------------
    def _calculate_recovery_score(
        self, symbol: str, stock_df: pd.DataFrame, nifty_df: pd.DataFrame
    ) -> dict:
        """Calculate a 0-100 recovery likelihood score with per-factor breakdown.

        Factors (max points):
            regime:            30 pts
            relative_strength: 20 pts
            rsi:               20 pts
            volume:            15 pts
            support:           15 pts
        """
        score = 0
        breakdown: dict[str, int] = {}

        # Factor 1: Market regime (30 pts)
        try:
            regime_result = self._regime_detector.get_regime()
            regime = regime_result.get("regime", "unknown")
        except Exception:
            regime = "unknown"

        if regime == "bull":
            breakdown["regime"] = 30
        elif regime == "sideways":
            breakdown["regime"] = 15
        else:
            breakdown["regime"] = 0
        score += breakdown["regime"]

        # Factor 2: Relative strength vs Nifty (20 pts)
        rs = calculate_relative_strength(stock_df, nifty_df, period=5)
        if rs.get("outperforming", False):
            breakdown["relative_strength"] = 20
        elif rs.get("rs_ratio", 0) >= 0.97:
            breakdown["relative_strength"] = 10
        else:
            breakdown["relative_strength"] = 0
        score += breakdown["relative_strength"]

        # Factor 3: RSI oversold (20 pts)
        if len(stock_df) >= 15:
            rsi_series = calculate_rsi(stock_df["Close"])
            rsi_val = float(rsi_series.iloc[-1])
        else:
            rsi_val = 50.0

        if rsi_val < 30:
            breakdown["rsi"] = 20
        elif rsi_val < 40:
            breakdown["rsi"] = 10
        else:
            breakdown["rsi"] = 0
        score += breakdown["rsi"]

        # Factor 4: Volume on down days (15 pts)
        if len(stock_df) >= 20:
            recent_volume = stock_df["Volume"].tail(5).mean()
            avg_volume = stock_df["Volume"].tail(20).mean()
            volume_ratio = recent_volume / avg_volume if avg_volume > 0 else 1.0
        else:
            volume_ratio = 1.0

        if volume_ratio < 0.7:
            breakdown["volume"] = 15  # Low-volume dip → weak selling
        elif volume_ratio < 1.0:
            breakdown["volume"] = 8
        else:
            breakdown["volume"] = 0  # High-volume selling → bad
        score += breakdown["volume"]

        # Factor 5: Support proximity (15 pts)
        support = self._get_support_level(stock_df)
        current = float(stock_df["Close"].iloc[-1])
        distance_to_support = ((current - support) / current) * 100 if current > 0 else 99

        if distance_to_support < 1.5:
            breakdown["support"] = 15
        elif distance_to_support < 3.0:
            breakdown["support"] = 8
        else:
            breakdown["support"] = 0
        score += breakdown["support"]

        breakdown["total"] = min(score, 100)
        return breakdown

    # ------------------------------------------------------------------
    # Support level helper
    # ------------------------------------------------------------------
    def _get_support_level(self, stock_df: pd.DataFrame) -> float:
        """Find nearest support below current price using existing indicator."""
        if stock_df.empty:
            return 0.0

        current = float(stock_df["Close"].iloc[-1])
        support, _resistance = calculate_support_resistance(stock_df)

        if support < current:
            return float(support)
        # Fallback: 5 % below current price
        return current * 0.95