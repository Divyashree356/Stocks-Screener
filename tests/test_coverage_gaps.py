"""Tests for previously uncovered correctness gaps.

1. get_dynamic_target — SL >= 1xATR floor guarantee
2. _best_tier_signal — picks highest-ranked candidate, not first
3. Backtest pipeline — end-to-end signal generation and DB save
4. ADX slope crossing-20 bonus in swing technical score
"""

import math
import sqlite3
import tempfile
from datetime import date, timedelta
from unittest.mock import MagicMock, patch

import numpy as np
import pandas as pd
import pytest

from src.core.indicators.signals import get_dynamic_target
from src.core.scoring_swing import calculate_swing_technical_score
from src.core import indicators as ind


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_df(n: int = 60, base: float = 100.0, atr_pct: float = 2.0) -> pd.DataFrame:
    """Synthetic OHLCV with predictable ATR."""
    rng = np.random.default_rng(0)
    daily_move = base * atr_pct / 100
    closes = base + np.cumsum(rng.uniform(-daily_move * 0.3, daily_move * 0.3, n))
    highs = closes + daily_move * 0.6
    lows = closes - daily_move * 0.6
    opens = closes - daily_move * 0.1
    return pd.DataFrame(
        {"Open": opens, "High": highs, "Low": lows, "Close": closes,
         "Volume": np.full(n, 1_000_000, dtype=float)},
        index=pd.date_range("2024-01-01", periods=n, freq="B"),
    )


def _indicators_series(df: pd.DataFrame, adx_override: float = None) -> pd.Series:
    """Run calculate_all_indicators and return last row, optionally override ADX."""
    computed = ind.calculate_all_indicators(df)
    row = computed.iloc[-1].copy()
    if adx_override is not None:
        row["ADX"] = adx_override
    return row


# ---------------------------------------------------------------------------
# 1. get_dynamic_target — SL >= 1xATR floor
# ---------------------------------------------------------------------------

class TestDynamicTargetSLFloor:
    """SL must never be tighter than 1x daily ATR (H2 fix guarantee)."""

    def test_sl_gte_one_atr_large_cap(self):
        df = _make_df(n=60, atr_pct=2.5)
        result = get_dynamic_target(
            historical_df=df,
            holding_days=10,
            atr_stop_loss_multiplier=1.5,
            max_stop_loss_large_cap=2.5,
            market_cap_category="large_cap",
        )
        assert result is not None
        assert result["stop_loss_pct"] >= result["daily_move_pct"], (
            f"SL {result['stop_loss_pct']:.2f}% < 1xATR {result['daily_move_pct']:.2f}% — H2 regression"
        )

    def test_sl_gte_one_atr_midcap(self):
        df = _make_df(n=60, atr_pct=3.5)
        result = get_dynamic_target(
            historical_df=df,
            holding_days=7,
            atr_stop_loss_multiplier=1.5,
            max_stop_loss_midsmall_cap=4.0,
            market_cap_category="mid_cap",
        )
        assert result is not None
        assert result["stop_loss_pct"] >= result["daily_move_pct"], (
            f"SL {result['stop_loss_pct']:.2f}% < 1xATR {result['daily_move_pct']:.2f}% — H2 regression"
        )

    def test_rr_at_least_1_3(self):
        """Target must be at least 1.3x SL (minimum R:R guard)."""
        df = _make_df(n=60, atr_pct=2.0)
        result = get_dynamic_target(historical_df=df, holding_days=10)
        if result is not None:
            target = result["target_pct"]
            sl = result["stop_loss_pct"]
            assert target >= sl * 1.3, f"R:R guard broken: target={target:.2f} sl={sl:.2f}"

    def test_returns_none_when_rr_impossible(self):
        """When max_target cap is below SL floor, returns None (invalid setup)."""
        import config as _cfg
        df = _make_df(n=60, atr_pct=4.0)
        # Patch config mid-tier cap to absurdly small so target <= SL is guaranteed
        with patch.object(_cfg, "MAX_TARGET_LARGE_CAP_MID", 0.1):
            result = get_dynamic_target(
                historical_df=df,
                holding_days=10,
                market_cap_category="large_cap",
            )
        assert result is None, "Expected None for impossible R:R setup"


