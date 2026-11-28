"""FII/DII activity fetcher from NSE.

Fetches latest day FII net buy/sell and stores in fii_history table.
Used as a regime signal for live scans: sustained FII selling = swing penalty.

Historical data is NOT available via free NSE API — this builds history
going forward. Sim integration possible once 3-6 months accumulated.
"""

import logging
import time
from datetime import date, datetime, timedelta
from typing import Optional

import requests

logger = logging.getLogger(__name__)

_FII_CACHE_TTL = 60 * 60  # 1 hour — daily figure, refreshes EOD
# (full result dict, fetched_at). Full dict so cache hits keep DII + NSE date (P0-7).
_fii_cache: Optional[tuple[dict, float]] = None
_STALE_DAYS = 4  # newest stored row older than this → no FII signal


def _today() -> date:
    """Today's date in IST (patchable in tests)."""
    from src.market.market_hours import get_current_ist_time
    return get_current_ist_time().date()


def _parse_nse_date(d) -> Optional[str]:
    """NSE '06-Nov-2026' → '2026-11-06'. None if unparseable."""
    if not d:
        return None
    for fmt in ("%d-%b-%Y", "%Y-%m-%d", "%d-%m-%Y"):
        try:
            return datetime.strptime(str(d).strip(), fmt).date().isoformat()
        except ValueError:
            continue
    return None

_NSE_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.nseindia.com/",
}
_NSE_TIMEOUT = 5


def _get_session() -> requests.Session:
    s = requests.Session()
    s.headers.update(_NSE_HEADERS)
    try:
        s.get("https://www.nseindia.com/option-chain", timeout=_NSE_TIMEOUT)
    except Exception:
        pass
    return s


def fetch_latest_fii() -> Optional[dict]:
    """Fetch today's FII and DII net values from NSE fiidiiTradeReact.

    Returns:
        dict with keys: date, fii_net, dii_net (all in crores)
        or None if fetch fails.
    """
    global _fii_cache
    if _fii_cache is not None and (time.time() - _fii_cache[1]) < _FII_CACHE_TTL:
        return dict(_fii_cache[0])

    try:
        s = _get_session()
        r = s.get("https://www.nseindia.com/api/fiidiiTradeReact", timeout=_NSE_TIMEOUT)
        r.raise_for_status()
        data = r.json()

        result = {"date": None, "fii_net": None, "dii_net": None}
        for item in data:
            cat = item.get("category", "")
            net = item.get("netValue")
            dt = item.get("date")
            if net is None:
                continue
            try:
                net_val = float(str(net).replace(",", ""))
            except (ValueError, TypeError):
                continue
            if "FII" in cat or "FPI" in cat:
                result["fii_net"] = net_val
                result["date"] = dt
            elif "DII" in cat:
                result["dii_net"] = net_val
                if result["date"] is None:
                    result["date"] = dt

        result["date"] = _parse_nse_date(result["date"])
        if result["fii_net"] is not None and result["date"] is None:
            logger.warning("FII: NSE date missing/unparseable — not using this response")
            return None
        if result["fii_net"] is not None:
            _fii_cache = (dict(result), time.time())
            logger.debug(f"FII net fetched: {result['fii_net']:.1f} cr on {result['date']}")
            return result

        logger.warning("FII data not found in NSE response")
    except Exception as e:
        logger.warning(f"FII fetch failed (fail-open): {e}")

    return None


def store_fii_today() -> Optional[float]:
    """Fetch latest FII data and store in fii_history table.

    Returns fii_net value stored, or None if fetch/store failed.
    Called once per scan run to accumulate history.
    """
    data = fetch_latest_fii()
    if data is None or data.get("fii_net") is None or not data.get("date"):
        return None

    try:
        from src.storage.database import get_db
        conn = get_db()
        try:
            with conn:
                conn.execute(
                    "INSERT OR REPLACE INTO fii_history (date, fii_net, dii_net) VALUES (?, ?, ?)",
                    # NSE's own trade date (P0-7) — not the scan date. Same day re-fetched → same key.
                    (data["date"], data["fii_net"], data.get("dii_net")),
                )
        finally:
            conn.close()
        return data["fii_net"]
    except Exception as e:
        logger.warning(f"FII store failed: {e}")
        return None


def get_fii_signal(lookback_days: int = 5) -> dict:
    """Compute FII regime signal from stored history.

    Returns:
        dict with:
            consecutive_selling: int — days of consecutive FII net selling
            consecutive_buying:  int — days of consecutive FII net buying
            net_5d: float | None — total FII net over last 5 days (crores)
            signal: 'sell' | 'buy' | 'neutral'
            penalty: int — confidence penalty to apply (0, -5, or -10)
    """
    result = {
        "consecutive_selling": 0,
        "consecutive_buying": 0,
        "net_5d": None,
        "signal": "neutral",
        "penalty": 0,
    }
    try:
        from src.storage.database import get_db
        conn = get_db()
        try:
            # Window by DATE, not row count (P0-7): "last 5 rows" used to span 17 days
            # when scans were sparse. ~lookback trading days ≈ lookback+3 calendar days.
            today = _today()
            cutoff = (today - timedelta(days=lookback_days + 3)).isoformat()
            rows = conn.execute(
                "SELECT date, fii_net FROM fii_history WHERE date >= ? AND date <= ? "
                "ORDER BY date DESC LIMIT ?",
                (cutoff, today.isoformat(), lookback_days),
            ).fetchall()
        finally:
            conn.close()

        if not rows:
            return result
        newest = datetime.strptime(str(rows[0]["date"])[:10], "%Y-%m-%d").date()
        if (today - newest).days > _STALE_DAYS:
            return result  # stale — no signal rather than a warning from old data

        nets = [r["fii_net"] for r in rows]
        result["net_5d"] = sum(nets)

        def _parse_date(d) -> "datetime.date":
            if isinstance(d, str):
                return datetime.strptime(d[:10], "%Y-%m-%d").date()
            return d

        # Consecutive selling streak — stop if date gap > 3 calendar days (holiday/long weekend)
        sell_streak = 0
        prev_date = None
        for r in rows:
            row_date = _parse_date(r["date"])
            if prev_date is not None and (prev_date - row_date).days > 3:
                break
            if r["fii_net"] < 0:
                sell_streak += 1
                prev_date = row_date
            else:
                break
        result["consecutive_selling"] = sell_streak

        # Consecutive buying streak — same date-gap guard
        buy_streak = 0
        prev_date = None
        for r in rows:
            row_date = _parse_date(r["date"])
            if prev_date is not None and (prev_date - row_date).days > 3:
                break
            if r["fii_net"] > 0:
                buy_streak += 1
                prev_date = row_date
            else:
                break
        result["consecutive_buying"] = buy_streak

        # Signal + penalty (thresholds from config)
        import config
        if sell_streak >= config.FII_SELL_STREAK_STRONG:
            result["signal"] = "sell"
            result["penalty"] = -10  # sustained outflow — high risk for swing
        elif sell_streak >= config.FII_SELL_STREAK_MILD:
            result["signal"] = "sell"
            result["penalty"] = -5   # early outflow signal
        elif buy_streak >= 3:
            result["signal"] = "buy"
            result["penalty"] = 0

    except Exception as e:
        logger.warning(f"FII signal computation failed: {e}")

    return result
