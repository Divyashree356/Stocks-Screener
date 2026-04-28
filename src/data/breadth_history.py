"""Historical market breadth — % of Nifty50 stocks above SMA20 per trading day."""

import logging
from datetime import date
from typing import Optional

from src.market.breadth import BREADTH_WEAK_THRESHOLD, BREADTH_VERY_WEAK_THRESHOLD, BREADTH_PENALTY_WEAK, BREADTH_PENALTY_VERY_WEAK

logger = logging.getLogger(__name__)


def store_breadth(trade_date: date, pct: float) -> None:
    """Store breadth % for a trading day (no-op if already stored)."""
    from src.storage.database import get_db
    try:
        conn = get_db()
        with conn:
            conn.execute(
                "INSERT OR IGNORE INTO breadth_history (date, pct_above_sma20) VALUES (?, ?)",
                (trade_date.isoformat(), round(pct, 2)),
            )
        conn.close()
    except Exception as e:
        logger.debug(f"store_breadth failed {trade_date}: {e}")


def get_historical_breadth_penalty(trade_date: date) -> tuple[int, Optional[str]]:
    """Return (confidence_penalty, reason) for a trading day from stored breadth history.

    Returns (0, None) if no data stored for that date or breadth is healthy.
    """
    from src.storage.database import get_db
    try:
        conn = get_db()
        row = conn.execute(
            "SELECT pct_above_sma20 FROM breadth_history WHERE date = ?",
            (trade_date.isoformat(),),
        ).fetchone()
        conn.close()
        if row is None:
            return 0, None
        pct = float(row[0])
        if pct < BREADTH_VERY_WEAK_THRESHOLD:
            return BREADTH_PENALTY_VERY_WEAK, f"Very weak breadth: {pct:.0f}% above SMA20"
        elif pct < BREADTH_WEAK_THRESHOLD:
            return BREADTH_PENALTY_WEAK, f"Weak breadth: {pct:.0f}% above SMA20"
        return 0, None
    except Exception as e:
        logger.debug(f"get_historical_breadth_penalty failed {trade_date}: {e}")
        return 0, None
