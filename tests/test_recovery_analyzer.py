"""Unit tests for src/trading/recovery_analyzer.py."""

import pandas as pd
import pytest
from datetime import date, timedelta
from unittest.mock import MagicMock, patch

from src.trading.recovery_analyzer import RecoveryAnalyzer
from tests.test_scoring import make_df


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_analyzer() -> RecoveryAnalyzer:
    return RecoveryAnalyzer()


def _flat_df(price: float = 100.0, n: int = 30) -> pd.DataFrame:
    return make_df([price] * n)


def _assess_with_mocks(
    analyzer: RecoveryAnalyzer,
    score: int,
    fund_score: int | None,
    avg_signals: int = 0,
    peak_return_pct: float = 0.0,
    stock_df: pd.DataFrame | None = None,
    nifty_df: pd.DataFrame | None = None,
) -> "RecoveryAssessment":
    """Call assess() with all external I/O mocked. Controls score + fundamentals."""
    if stock_df is None:
        stock_df = _flat_df(90.0)
    if nifty_df is None:
        nifty_df = _flat_df(100.0)

    breakdown = {
        "fundamentals": 10, "relative_strength": 0, "volume": 0,
        "rsi_divergence": 0, "support_structure": 0, "regime": 0,
        "total": score,
    }
    fund_mock = MagicMock(score=fund_score, detail="PE✓ D/E✓")

    with (
        patch.object(analyzer, "_calculate_recovery_score", return_value=breakdown),
        patch.object(analyzer, "_get_sector_benchmark", return_value=(nifty_df, "Nifty 50")),
        patch("src.trading.recovery_analyzer.fetch_fundamentals", return_value=fund_mock),
        patch("src.trading.recovery_analyzer.check_nifty_freefall", return_value=MagicMock()),
        patch("src.trading.recovery_analyzer.check_avg_signals", return_value=(avg_signals, None)),
        patch("src.trading.recovery_analyzer.calculate_support_resistance", return_value=(85.0, 105.0)),
    ):
        return analyzer.assess(
            symbol="TEST",
            entry_price=100.0,
            current_price=90.0,
            entry_date=date.today() - timedelta(days=5),
            stock_df=stock_df,
            nifty_df=nifty_df,
            peak_return_pct=peak_return_pct,
        )


# ---------------------------------------------------------------------------
# TestVolumePattern — pure method, no mocks needed
# ---------------------------------------------------------------------------

class TestVolumePattern:
    def _make_df_with_volumes(self, vol_profile: list[float], make_red: list[int]) -> pd.DataFrame:
        """Build df where bars in `make_red` are red (close < open)."""
        n = len(vol_profile)
        closes = [100.0] * n
        opens = [99.5] * n  # default: up bars (close > open)
        for i in make_red:
            closes[i] = 98.0   # close below open → red bar
            opens[i] = 100.0
        return make_df(closes, opens=opens, volumes=vol_profile)

    def test_climax_and_easing_gives_20(self):
        """Down bar with 2× avg volume + last 5 reds have low avg → 20."""
        analyzer = _make_analyzer()
        # 25 up bars (vol=1M), 4 low-vol red bars (vol=400K), 1 climax red (vol=2.1M)
        vols = [1_000_000] * 25 + [400_000, 400_000, 400_000, 400_000, 2_100_000]
        red_bars = [25, 26, 27, 28, 29]
        df = self._make_df_with_volumes(vols, red_bars)
        assert analyzer._score_volume_pattern(df) == 20

    def test_easing_only_gives_10(self):
        """No climax, but last red bars have low vol → 10."""
        analyzer = _make_analyzer()
        # 25 up bars (1M), 5 low-vol red bars (600K) — no climax (max=600K < 2×avg)
        vols = [1_000_000] * 25 + [600_000] * 5
        red_bars = [25, 26, 27, 28, 29]
        df = self._make_df_with_volumes(vols, red_bars)
        assert analyzer._score_volume_pattern(df) == 10

    def test_no_signal_gives_0(self):
        """Red bars with avg vol >= 80% of avg → 0."""
        analyzer = _make_analyzer()
        # All red bars at 950K — not easing (950K >= avg*0.8) and no climax
        vols = [1_000_000] * 25 + [950_000] * 5
        red_bars = [25, 26, 27, 28, 29]
        df = self._make_df_with_volumes(vols, red_bars)
        assert analyzer._score_volume_pattern(df) == 0

    def test_too_short_gives_0(self):
        analyzer = _make_analyzer()
        df = _flat_df(n=10)
        assert analyzer._score_volume_pattern(df) == 0


# ---------------------------------------------------------------------------
# TestRsiDivergence — mocks calculate_rsi
# ---------------------------------------------------------------------------

