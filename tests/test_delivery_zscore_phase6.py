"""Tests for Phase 6 — Delivery Z-Score."""

import os
import sqlite3
import tempfile
from datetime import date, timedelta
from unittest.mock import patch, MagicMock
from typing import Optional

import pytest
import config
from src.data.delivery_history import (
    record_delivery,
    get_delivery_zscore,
    bootstrap_delivery_history,
    _get_conn,
)
from src.core.scoring import calculate_delivery_score
from src.core.scoring_swing import calculate_swing_volume_score


# ---------------------------------------------------------------------------
# Fixture: redirect DB to temp file so tests don't pollute real DB
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def tmp_db(tmp_path, monkeypatch):
    """Redirect delivery_history module to use a temp SQLite DB."""
    db_file = str(tmp_path / "test_delivery.db")
    import src.data.delivery_history as dh_module
    monkeypatch.setattr(dh_module, "_DB_PATH", db_file)
    # Also clear the module-level bootstrap set
    dh_module._bootstrap_attempted.clear()
    yield db_file
    dh_module._bootstrap_attempted.clear()


# ---------------------------------------------------------------------------
# record_delivery
# ---------------------------------------------------------------------------

class TestRecordDelivery:
    def test_stores_delivery_pct(self, tmp_db):
        record_delivery("RELIANCE", 65.0)
        with _get_conn() as conn:
            row = conn.execute(
                "SELECT delivery_pct FROM delivery_history WHERE symbol='RELIANCE'"
            ).fetchone()
        assert row is not None
        assert row[0] == 65.0

    def test_idempotent_same_day(self, tmp_db):
        record_delivery("RELIANCE", 65.0)
        record_delivery("RELIANCE", 70.0)  # same day — ignored
        with _get_conn() as conn:
            count = conn.execute(
                "SELECT COUNT(*) FROM delivery_history WHERE symbol='RELIANCE'"
            ).fetchone()[0]
        assert count == 1  # second write ignored

    def test_symbol_normalized_to_upper(self, tmp_db):
        record_delivery("reliance", 65.0)
        with _get_conn() as conn:
            row = conn.execute(
                "SELECT symbol FROM delivery_history WHERE symbol='RELIANCE'"
            ).fetchone()
        assert row is not None

    def test_no_crash_on_invalid_pct(self, tmp_db):
        record_delivery("TCS", None)  # should not crash
        record_delivery("TCS", float("nan"))  # should not crash


# ---------------------------------------------------------------------------
# get_delivery_zscore
# ---------------------------------------------------------------------------

def _seed_history(symbol: str, values: list, tmp_db: str):
    """Insert fake delivery history rows for a symbol."""
    import src.data.delivery_history as dh_module
    today = date.today()
    with _get_conn() as conn:
        for i, v in enumerate(values):
            d = (today - timedelta(days=i + 1)).isoformat()
            conn.execute(
                "INSERT OR IGNORE INTO delivery_history (symbol, date, delivery_pct) VALUES (?, ?, ?)",
                (symbol.upper(), d, v),
            )


