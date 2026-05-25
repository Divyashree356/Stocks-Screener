"""Tests for Phase 9 — Futures Premium (BTST only)."""

import pytest
from unittest.mock import MagicMock, patch
import config
from src.data.futures_fetcher import FuturesFetcher
from src.core.scoring import calculate_momentum_score


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def make_stock(price=500.0, change_pct=0.3):
    """Low change_pct so base momentum score leaves room for premium adjustments."""
    s = MagicMock()
    s.current_price = price
    s.change_percent = change_pct
    s.day_high = price * 1.01
    s.day_low = price * 0.99
    s.volume_spike = 1.5
    s.market_cap = 3_000_000_000_000
    s.symbol = "TEST.NS"
    return s


def make_row(price=500.0, rsi=55.0, macd=1.0, macd_signal=0.5,
             ema9=498.0, sma20=495.0, close=500.0, atr=5.0):
    row = MagicMock()
    _data = {
        "Close": close, "RSI": rsi, "MACD": macd,
        "MACD_Signal": macd_signal, "EMA9": ema9, "SMA20": sma20,
        "ATR": atr,
    }
    row.get = lambda k, default=None: _data.get(k, default)
    row.__getitem__ = lambda self, k: _data[k]
    return row


import numpy as np
import pandas as pd

def make_df(n=40, base_price=500.0):
    closes = np.linspace(base_price * 0.95, base_price, n)
    highs = closes * 1.01
    lows = closes * 0.99
    opens = closes * 0.995
    volume = np.ones(n) * 1_000_000
    idx = pd.date_range("2024-01-01", periods=n, freq="B")
    df = pd.DataFrame({
        "Open": opens, "High": highs, "Low": lows,
        "Close": closes, "Volume": volume,
    }, index=idx)
    atr = np.full(n, base_price * 0.01)
    df["ATR"] = atr
    df["RSI"] = np.full(n, 55.0)
    df["MACD"] = np.full(n, 1.0)
    df["MACD_Signal"] = np.full(n, 0.5)
    df["EMA9"] = closes * 0.998
    df["SMA20"] = closes * 0.990
    return df


# ---------------------------------------------------------------------------
# FuturesFetcher unit tests
# ---------------------------------------------------------------------------

class TestFuturesFetcherMarketHoursGuard:
    def test_returns_none_outside_market_hours(self):
        ff = FuturesFetcher()
        with patch("src.market.market_hours.is_market_open_simple", return_value=False):
            result = ff.get_futures_premium("RELIANCE")
        assert result is None

    def test_attempts_fetch_during_market_hours(self):
        ff = FuturesFetcher()
        with patch("src.market.market_hours.is_market_open_simple", return_value=True):
            with patch.object(ff, "_fetch_premium", return_value=0.45) as mock_fetch:
                result = ff.get_futures_premium("RELIANCE")
        mock_fetch.assert_called_once_with("RELIANCE")
        assert result == 0.45


class TestFuturesFetcherCache:
    def test_cache_hit_skips_fetch(self):
        import time
        ff = FuturesFetcher()
        ff._cache["RELIANCE"] = (time.time(), 0.25)
        with patch("src.market.market_hours.is_market_open_simple", return_value=True):
            with patch.object(ff, "_fetch_premium") as mock_fetch:
                result = ff.get_futures_premium("RELIANCE")
        mock_fetch.assert_not_called()
        assert result == 0.25

    def test_stale_cache_refetches(self):
        import time
        ff = FuturesFetcher()
        ff._cache["RELIANCE"] = (time.time() - 400, 0.25)  # >300s TTL
        with patch("src.market.market_hours.is_market_open_simple", return_value=True):
            with patch.object(ff, "_fetch_premium", return_value=0.50) as mock_fetch:
                result = ff.get_futures_premium("RELIANCE")
        mock_fetch.assert_called_once()
        assert result == 0.50

    def test_symbol_normalization(self):
        ff = FuturesFetcher()
        with patch("src.market.market_hours.is_market_open_simple", return_value=True):
            with patch.object(ff, "_fetch_premium", return_value=None) as mock_fetch:
                ff.get_futures_premium("RELIANCE.NS")
        mock_fetch.assert_called_once_with("RELIANCE")

    def test_bo_suffix_stripped(self):
        ff = FuturesFetcher()
        with patch("src.market.market_hours.is_market_open_simple", return_value=True):
            with patch.object(ff, "_fetch_premium", return_value=None) as mock_fetch:
                ff.get_futures_premium("INFY.BO")
        mock_fetch.assert_called_once_with("INFY")


