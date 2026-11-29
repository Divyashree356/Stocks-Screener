"""P1-3: one shared regime classifier for live (RegimeDetector) and sim (PaperTrader)."""

import numpy as np
import pandas as pd
import pytest

import config
from src.analysis import market_regime as mr


def _df(closes) -> pd.DataFrame:
    closes = np.asarray(closes, dtype=float)
    idx = pd.bdate_range("2023-01-02", periods=len(closes))
    return pd.DataFrame(
        {"Open": closes, "High": closes * 1.01, "Low": closes * 0.99, "Close": closes, "Volume": 1e6},
        index=idx,
    )


def _const_adx(monkeypatch, value):
    monkeypatch.setattr(mr, "calculate_adx", lambda df, period=14: pd.Series(value, index=df.index))


UP = np.linspace(100, 200, 260)
DOWN = np.linspace(200, 100, 260)


class TestClassifyRegime:

    def test_too_short_is_unknown(self):
        assert mr.classify_regime(_df(UP[:40]))["regime"] == "unknown"

    def test_uptrend_strong_adx_is_bull(self, monkeypatch):
        _const_adx(monkeypatch, 30)
        assert mr.classify_regime(_df(UP))["regime"] == "bull"

    def test_uptrend_weak_adx_is_sideways(self, monkeypatch):
        _const_adx(monkeypatch, 22)
        assert mr.classify_regime(_df(UP))["regime"] == "sideways"

    def test_downtrend_adx_between_20_and_25_is_bear_by_default(self, monkeypatch):
        _const_adx(monkeypatch, 22)
        monkeypatch.setattr(config, "REGIME_BEAR_ADX_MIN", 20)
        assert mr.classify_regime(_df(DOWN))["regime"] == "bear"

    def test_bear_adx_threshold_is_configurable(self, monkeypatch):
        _const_adx(monkeypatch, 22)
        monkeypatch.setattr(config, "REGIME_BEAR_ADX_MIN", 25)
        assert mr.classify_regime(_df(DOWN))["regime"] == "sideways"

    def test_ema200_skipped_when_short_history(self, monkeypatch):
        _const_adx(monkeypatch, 30)
        out = mr.classify_regime(_df(UP[:120]))
        assert out["regime"] == "bull" and out["ema_200"] is None

    def test_ema_uses_adjust_false(self, monkeypatch):
        _const_adx(monkeypatch, 30)
        df = _df(UP)
        out = mr.classify_regime(df)
        assert out["ema_50"] == pytest.approx(df["Close"].ewm(span=50, adjust=False).mean().iloc[-1])

    def test_uses_last_close(self, monkeypatch):
        _const_adx(monkeypatch, 30)
        assert mr.classify_regime(_df(UP))["price"] == pytest.approx(UP[-1])


class TestLiveUsesFinishedBar:

    def test_forming_bar_dropped_when_market_open(self, monkeypatch):
        df = _df(UP)
        monkeypatch.setattr("src.core.screener._has_forming_bar", lambda d, now_ist=None: True)
        assert len(mr._finished_bars(df)) == len(df) - 1

    def test_finished_bar_kept_when_closed(self, monkeypatch):
        df = _df(UP)
        monkeypatch.setattr("src.core.screener._has_forming_bar", lambda d, now_ist=None: False)
        assert len(mr._finished_bars(df)) == len(df)


class TestLivePriceDisplayOnly:

    def test_live_price_does_not_change_regime(self, monkeypatch):
        """Header may show live price, but regime = classify_regime(finished bars)."""
        from unittest.mock import MagicMock, patch
        df = _df(DOWN)
        _const_adx(monkeypatch, 30)
        t = MagicMock()
        t.history.return_value = df
        t.fast_info.last_price = float(DOWN[-1]) * 1.4  # live spike above both EMAs
        with patch("src.analysis.market_regime.yf.Ticker", return_value=t), \
             patch("src.analysis.market_regime.RegimeDetector._cache", None), \
             patch("src.analysis.market_regime.RegimeDetector._cache_time", 0), \
             patch("src.market.pcr.fetch_pcr", return_value=None), \
             patch("src.storage.cache_store.cache_store.get", return_value=None), \
             patch("src.storage.cache_store.cache_store.set"), \
             patch("src.core.screener._has_forming_bar", lambda d, now_ist=None: False):
            out = mr.RegimeDetector()._detect()
        assert out["regime"] == "bear"
        assert out["nifty_price"] == pytest.approx(DOWN[-1] * 1.4)


class TestSimUsesSharedRule:

    @pytest.mark.parametrize("closes", [UP, DOWN, UP[:120], np.r_[UP, DOWN[:60]]])
    def test_sim_equals_live_rule(self, closes):
        from src.analysis.paper_trader import PaperTrader
        df = _df(closes)
        assert PaperTrader(mode="swing")._calc_regime(df) == mr.classify_regime(df)["regime"]