class TestGetDeliveryZScore:
    def test_returns_none_when_too_few_rows(self, tmp_db):
        _seed_history("RELIANCE", [60.0, 62.0, 58.0], tmp_db)
        result = get_delivery_zscore("RELIANCE")
        assert result is None  # < 10 rows

    def test_returns_float_when_enough_rows(self, tmp_db):
        values = [60.0 + i % 5 for i in range(20)]  # >= DELIVERY_MIN_NONZERO_DAYS
        _seed_history("RELIANCE", values, tmp_db)
        record_delivery("RELIANCE", 65.0)
        result = get_delivery_zscore("RELIANCE")
        assert isinstance(result, float)

    def test_high_delivery_gives_positive_zscore(self, tmp_db):
        # Baseline around 50%, today at 80% → z >> 0
        baseline = [50.0] * 20  # >= DELIVERY_MIN_NONZERO_DAYS
        _seed_history("RELIANCE", baseline, tmp_db)
        record_delivery("RELIANCE", 80.0)
        z = get_delivery_zscore("RELIANCE")
        assert z is not None and z > 0

    def test_low_delivery_gives_negative_zscore(self, tmp_db):
        # Baseline around 70%, today at 30% → z < 0
        baseline = [70.0] * 20  # >= DELIVERY_MIN_NONZERO_DAYS
        _seed_history("RELIANCE", baseline, tmp_db)
        record_delivery("RELIANCE", 30.0)
        z = get_delivery_zscore("RELIANCE")
        assert z is not None and z < 0

    def test_average_delivery_gives_near_zero_zscore(self, tmp_db):
        # Today matches the mean → z ≈ 0
        baseline = [60.0] * 20  # >= DELIVERY_MIN_NONZERO_DAYS
        _seed_history("RELIANCE", baseline, tmp_db)
        record_delivery("RELIANCE", 60.0)
        z = get_delivery_zscore("RELIANCE")
        assert z == 0.0

    def test_custom_min_days(self, tmp_db):
        # Seed 25 rows (> DELIVERY_MIN_NONZERO_DAYS=20) so nonzero gate passes
        values = [60.0] * 25
        _seed_history("RELIANCE", values, tmp_db)
        record_delivery("RELIANCE", 65.0)
        z_strict  = get_delivery_zscore("RELIANCE", min_days=30)   # 26 rows < 30 → None
        z_lenient = get_delivery_zscore("RELIANCE", min_days=20)   # 26 rows >= 20 → float
        assert z_strict is None
        assert z_lenient is not None

    def test_returns_none_for_unknown_symbol(self, tmp_db):
        assert get_delivery_zscore("UNKNOWNXYZ") is None

    def test_zscore_is_rounded(self, tmp_db):
        baseline = [50.0, 52.0, 48.0, 51.0, 49.0, 53.0, 47.0, 55.0, 45.0, 50.0,
                    50.0, 52.0, 48.0, 51.0, 49.0, 53.0, 47.0, 55.0, 45.0, 50.0]
        _seed_history("RELIANCE", baseline, tmp_db)
        record_delivery("RELIANCE", 75.0)
        z = get_delivery_zscore("RELIANCE")
        assert z == round(z, 2)


# ---------------------------------------------------------------------------
# calculate_delivery_score — z-score path
# ---------------------------------------------------------------------------

class TestDeliveryScoreZScore:
    def test_zscore_high_returns_max_pts(self):
        score, avail = calculate_delivery_score(60.0, "TEST", delivery_zscore=2.0)
        assert score == config.VOLUME_WEIGHT // 2
        assert avail is True

    def test_zscore_mid_returns_60pct(self):
        max_pts = config.VOLUME_WEIGHT // 2
        score, avail = calculate_delivery_score(50.0, "TEST", delivery_zscore=1.0)
        assert score == int(max_pts * 0.60)
        assert avail is True

    def test_zscore_low_returns_30pct(self):
        max_pts = config.VOLUME_WEIGHT // 2
        score, avail = calculate_delivery_score(40.0, "TEST", delivery_zscore=0.0)
        assert score == int(max_pts * 0.30)
        assert avail is True

    def test_zscore_very_low_returns_zero(self):
        score, avail = calculate_delivery_score(30.0, "TEST", delivery_zscore=-1.5)
        assert score == 0
        assert avail is True  # delivery WAS available, just low z-score

    def test_zscore_none_falls_back_to_fixed(self):
        # When zscore=None, use fixed thresholds
        score_high, _ = calculate_delivery_score(65.0, "TEST", delivery_zscore=None)
        score_low, _  = calculate_delivery_score(15.0, "TEST", delivery_zscore=None)
        assert score_high > score_low

    def test_none_delivery_pct_returns_zero_unavailable(self):
        score, avail = calculate_delivery_score(None, "TEST", delivery_zscore=2.0)
        assert score == 0
        assert avail is False

    def test_boundary_zscore_high(self):
        # Exactly at threshold
        score_above, _ = calculate_delivery_score(60.0, "TEST", delivery_zscore=config.DELIVERY_ZSCORE_HIGH + 0.01)
        score_below, _ = calculate_delivery_score(60.0, "TEST", delivery_zscore=config.DELIVERY_ZSCORE_HIGH - 0.01)
        assert score_above > score_below