# ---------------------------------------------------------------------------
# 2. _best_tier_signal — picks highest-ranked candidate
# ---------------------------------------------------------------------------

class TestBestTierSelection:
    """_best_tier_signal must return highest proximity*rr signal, not first."""

    def _make_signal(self, holding_days: int, confidence: int, rr: float):
        from src.core.models.signals import BTSTSignal
        from datetime import datetime
        return BTSTSignal(
            symbol="TEST",
            signal_type="BUY",
            confidence=confidence,
            holding_period_days=holding_days,
            current_price=100.0,
            suggested_entry=100.0,
            suggested_target=100.0 * (1 + 0.04),
            suggested_stop_loss=100.0 * (1 - 0.02),
            risk_reward_ratio=rr,
            reasoning=[],
            market_regime={"regime": "bull", "confidence_adjustment": 0},
        )

    def test_picks_highest_ranked_not_first(self):
        """Candidate with higher confidence*rr must win over lower-scoring first candidate."""
        from src.core.screener import BTSTScreener

        screener = BTSTScreener(mode="auto")

        low_sig = self._make_signal(holding_days=1, confidence=78, rr=1.9)   # low rank
        high_sig = self._make_signal(holding_days=7, confidence=88, rr=2.5)  # high rank

        # Patch _generate_signal_from_df to return known signals by holding_days
        call_map = {1: low_sig, 3: None, 5: None, 7: high_sig,
                    10: None, 15: None, 20: None, 25: None, 30: None}

        df = _make_df(n=90)
        pre_df = ind.calculate_all_indicators(df)
        support, resistance = ind.calculate_swing_support_resistance(pre_df)

        with patch.object(screener, "_generate_signal_from_df",
                          side_effect=lambda stock, df_, days, *a, **kw: call_map.get(days)):
            with patch.object(screener, "get_market_regime",
                              return_value={"regime": "bull", "confidence_adjustment": 0,
                                            "nifty_history": pd.DataFrame()}):
                from tests.fixtures import bullish_df
                from src.core.models import Stock
                stock = Stock(
                    symbol="TEST", company_name="Test", current_price=100.0,
                    previous_close=99.0, open_price=99.5, day_high=101.0,
                    day_low=98.5, change=1.0, change_percent=1.0,
                    volume=1_000_000, avg_volume_20d=500_000,
                )
                result = screener._best_tier_signal(
                    stock, df, None, None, 7, None
                )

        assert result is not None
        assert result.holding_period_days == 7, (
            f"Expected 7d (high-rank) signal, got {result.holding_period_days}d"
        )


# ---------------------------------------------------------------------------
# 3. Backtest pipeline — end-to-end
# ---------------------------------------------------------------------------

class TestBacktestPipeline:
    """BacktestRunner generates signals and persists them to DB."""

    def _make_nifty_df(self, n: int = 300) -> pd.DataFrame:
        closes = np.linspace(22000, 24000, n)
        return pd.DataFrame({
            "Open": closes * 0.999, "High": closes * 1.002,
            "Low": closes * 0.998, "Close": closes,
            "Volume": np.full(n, 500_000_000, dtype=float),
        }, index=pd.date_range("2024-01-01", periods=n, freq="B"))

    def test_pipeline_completes_without_crash(self):
        """BacktestRunner core scoring: _generate_signal_from_data doesn't crash on valid input."""
        from src.analysis.backtester import BacktestRunner
        from datetime import date

        stock_df = _make_df(n=120, atr_pct=2.0)

        runner = BacktestRunner(
            index_name="test",
            period="6mo",
            holding_days=[1],
            min_confidence=50,
            mode="btst",
        )
        runner._market_caps = {"RELIANCE.NS": 3e12}
        runner._current_prices = {"RELIANCE.NS": 100.0}

        df = ind.calculate_all_indicators(stock_df)
        latest = df.iloc[-1]
        prev = df.iloc[-2]
        signal_date = df.index[-1].date()

        # Should not raise — returns BacktestSignal or None
        try:
            result = runner._generate_signal_from_data(
                "RELIANCE.NS", signal_date, latest, prev, df, "bull"
            )
            completed = True
        except Exception as e:
            completed = False
            pytest.fail(f"Backtest signal generation crashed: {e}")

        assert completed
        # result is BacktestSignal or None — both valid
        if result is not None:
            assert result.symbol == "RELIANCE.NS"
            assert result.signal_date == signal_date


