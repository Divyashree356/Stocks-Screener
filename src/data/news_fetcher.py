"""Fetch recent news headlines for a stock symbol via yfinance."""

import logging
from datetime import datetime, timezone
from typing import List, Dict

import yfinance as yf
from rich.markup import escape as _escape_markup

logger = logging.getLogger(__name__)

_MAX_HEADLINES = 4
_MAX_TITLE_LEN = 150


def _parse_headlines(raw: list) -> List[Dict]:
    results = []
    for item in raw:
        content = item.get("content", {})
        title = _escape_markup(content.get("title", "").strip())[:_MAX_TITLE_LEN]
        if not title:
            continue

        pub_str = content.get("pubDate") or content.get("displayTime", "")
        age_hours = None
        if pub_str:
            try:
                pub_dt = datetime.fromisoformat(pub_str.replace("Z", "+00:00"))
                age_hours = max(0, int((datetime.now(timezone.utc) - pub_dt).total_seconds() / 3600))
            except Exception:
                pass

        publisher = content.get("provider", {}).get("displayName", "")
        results.append({"headline": title, "publisher": publisher, "age_hours": age_hours})

        if len(results) >= _MAX_HEADLINES:
            break
    return results


def fetch_news(symbol: str) -> List[Dict]:
    """Return up to 4 most recent headlines for symbol.

    Each item: {"headline": str, "publisher": str, "age_hours": int}
    Tries .NS first, falls back to .BO if empty.
    Returns [] on any failure — news is best-effort, never blocks signal.
    """
    try:
        clean = symbol.replace(".NS", "").replace(".BO", "")

        ticker = yf.Ticker(f"{clean}.NS")
        raw = ticker.news or []
        results = _parse_headlines(raw)

        if not results:
            ticker = yf.Ticker(f"{clean}.BO")
            raw = ticker.news or []
            results = _parse_headlines(raw)

        return results

    except Exception as e:
        logger.debug("news fetch failed for %s: %s", symbol, e)
        return []
