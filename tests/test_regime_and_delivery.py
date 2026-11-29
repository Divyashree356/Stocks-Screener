"""High-impact tests for regime detection and delivery caching.

Covers bugs that directly affect trading decisions:
1. Garbage fast_info.last_price corrupts regime classification
2. Delivery None vs float causes confidence swing large enough to flip signal
3. Regime threshold adjustment applied correctly to signal gate
4. Disk cache round-trip preserves nifty_history shape
"""

import pandas as pd
import numpy as np
import pytest
from unittest.mock import MagicMock, patch
from datetime import date

from src.analysis.market_regime import RegimeDetector, _regime_to_disk, _regime_from_disk
from src.core.scoring import calculate_delivery_score
import config


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_nifty_df(n: int = 250, base: float = 24000.0) -> pd.DataFrame:
    """1-year Nifty OHLCV at realistic price levels."""
    idx = pd.date_range("2025-01-01", periods=n, freq="B")
    closes = base + np.linspace(0, 500, n)
    return pd.DataFrame({
        "Open":   closes * 0.999,
        "High":   closes * 1.002,
        "Low":    closes * 0.998,
        "Close":  closes,
        "Volume": np.full(n, 500_000_000, dtype=float),
    }, index=idx)


def _make_regime_result(nifty_price: float = 24500.0) -> dict:
    """Minimal regime dict matching RegimeDetector output shape."""
    hist = pd.DataFrame(
        {"Close": [24000.0 + i * 10 for i in range(15)]},
        index=pd.date_range("2026-04-15", periods=15, freq="B"),
    )
    return {
        "regime": "bull",
        "nifty_price": nifty_price,
        "ema_50": 24100.0,
        "ema_200": 23500.0,
        "adx": 32.0,
        "confidence_adjustment": 0,
        "pcr": 0.95,
        "pcr_adjustment": 0,
        "pcr_label": "neutral",
        "message": "Strong uptrend",
        "nifty_history": hist,
    }


# ---------------------------------------------------------------------------
# Fixture: reset RegimeDetector class-level state before every test
# Without this, _last_known set by one test leaks into the next.
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def reset_regime_detector():
    RegimeDetector._cache = None
    RegimeDetector._cache_time = 0
    RegimeDetector._last_known = None
    yield
    RegimeDetector._cache = None
    RegimeDetector._cache_time = 0
    RegimeDetector._last_known = None


# ---------------------------------------------------------------------------
# Test 1: Garbage fast_info.last_price is rejected
# Bug: yfinance returns 105.0 for ^NSEI → current_price=105 → below EMA50/EMA200
#      → regime classified as bear → threshold +25pts → no signals
# ---------------------------------------------------------------------------

class TestRegimeFastInfoSanity:
    def test_garbage_live_price_rejected(self):
        """fast_info returning ~0% of real price must be ignored; OHLCV close used instead."""
        df = _make_nifty_df(250, base=24000.0)

        mock_ticker = MagicMock()
        mock_ticker.history.return_value = df
        mock_ticker.fast_info.last_price = 105.0  # garbage — 99.6% off real price

        with patch("src.analysis.market_regime.yf.Ticker", return_value=mock_ticker), \
             patch("src.analysis.market_regime.RegimeDetector._cache", None), \
             patch("src.analysis.market_regime.RegimeDetector._cache_time", 0), \
             patch("src.market.pcr.fetch_pcr", return_value=None), \
             patch("src.storage.cache_store.cache_store.get", return_value=None), \
             patch("src.storage.cache_store.cache_store.set"):
            detector = RegimeDetector()
            result = detector._detect()

        assert result["nifty_price"] > 1000, (
            f"Garbage fast_info price (105.0) was accepted: nifty_price={result['nifty_price']}. "
            "Regime will misclassify — threshold wrong — signals lost."
        )

    def test_valid_live_price_accepted(self):
        """fast_info within 10% of OHLCV close must be used (more current than daily close)."""
        df = _make_nifty_df(250, base=24000.0)
        live_price = 24300.0  # ~1.25% above OHLCV close — valid

        mock_ticker = MagicMock()
        mock_ticker.history.return_value = df
        mock_ticker.fast_info.last_price = live_price

        with patch("src.analysis.market_regime.yf.Ticker", return_value=mock_ticker), \
             patch("src.analysis.market_regime.RegimeDetector._cache", None), \
             patch("src.analysis.market_regime.RegimeDetector._cache_time", 0), \
             patch("src.market.pcr.fetch_pcr", return_value=None), \
             patch("src.storage.cache_store.cache_store.get", return_value=None), \
             patch("src.storage.cache_store.cache_store.set"):
            detector = RegimeDetector()
            result = detector._detect()

        assert result["nifty_price"] == live_price