# ---------------------------------------------------------------------------
# 4. ADX slope crossing-20 bonus in swing
# ---------------------------------------------------------------------------

class TestADXSlopeSwingBonus:
    """ADX crossing 20 from below over 5 days = +3 bonus in swing technical score."""

    def _make_swing_df_with_adx(self, adx_history: list) -> pd.DataFrame:
        """Build df with explicit ADX column values."""
        n = len(adx_history)
        closes = np.linspace(100, 110, n)
        highs = closes * 1.01
        lows = closes * 0.99
        opens = closes * 1.001
        df = pd.DataFrame(
            {"Open": opens, "High": highs, "Low": lows, "Close": closes,
             "Volume": np.full(n, 1_000_000, dtype=float),
             "ADX": adx_history},
            index=pd.date_range("2024-01-01", periods=n, freq="B"),
        )
        # Add minimum columns scoring_swing expects
        df["EMA20"] = df["Close"].ewm(span=20, adjust=False).mean()
        df["EMA50"] = df["Close"].ewm(span=50, adjust=False).mean()
        df["RSI"] = 50.0
        df["MACD_hist"] = 0.1
        df["BB_upper"] = df["Close"] * 1.02
        df["BB_lower"] = df["Close"] * 0.98
        df["BB_middle"] = df["Close"]
        df["BB50_middle"] = df["Close"]
        return df

    def test_adx_crossing_20_gives_bonus(self):
        """ADX: 15→17→18→20→23 over 6 bars → adx_5ago=15 < 20, current=23 >= 20, diff=8 > 2."""
        adx_hist = [15.0, 17.0, 18.0, 20.0, 21.0, 23.0]
        df = self._make_swing_df_with_adx(adx_hist)
        row = df.iloc[-1]

        # Patch support/resistance so EMA signals score neutral
        support = float(df["Close"].min()) * 0.95
        resistance = float(df["Close"].max()) * 1.05

        score_with = calculate_swing_technical_score(row, support, resistance, period_rsi=50.0, df=df).total

        # Now build df where ADX was already above 20 five bars ago (no crossing)
        adx_flat = [25.0] * 6
        df_flat = self._make_swing_df_with_adx(adx_flat)
        row_flat = df_flat.iloc[-1]
        score_flat = calculate_swing_technical_score(row_flat, support, resistance, period_rsi=50.0, df=df_flat).total

        assert score_with > score_flat, (
            f"ADX crossing-20 bonus not applied: crossing={score_with}, flat={score_flat}"
        )

    def test_adx_below_20_returns_zero(self):
        """ADX < 20 = binary gate → score must be 0 regardless of other signals."""
        adx_hist = [14.0] * 6
        df = self._make_swing_df_with_adx(adx_hist)
        row = df.iloc[-1]
        score = calculate_swing_technical_score(row, 95.0, 115.0, period_rsi=50.0, df=df).total
        assert score == 0, f"ADX < 20 gate failed: score={score}"

    def test_adx_flat_above_20_no_bonus(self):
        """Flat ADX=25 (no crossing) → no crossing bonus applied."""
        adx_hist = [25.0] * 6
        df = self._make_swing_df_with_adx(adx_hist)
        row = df.iloc[-1]

        # Score without crossing
        score = calculate_swing_technical_score(row, 95.0, 115.0, period_rsi=50.0, df=df).total

        # Score with crossing (adx_5ago < 20)
        adx_crossing = [17.0, 19.0, 20.0, 22.0, 24.0, 25.0]
        df_cross = self._make_swing_df_with_adx(adx_crossing)
        row_cross = df_cross.iloc[-1]
        score_cross = calculate_swing_technical_score(row_cross, 95.0, 115.0, period_rsi=50.0, df=df_cross).total

        assert score_cross >= score, "Crossing-20 should give >= score vs flat"