class TestFuturesFetcherFetchPremium:
    def _make_resp(self, spot, futures_price, status_code=200):
        resp = MagicMock()
        resp.status_code = status_code
        resp.json.return_value = {
            "underlyingValue": spot,
            "stocks": [
                {
                    "metadata": {
                        "instrumentType": "Stock Futures",
                        "lastPrice": futures_price,
                        "expiryDate": "27-Feb-2025",
                    }
                }
            ],
        }
        return resp

    def test_computes_correct_premium(self):
        ff = FuturesFetcher()
        with patch.object(ff, "_get_session") as mock_sess:
            mock_sess.return_value.get.return_value = self._make_resp(500.0, 501.5)
            result = ff._fetch_premium("RELIANCE")
        assert result == pytest.approx(0.300, abs=0.001)

    def test_computes_discount(self):
        ff = FuturesFetcher()
        with patch.object(ff, "_get_session") as mock_sess:
            mock_sess.return_value.get.return_value = self._make_resp(500.0, 499.0)
            result = ff._fetch_premium("RELIANCE")
        assert result == pytest.approx(-0.200, abs=0.001)

    def test_non_200_returns_none(self):
        ff = FuturesFetcher()
        resp = MagicMock()
        resp.status_code = 404
        with patch.object(ff, "_get_session") as mock_sess:
            mock_sess.return_value.get.return_value = resp
            result = ff._fetch_premium("UNKNOWN")
        assert result is None

    def test_no_futures_entries_returns_none(self):
        ff = FuturesFetcher()
        resp = MagicMock()
        resp.status_code = 200
        resp.json.return_value = {"underlyingValue": 500.0, "stocks": []}
        with patch.object(ff, "_get_session") as mock_sess:
            mock_sess.return_value.get.return_value = resp
            result = ff._fetch_premium("RELIANCE")
        assert result is None

    def test_missing_underlying_returns_none(self):
        ff = FuturesFetcher()
        resp = MagicMock()
        resp.status_code = 200
        resp.json.return_value = {
            "underlyingValue": None,
            "stocks": [{"metadata": {"instrumentType": "Stock Futures", "lastPrice": 501.0}}],
        }
        with patch.object(ff, "_get_session") as mock_sess:
            mock_sess.return_value.get.return_value = resp
            result = ff._fetch_premium("RELIANCE")
        assert result is None

    def test_exception_returns_none(self):
        ff = FuturesFetcher()
        with patch.object(ff, "_get_session", side_effect=Exception("network error")):
            result = ff._fetch_premium("RELIANCE")
        assert result is None

    def test_only_index_futures_returns_none(self):
        ff = FuturesFetcher()
        resp = MagicMock()
        resp.status_code = 200
        resp.json.return_value = {
            "underlyingValue": 500.0,
            "stocks": [
                {"metadata": {"instrumentType": "Index Futures", "lastPrice": 501.0}}
            ],
        }
        with patch.object(ff, "_get_session") as mock_sess:
            mock_sess.return_value.get.return_value = resp
            result = ff._fetch_premium("NIFTY")
        assert result is None


# ---------------------------------------------------------------------------
# Scoring integration tests
# ---------------------------------------------------------------------------

class TestFuturesPremiumScoring:
    def test_high_premium_adds_3pts(self):
        stock = make_stock()
        row = make_row()
        df = make_df()
        base = calculate_momentum_score(stock, row, df, tier="short", futures_premium=None).total
        with_premium = calculate_momentum_score(
            stock, row, df, tier="short",
            futures_premium=config.FUTURES_PREMIUM_HIGH + 0.1
        ).total
        assert with_premium == base + 3

    def test_mid_premium_adds_1pt(self):
        stock = make_stock()
        row = make_row()
        df = make_df()
        base = calculate_momentum_score(stock, row, df, tier="short", futures_premium=None).total
        with_premium = calculate_momentum_score(
            stock, row, df, tier="short",
            futures_premium=config.FUTURES_PREMIUM_MID + 0.05
        ).total
        assert with_premium == base + 1

    def test_discount_subtracts_3pts(self):
        stock = make_stock()
        row = make_row()
        df = make_df()
        base = calculate_momentum_score(stock, row, df, tier="short", futures_premium=None).total
        with_discount = calculate_momentum_score(
            stock, row, df, tier="short",
            futures_premium=config.FUTURES_DISCOUNT_THRESHOLD - 0.1
        ).total
        assert with_discount == base - 3

    def test_neutral_premium_no_change(self):
        stock = make_stock()
        row = make_row()
        df = make_df()
        base = calculate_momentum_score(stock, row, df, tier="short", futures_premium=None).total
        neutral = calculate_momentum_score(
            stock, row, df, tier="short",
            futures_premium=0.05  # between MID and DISCOUNT_THRESHOLD
        ).total
        assert neutral == base

    def test_futures_premium_ignored_in_medium_tier(self):
        stock = make_stock()
        row = make_row()
        df = make_df()
        base = calculate_momentum_score(stock, row, df, tier="medium", futures_premium=None).total
        with_premium = calculate_momentum_score(
            stock, row, df, tier="medium",
            futures_premium=config.FUTURES_PREMIUM_HIGH + 0.5
        ).total
        assert with_premium == base

    def test_futures_premium_ignored_in_long_tier(self):
        stock = make_stock()
        row = make_row()
        df = make_df()
        base = calculate_momentum_score(stock, row, df, tier="long", futures_premium=None).total
        with_premium = calculate_momentum_score(
            stock, row, df, tier="long",
            futures_premium=config.FUTURES_PREMIUM_HIGH + 0.5
        ).total
        assert with_premium == base

    def test_score_capped_at_momentum_weight(self):
        stock = make_stock(change_pct=5.0)
        row = make_row(rsi=72.0, macd=5.0, macd_signal=1.0)
        df = make_df()
        result = calculate_momentum_score(
            stock, row, df, tier="short",
            futures_premium=config.FUTURES_PREMIUM_HIGH + 1.0
        ).total
        assert result <= config.MOMENTUM_WEIGHT

    def test_none_futures_premium_no_effect(self):
        stock = make_stock()
        row = make_row()
        df = make_df()
        result_none = calculate_momentum_score(stock, row, df, tier="short", futures_premium=None).total
        result_explicit = calculate_momentum_score(stock, row, df, tier="short").total
        assert result_none == result_explicit
