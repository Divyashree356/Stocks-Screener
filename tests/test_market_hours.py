"""Tests for NSE holiday calendar in src/market/market_hours.py."""

from datetime import datetime

import pytest

from src.market.market_hours import IST, is_trading_holiday, is_market_open


def _ist(y, m, d, hh=11, mm=0):
    return IST.localize(datetime(y, m, d, hh, mm))


class TestHolidayList2026:
    """Bug: list was 2025's dates labelled 2026, keyed 'MM-DD' with no year.

    Official source: NSE /api/holiday-master?type=trading (CM). Past weekday
    holidays cross-checked against ^NSEI — every weekday with no bar matches.
    """

    @pytest.mark.parametrize("y,m,d", [
        (2026, 1, 15), (2026, 1, 26), (2026, 3, 3), (2026, 3, 26), (2026, 3, 31),
        (2026, 4, 3), (2026, 4, 14), (2026, 5, 1), (2026, 5, 28), (2026, 6, 26),
        (2026, 9, 14), (2026, 10, 2), (2026, 10, 20),
        (2026, 11, 10), (2026, 11, 24), (2026, 12, 25),
    ])
    def test_real_2026_holidays_closed(self, y, m, d):
        is_hol, name = is_trading_holiday(_ist(y, m, d))
        assert is_hol, f"{y}-{m:02d}-{d:02d} is an NSE holiday"
        assert name
        assert is_market_open(_ist(y, m, d))["is_open"] is False

    @pytest.mark.parametrize("y,m,d", [
        # Wrongly listed before (2025 dates) — these were normal trading days in 2026
        (2026, 1, 1), (2026, 2, 26), (2026, 4, 10), (2026, 8, 27),
        (2026, 10, 21), (2026, 10, 22), (2026, 11, 5),
    ])
    def test_former_fake_holidays_are_trading_days(self, y, m, d):
        is_hol, _ = is_trading_holiday(_ist(y, m, d))
        assert not is_hol
        assert is_market_open(_ist(y, m, d))["is_open"] is True

    def test_same_month_day_other_year_not_holiday(self):
        """Keys carry the year — 2026's Dussehra (10-20) must not close 2027-10-20."""
        is_hol, _ = is_trading_holiday(_ist(2027, 10, 20))
        assert not is_hol

    def test_unknown_year_falls_back_to_weekday_rule(self, caplog):
        """No list for the year → not a holiday (weekday rule only) + a warning."""
        with caplog.at_level("WARNING"):
            is_hol, _ = is_trading_holiday(_ist(2030, 6, 12))
        assert not is_hol
        assert any("holiday" in r.message.lower() for r in caplog.records)


class TestMarketOpenSimpleNormalSessionOnly:
    """Bug P0-4: pre-market (9:00–9:15) and post-market (15:40–16:00) counted as open
    → screener dropped yesterday's finished candle as if it were today's partial."""

    @pytest.mark.parametrize("hh,mm,expected", [
        (9, 5, False),    # pre-market
        (9, 15, True),    # normal open
        (10, 0, True),
        (15, 29, True),
        (15, 30, False),  # normal close
        (15, 45, False),  # post-market
        (16, 30, False),
    ])
    def test_only_normal_session_is_open(self, hh, mm, expected):
        from src.market.market_hours import is_market_open_simple
        assert is_market_open_simple(_ist(2026, 11, 9, hh, mm)) is expected

    def test_holiday_never_open(self):
        from src.market.market_hours import is_market_open_simple
        assert is_market_open_simple(_ist(2026, 11, 10, 10, 0)) is False


def test_current_year_holidays_present():
    """Reminder: add next year's NSE holidays (NSE /api/holiday-master?type=trading)
    to NSE_HOLIDAYS in src/market/market_hours.py. Fails from Jan 1 until done."""
    from datetime import date
    from src.market.market_hours import NSE_HOLIDAYS
    assert any(k.startswith(str(date.today().year)) for k in NSE_HOLIDAYS)