class TestRsiDivergence:
    def _mock_rsi(self, df: pd.DataFrame, values: list[float]) -> pd.Series:
        return pd.Series(values, index=df.index)

    def test_price_lower_low_rsi_higher_low_gives_15(self):
        """Price makes lower low while RSI makes higher low → bullish divergence → 15."""
        analyzer = _make_analyzer()
        closes = [100.0] * 30
        closes[15] = 96.0   # prior price low (in iloc[-20:-10] window)
        closes[24] = 94.0   # recent price low (in iloc[-10:-1] window) — lower
        df = make_df(closes)

        rsi_vals = [50.0] * 30
        rsi_vals[15] = 38.0   # RSI at prior low
        rsi_vals[24] = 42.0   # RSI at recent low — higher RSI despite lower price
        mock_rsi = self._mock_rsi(df, rsi_vals)

        with patch("src.trading.recovery_analyzer.calculate_rsi", return_value=mock_rsi):
            assert analyzer._score_rsi_divergence(df) == 15

    def test_oversold_turning_up_gives_8(self):
        """RSI < 30 and rising → 8. Flat prices ensure divergence path finds no lower-low."""
        analyzer = _make_analyzer()
        df = _flat_df(n=20)  # len must be >= 20; flat closes → no price lower-low → falls to oversold path
        rsi_vals = [50.0] * 20
        rsi_vals[-3] = 24.0
        rsi_vals[-2] = 25.0
        rsi_vals[-1] = 27.0  # < 30 and > rsi[-3]
        mock_rsi = self._mock_rsi(df, rsi_vals)

        with patch("src.trading.recovery_analyzer.calculate_rsi", return_value=mock_rsi):
            assert analyzer._score_rsi_divergence(df) == 8

    def test_rsi_34_turning_gives_5(self):
        """RSI < 35 (but >= 30) and rising → 5."""
        analyzer = _make_analyzer()
        df = _flat_df(n=20)
        rsi_vals = [50.0] * 20
        rsi_vals[-3] = 31.0
        rsi_vals[-2] = 32.0
        rsi_vals[-1] = 33.0  # < 35, > rsi[-3]
        mock_rsi = self._mock_rsi(df, rsi_vals)

        with patch("src.trading.recovery_analyzer.calculate_rsi", return_value=mock_rsi):
            assert analyzer._score_rsi_divergence(df) == 5

    def test_no_divergence_gives_0(self):
        """RSI neutral, no oversold, no divergence → 0."""
        analyzer = _make_analyzer()
        df = _flat_df(n=20)
        mock_rsi = self._mock_rsi(df, [50.0] * 20)

        with patch("src.trading.recovery_analyzer.calculate_rsi", return_value=mock_rsi):
            assert analyzer._score_rsi_divergence(df) == 0

    def test_too_short_gives_0(self):
        analyzer = _make_analyzer()
        df = _flat_df(n=5)
        mock_rsi = self._mock_rsi(df, [50.0] * 5)

        with patch("src.trading.recovery_analyzer.calculate_rsi", return_value=mock_rsi):
            assert analyzer._score_rsi_divergence(df) == 0


# ---------------------------------------------------------------------------
# TestSupportStructure — mocks calculate_support_resistance
# ---------------------------------------------------------------------------

class TestSupportStructure:
    def _df_with_lows(self, prior_min: float, recent_min: float, current: float = 100.0) -> pd.DataFrame:
        """Build 20-bar df with controlled Low values in the two scoring windows.

        _score_support_structure uses:
          prior window  = lows.iloc[-10:-5] = bars[10:15]
          recent window = lows.iloc[-5:]    = bars[15:20]
        """
        n = 20
        closes = [current] * n
        lows = [current * 0.99] * n
        lows[12] = prior_min   # bar 12 is inside bars[10:15] (prior window)
        lows[17] = recent_min  # bar 17 is inside bars[15:20] (recent window)
        return make_df(closes, lows=[min(c * 0.99, l) for c, l in zip(closes, lows)])

    def test_higher_lows_and_near_support_gives_15(self):
        analyzer = _make_analyzer()
        df = self._df_with_lows(prior_min=95.0, recent_min=96.5, current=100.0)
        # near_support: current=100, support=98 → (100-98)/100 = 0.02 < 0.03 ✓
        with patch("src.trading.recovery_analyzer.calculate_support_resistance", return_value=(98.0, 110.0)):
            assert analyzer._score_support_structure(df) == 15

    def test_higher_lows_only_gives_8(self):
        analyzer = _make_analyzer()
        df = self._df_with_lows(prior_min=95.0, recent_min=96.5, current=100.0)
        # far support → not near
        with patch("src.trading.recovery_analyzer.calculate_support_resistance", return_value=(80.0, 110.0)):
            assert analyzer._score_support_structure(df) == 8

    def test_near_support_only_gives_8(self):
        analyzer = _make_analyzer()
        # flat lows → no higher lows (recent == prior)
        df = self._df_with_lows(prior_min=95.0, recent_min=95.0, current=100.0)
        with patch("src.trading.recovery_analyzer.calculate_support_resistance", return_value=(98.5, 110.0)):
            assert analyzer._score_support_structure(df) == 8

    def test_no_signal_gives_0(self):
        analyzer = _make_analyzer()
        # declining lows + far support
        df = self._df_with_lows(prior_min=97.0, recent_min=94.0, current=100.0)
        with patch("src.trading.recovery_analyzer.calculate_support_resistance", return_value=(80.0, 110.0)):
            assert analyzer._score_support_structure(df) == 0

    def test_too_short_gives_0(self):
        analyzer = _make_analyzer()
        df = _flat_df(n=5)
        with patch("src.trading.recovery_analyzer.calculate_support_resistance", return_value=(90.0, 110.0)):
            assert analyzer._score_support_structure(df) == 0