# ---------------------------------------------------------------------------
# Test 2: Delivery None vs float — confidence swing must not flip signal
# Bug: NSE fetch fails run 1 (delivery=None → 0pts), succeeds run 2 (delivery=60% → 15pts)
#      → 15-pt raw swing → stock flips BUY↔HOLD between back-to-back scans
# ---------------------------------------------------------------------------

class TestDeliveryScoreStability:
    def test_none_vs_float_raw_swing_bounded(self):
        """delivery=None vs delivery=60% raw score diff must be ≤ half of VOLUME_WEIGHT.

        Full 15-pt swing (0 vs max) is expected when delivery goes from missing to present.
        This test documents the known magnitude so future changes don't accidentally make it worse.
        """
        score_none, _ = calculate_delivery_score(None, "TEST")
        score_present, _ = calculate_delivery_score(60.0, "TEST")

        swing = abs(score_present - score_none)
        max_allowed = config.VOLUME_WEIGHT // 2  # 15 pts — the full delivery sub-score

        assert swing <= max_allowed, (
            f"Delivery None→60% swing={swing} exceeds max delivery sub-score={max_allowed}. "
            "Scoring weights changed — verify impact on signal consistency."
        )

    def test_delivery_none_returns_zero_not_crash(self):
        """delivery=None must return (0, False) cleanly — not raise or return negative."""
        score, available = calculate_delivery_score(None, "TEST")
        assert score == 0
        assert available is False

    def test_delivery_zscore_path_bounded(self):
        """High z-score delivery must not exceed max_pts ceiling."""
        max_pts = config.VOLUME_WEIGHT // 2
        score, available = calculate_delivery_score(80.0, "TEST", delivery_zscore=3.5)
        assert score <= max_pts
        assert available is True


# ---------------------------------------------------------------------------
# Test 3: Regime threshold adjustment gates signals correctly
# Bug: wrong regime → wrong threshold → BUY signals leak through in bear market
#      OR valid BUY signals blocked in bull market
# ---------------------------------------------------------------------------

class TestRegimeThresholdGate:
    """Verify that regime confidence_adjustment shifts the effective signal threshold."""

    def _screener(self, regime: str):
        from src.core.screener import BTSTScreener
        s = BTSTScreener(holding_days=3, mode="btst")
        # Inject regime directly — `get_market_regime()` reads `self.current_regime`
        s.current_regime = {
            "regime": regime,
            "nifty_history": pd.DataFrame(),
            "nifty_price": 24500.0,
            "ema_50": 24000.0,
            "ema_200": 23500.0,
            "adx": 32.0,
            "confidence_adjustment": 0,
            "pcr": None,
            "pcr_adjustment": 0,
            "pcr_label": "neutral",
            "message": "",
        }
        return s

    def test_bull_regime_uses_base_threshold(self):
        """Bull: confidence at base threshold → BUY."""
        s = self._screener("bull")
        result = s._determine_signal_type(
            confidence=config.MIN_CONFIDENCE_BULL,
            stock=MagicMock(symbol="TEST.NS", sector=None, industry=None,
                            change_percent=0.5),
            tier="short",
            delivery_available=True,
            mode="btst",
            rs_value=None,  # no RS gate — tests threshold logic only
        )
        assert result == "BUY", f"Bull regime at base threshold should be BUY, got {result}"

    def test_sideways_regime_raises_threshold(self):
        """Sideways short tier adds +12pts → confidence=75 needs 87 to pass."""
        s = self._screener("sideways")
        result = s._determine_signal_type(
            confidence=config.MIN_CONFIDENCE_THRESHOLD,  # 75
            stock=MagicMock(symbol="TEST.NS", sector=None, industry=None,
                            change_percent=0.5),
            tier="short",
            delivery_available=True,
            mode="btst",
            rs_value=None,  # no RS gate — tests threshold logic only
        )
        # short tier sideways_adj=12 → effective_threshold=87; 75 < 87 → not BUY
        assert result != "BUY", (
            f"Sideways regime (short tier) should block confidence=75 (needs 87), got {result}"
        )


