"""Fetch upcoming earnings/board meeting dates from NSE event calendar."""

import logging
from datetime import date, datetime, timedelta
from typing import Optional

import requests

logger = logging.getLogger(__name__)

_NSE_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.nseindia.com/",
}

_session: Optional[requests.Session] = None
_cookies_initialized = False

# Per-symbol cache: symbol → (date_or_None, fetched_at)
_cache: dict[str, tuple[Optional[date], datetime]] = {}
_CACHE_TTL_HOURS = 24

# Shared raw calendar cache — fetched once per TTL, filtered per-symbol
_calendar_events: list = []
_calendar_fetched_at: Optional[datetime] = None
_calendar_succeeded: bool = False  # True only when last fetch parsed a valid list
_CALENDAR_TTL_HOURS = 1

_EVENT_CALENDAR_URL = "https://www.nseindia.com/api/event-calendar"


def _get_session() -> requests.Session:
    global _session, _cookies_initialized
    if _session is None:
        _session = requests.Session()
        _session.headers.update(_NSE_HEADERS)
    if not _cookies_initialized:
        try:
            _session.get("https://www.nseindia.com", timeout=10)
        except Exception as e:
            logger.debug("NSE cookie init failed: %s", e)
        finally:
            _cookies_initialized = True  # skip retry until process restart
    return _session


def _fetch_calendar() -> tuple[list, bool]:
    """Return (event_list, succeeded). Refreshes if stale. succeeded=False on any failure."""
    global _calendar_events, _calendar_fetched_at, _calendar_succeeded
    if (
        _calendar_fetched_at is not None
        and datetime.now() - _calendar_fetched_at < timedelta(hours=_CALENDAR_TTL_HOURS)
    ):
        return _calendar_events, _calendar_succeeded

    try:
        session = _get_session()
        resp = session.get(_EVENT_CALENDAR_URL, timeout=10)
        if resp.status_code != 200:
            logger.debug("NSE event-calendar returned %s", resp.status_code)
            _calendar_fetched_at = datetime.now()
            _calendar_events = []
            _calendar_succeeded = False
            return [], False

        events = resp.json()
        if not isinstance(events, list):
            logger.debug("NSE event-calendar unexpected format: %s", type(events))
            _calendar_fetched_at = datetime.now()
            _calendar_events = []
            _calendar_succeeded = False
            return [], False

        _calendar_events = events
        _calendar_fetched_at = datetime.now()
        _calendar_succeeded = True
        return events, True

    except Exception as e:
        logger.debug("NSE calendar fetch failed: %s", e)
        _calendar_fetched_at = datetime.now()
        _calendar_events = []
        _calendar_succeeded = False
        return [], False


def fetch_earnings_date_nse(symbol: str) -> Optional[date]:
    """Return next board meeting date for Financial Results from NSE event calendar.

    Covers ~2-4 weeks ahead. Returns None if not found (caller should fall back to yfinance).
    Per-symbol result cached 24h; raw calendar fetched once per hour across all symbols.
    """
    clean = symbol.replace(".NS", "").replace(".BO", "").upper()

    # Per-symbol cache hit
    if clean in _cache:
        cached_date, fetched_at = _cache[clean]
        if datetime.now() - fetched_at < timedelta(hours=_CACHE_TTL_HOURS):
            return cached_date

    try:
        events, succeeded = _fetch_calendar()
        today = date.today()

        result: Optional[date] = None
        for event in events:
            if event.get("symbol", "").upper() != clean:
                continue
            purpose = event.get("purpose", "").lower()
            if "financial result" not in purpose and "board meeting" not in purpose:
                continue
            raw_date = event.get("date", "")
            try:
                event_date = datetime.strptime(raw_date, "%d-%b-%Y").date()
            except ValueError:
                continue
            if event_date >= today:
                if result is None or event_date < result:
                    result = event_date

        # Only cache per-symbol when calendar fetch succeeded — if NSE was down,
        # result=None means "API unavailable", not "no events"; don't block yfinance fallback 24h
        if succeeded:
            _cache[clean] = (result, datetime.now())
        return result

    except Exception as e:
        logger.debug("NSE earnings fetch failed for %s: %s", clean, e)
        return None