# ---------------------------------------------------------------------------
# calculate_swing_volume_score — z-score path
# ---------------------------------------------------------------------------

class TestSwingVolumeScoreZScore:
    def _make_stock(self, price=100.0, change_pct=1.0):
        s = MagicMock()
        s.current_price = price
        s.change_percent = change_pct
        s.day_high = price * 1.01
        s.day_low = price * 0.99
        s.volume_spike = 1.5
        s.market_cap = 3_000_000_000_000
        return s

    def _make_df(self, n=30):
        import numpy as np
        import pandas as pd
        np.random.seed(1)
        closes = [100.0]
        for _ in range(n - 1):
            closes.append(closes[-1] * (1 + np.random.uniform(-0.005, 0.008)))
        highs = [c * 1.01 for c in closes]
        lows = [c * 0.99 for c in closes]
        vol = [1_000_000] * n
        idx = pd.date_range("2024-01-01", periods=n, freq="B")
        from src.core.indicators.signals import calculate_all_indicators
        df = pd.DataFrame({"Open": closes, "High": highs, "Low": lows, "Close": closes, "Volume": vol}, index=idx)
        return calculate_all_indicators(df)

    def test_zscore_high_increases_delivery_score(self):
        stock = self._make_stock()
        df = self._make_df()
        row = df.iloc[-1]
        r_zscore   = calculate_swing_volume_score(stock, row, df, delivery_pct=50.0, delivery_zscore=2.0)
        r_fallback = calculate_swing_volume_score(stock, row, df, delivery_pct=50.0, delivery_zscore=None)
        assert r_zscore.delivery_score >= r_fallback.delivery_score

    def test_zscore_low_gives_zero_delivery_score(self):
        stock = self._make_stock()
        df = self._make_df()
        row = df.iloc[-1]
        result = calculate_swing_volume_score(stock, row, df, delivery_pct=60.0, delivery_zscore=-1.5)
        assert result.delivery_score == 0

    def test_no_delivery_pct_no_zscore_used(self):
        stock = self._make_stock()
        df = self._make_df()
        row = df.iloc[-1]
        result = calculate_swing_volume_score(stock, row, df, delivery_pct=None, delivery_zscore=2.0)
        assert result.delivery_available is False
        assert result.delivery_score == 0

    def test_total_bounded_by_swing_volume_weight(self):
        stock = self._make_stock()
        df = self._make_df()
        row = df.iloc[-1]
        result = calculate_swing_volume_score(stock, row, df, delivery_pct=70.0, delivery_zscore=3.0)
        assert 0 <= result.total <= config.SWING_VOLUME_WEIGHT


# ---------------------------------------------------------------------------
# BTSTSignal model — delivery_zscore field
# ---------------------------------------------------------------------------

class TestBTSTSignalDeliveryZScoreField:
    def test_field_exists_and_defaults_none(self):
        from src.core.models.signals import BTSTSignal
        from datetime import datetime
        sig = BTSTSignal(
            symbol="TEST.NS",
            signal_type="HOLD",
            confidence=50,
            volume_score=10,
            momentum_score=10,
            technical_score=10,
            pattern_score=5,
            reasoning=["test"],
            current_price=100.0,
            suggested_entry=100.0,
            suggested_stop_loss=95.0,
            suggested_target=108.0,
            risk_reward_ratio=1.6,
            rsi=50.0,
            holding_period_days=1,
            expected_exit_date=datetime.now(),
        )
        assert sig.delivery_zscore is None

    def test_field_accepts_float(self):
        from src.core.models.signals import BTSTSignal
        from datetime import datetime
        sig = BTSTSignal(
            symbol="TEST.NS",
            signal_type="HOLD",
            confidence=50,
            volume_score=10,
            momentum_score=10,
            technical_score=10,
            pattern_score=5,
            reasoning=["test"],
            current_price=100.0,
            suggested_entry=100.0,
            suggested_stop_loss=95.0,
            suggested_target=108.0,
            risk_reward_ratio=1.6,
            rsi=50.0,
            holding_period_days=1,
            expected_exit_date=datetime.now(),
            delivery_zscore=1.25,
        )
        assert sig.delivery_zscore == 1.25