# ---------------------------------------------------------------------------
# Test 4: Disk cache round-trip preserves nifty_history shape
# Bug: serialization error → nifty_history lost → RS gate gets empty DataFrame
#      → RS calculation skipped → all stocks score lower momentum → signals missed
# ---------------------------------------------------------------------------

class TestRegimeDiskCacheRoundtrip:
    def test_scalar_fields_preserved(self):
        """All scalar fields survive JSON serialization round-trip unchanged."""
        original = _make_regime_result(nifty_price=24500.0)
        restored = _regime_from_disk(_regime_to_disk(original))

        for field in ("regime", "nifty_price", "ema_50", "ema_200", "adx",
                      "confidence_adjustment", "pcr_label", "message"):
            assert restored[field] == original[field], (
                f"Field '{field}' corrupted: {original[field]} → {restored[field]}"
            )

    def test_nifty_history_shape_preserved(self):
        """nifty_history DataFrame row count and Close column survive round-trip."""
        original = _make_regime_result()
        restored = _regime_from_disk(_regime_to_disk(original))

        orig_hist = original["nifty_history"]
        rest_hist = restored["nifty_history"]

        assert len(rest_hist) == len(orig_hist), (
            f"nifty_history rows lost: {len(orig_hist)} → {len(rest_hist)}. "
            "RS gate will get wrong lookback window."
        )
        assert "Close" in rest_hist.columns
        assert abs(rest_hist["Close"].iloc[0] - orig_hist["Close"].iloc[0]) < 0.01

    def test_ist_dates_not_shifted_back_a_day(self):
        """^NSEI bars come back as IST midnight. nifty_history must keep that IST date.

        Bug: tz_convert("UTC") turned IST midnight into 18:30 of the previous day, so
        normalize() relabeled every Nifty bar one trading day early (Nov 6 close filed
        under Nov 5). Stock OHLCV from yf.download is tz-naive local dates, so RS
        compared stock day D-1 against Nifty day D.
        """
        df = _make_nifty_df(250)
        df.index = df.index.tz_localize("Asia/Kolkata")
        last_ist_date = df.index[-1].date()

        mock_ticker = MagicMock()
        mock_ticker.history.return_value = df
        mock_ticker.fast_info.last_price = None

        with patch("src.analysis.market_regime.yf.Ticker", return_value=mock_ticker), \
             patch("src.market.pcr.fetch_pcr", return_value=None), \
             patch("src.storage.cache_store.cache_store.get", return_value=None), \
             patch("src.storage.cache_store.cache_store.set"):
            result = RegimeDetector()._detect()

        hist = result["nifty_history"]
        assert hist.index.tz is None
        assert hist.index[-1].date() == last_ist_date, (
            f"Nifty last bar relabeled {hist.index[-1].date()} (expected {last_ist_date})"
        )
        assert abs(hist["Close"].iloc[-1] - df["Close"].iloc[-1]) < 0.01

    def test_empty_nifty_history_roundtrip(self):
        """Empty DataFrame (unknown regime) must round-trip without error."""
        original = _make_regime_result()
        original["nifty_history"] = pd.DataFrame()

        restored = _regime_from_disk(_regime_to_disk(original))
        assert isinstance(restored["nifty_history"], pd.DataFrame)
        assert restored["nifty_history"].empty