# ---------------------------------------------------------------------------
# TestVerdicts — assess() with _calculate_recovery_score mocked
# ---------------------------------------------------------------------------

class TestVerdicts:
    def test_exit_low_score_weak_fundamentals(self):
        result = _assess_with_mocks(_make_analyzer(), score=30, fund_score=2)
        assert result.recommendation == "EXIT"

    def test_wait_low_score_strong_fundamentals(self):
        result = _assess_with_mocks(_make_analyzer(), score=30, fund_score=4)
        assert result.recommendation == "WAIT"

    def test_wait_low_score_no_fundamentals(self):
        """fund_score=None (unavailable) → fundamentals_weak=False → WAIT."""
        result = _assess_with_mocks(_make_analyzer(), score=30, fund_score=None)
        assert result.recommendation == "WAIT"

    def test_average_high_score_sufficient_signals(self):
        result = _assess_with_mocks(_make_analyzer(), score=65, fund_score=4, avg_signals=3)
        assert result.recommendation == "AVERAGE"

    def test_hold_high_score_insufficient_signals(self):
        """score≥60, strong fundamentals, but avg_signals < 3 → HOLD."""
        result = _assess_with_mocks(_make_analyzer(), score=65, fund_score=4, avg_signals=2)
        assert result.recommendation == "HOLD"

    def test_hold_medium_score(self):
        """score 35-59 → HOLD regardless of fundamentals."""
        result = _assess_with_mocks(_make_analyzer(), score=50, fund_score=4, avg_signals=5)
        assert result.recommendation == "HOLD"

    def test_assessment_fields_populated(self):
        result = _assess_with_mocks(_make_analyzer(), score=50, fund_score=3)
        assert result.symbol == "TEST"
        assert result.recovery_score == 50
        assert result.hard_exit_price > 0
        assert result.action_reason != ""
        assert result.benchmark_name == "Nifty 50"


# ---------------------------------------------------------------------------
# TestPeakOverride — EXIT → WAIT when peak_return_pct >= 3.0
# ---------------------------------------------------------------------------

class TestPeakOverride:
    def test_exit_overridden_to_wait_at_exactly_3pct(self):
        """Boundary: peak=3.0 → override fires."""
        result = _assess_with_mocks(_make_analyzer(), score=30, fund_score=2, peak_return_pct=3.0)
        assert result.recommendation == "WAIT"

    def test_exit_overridden_to_wait_high_peak(self):
        result = _assess_with_mocks(_make_analyzer(), score=30, fund_score=2, peak_return_pct=8.5)
        assert result.recommendation == "WAIT"

    def test_exit_not_overridden_below_threshold(self):
        """peak=2.9 < 3.0 → EXIT stays."""
        result = _assess_with_mocks(_make_analyzer(), score=30, fund_score=2, peak_return_pct=2.9)
        assert result.recommendation == "EXIT"

    def test_non_exit_verdict_unaffected_by_peak(self):
        """HOLD verdict is not touched by peak override."""
        result = _assess_with_mocks(_make_analyzer(), score=50, fund_score=4, peak_return_pct=8.0)
        assert result.recommendation == "HOLD"

    def test_peak_reason_mentions_peak_value(self):
        """Override reason string includes the peak % value."""
        result = _assess_with_mocks(_make_analyzer(), score=30, fund_score=2, peak_return_pct=5.5)
        assert "5.5" in result.action_reason