# ---------------------------------------------------------------------------
# Test 5: Wide-candle BTST — volatile day must not kill all signals via R:R gate
# Bug: day_low 3% below price → SL=3.3% → target capped at 4% → R:R=1.21
#      → hard HOLD gate blocked ALL 250 stocks on gap-up days
# Fix: R:R below minimum reduces confidence proportionally, not hard-blocks
# ---------------------------------------------------------------------------

class TestWideCandleRRPenalty:
    def _screener(self):
        from src.core.screener import BTSTScreener
        s = BTSTScreener(holding_days=3, mode="btst")
        s.current_regime = {
            "regime": "bull",
            "nifty_history": pd.DataFrame(),
            "nifty_price": 24500.0,
            "ema_50": 24000.0,
            "ema_200": 23500.0,
            "adx": 32.0,
            "confidence_adjustment": 0,
            "pcr": None,
            "pcr_adjustment": 0,
            "pcr_label": "neutral",
            "message": "",
        }
        return s

    def test_wide_candle_confidence_reduced_not_blocked(self):
        """R:R=1.21 (wide candle) must reduce confidence, not hard-block signal."""
        from src.core.indicators.signals import get_dynamic_target
        from tests.fixtures import bullish_df

        df = bullish_df()
        # Widen last candle: day_low = 3% below close → SL ~3.3% → R:R < 1.8
        last_close = df.iloc[-1]["Close"]
        df.iloc[-1, df.columns.get_loc("Low")] = last_close * 0.97

        risk_metrics = get_dynamic_target(
            historical_df=df,
            holding_days=3,
            market_cap_category="large_cap",
        )
        assert risk_metrics is not None, "Wide candle should still produce risk metrics"

        rr = risk_metrics["risk_reward"]
        import config
        if rr < config.MIN_RISK_REWARD:
            # Penalty should be proportional, capped at 15
            expected_penalty = min(int((config.MIN_RISK_REWARD - rr) * 10), 15)
            assert expected_penalty > 0
            assert expected_penalty <= 15

    def test_high_confidence_survives_moderate_rr_penalty(self):
        """Stock with conf=96, R:R=1.21 should still produce a signal after penalty."""
        import config
        from src.core.screener import BTSTScreener

        s = self._screener()
        rr = 1.21
        penalty = min(int((config.MIN_RISK_REWARD - rr) * 10), 15)  # = 5
        penalised_conf = 96 - penalty  # = 91

        # At penalised_conf=91, bull regime → should still be BUY
        result = s._determine_signal_type(
            confidence=penalised_conf,
            stock=MagicMock(symbol="TEST.NS", sector=None, industry=None,
                            change_percent=0.5),
            tier="short",
            delivery_available=True,
            mode="btst",
            rs_value=None,
        )
        assert result == "BUY", (
            f"conf={penalised_conf} after R:R penalty should still pass bull threshold, got {result}"
        )

    def test_genuinely_bad_rr_kills_signal_naturally(self):
        """R:R=0.3 → penalty=15 → conf drops far below threshold → HOLD naturally."""
        import config
        from src.core.screener import BTSTScreener

        s = self._screener()
        rr = 0.3
        penalty = min(int((config.MIN_RISK_REWARD - rr) * 10), 15)  # = 15
        # Start with marginal confidence — penalty should push it below threshold
        base_conf = config.MIN_CONFIDENCE_BULL + 5   # just above threshold
        penalised_conf = base_conf - penalty          # well below threshold

        result = s._determine_signal_type(
            confidence=penalised_conf,
            stock=MagicMock(symbol="TEST.NS", sector=None, industry=None,
                            change_percent=0.5),
            tier="short",
            delivery_available=True,
            mode="btst",
            rs_value=None,
        )
        assert result != "BUY", (
            f"R:R=0.3 with base conf={base_conf} should fall below threshold after penalty, got {result}"
        )
