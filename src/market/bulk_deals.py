"""NSE bulk and block deals — daily institutional activity.

Fetches today's bulk deals (≥0.5% equity traded) and block deals from NSE.
Daily cache. Used to flag BUY signals with institutional activity.

Fields per deal: symbol, client_name, buy_sell, qty, price, date.
"""

import logging
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Optional

logger = logging.getLogger(__name__)

_CACHE_KEY = "bulk_deals"
_CACHE_TTL = 86400  # 1 day


@dataclass
class Deal:
    symbol: str
    scrip_name: str
    client_name: str
    buy_sell: str       # "BUY" or "SELL"
    qty: int
    price: float
    deal_type: str      # "bulk" or "block"
    deal_date: str = ""


@dataclass
class DailyDeals:
    bulk: list[Deal] = field(default_factory=list)
    block: list[Deal] = field(default_factory=list)
    as_of: str = ""

    def buys_for(self, symbol: str) -> list[Deal]:
        """Return all BUY deals for a symbol (both bulk and block)."""
        sym = symbol.upper().replace(".NS", "").replace(".BO", "")
        return [d for d in self.bulk + self.block if d.symbol == sym and d.buy_sell == "BUY"]

    def all_buy_symbols(self) -> set[str]:
        return {d.symbol for d in self.bulk + self.block if d.buy_sell == "BUY"}


def fetch_deals() -> DailyDeals:
    """Return today's bulk + block deals. Daily cache."""
    cached = _load_cache()
    if cached is not None:
        return cached
    deals = _fetch_live()
    _save_cache(deals)
    return deals


def _fetch_live() -> DailyDeals:
    import tempfile
    try:
        from nse import NSE
        n = NSE(tempfile.gettempdir())

        today = datetime.now()
        # Fetch last 2 days to handle weekends/holidays
        fromdate = today - timedelta(days=2)

        def _latest_date(raw: list) -> str:
            dates = [item.get("BD_DT_DATE", "") for item in raw if isinstance(item, dict)]
            return max(dates, default="") if dates else ""

        bulk_raw = n.bulkdeals("bulk_deals", fromdate, today)
        block_raw = n.bulkdeals("block_deals", fromdate, today)

        bulk_date = _latest_date(bulk_raw)
        block_date = _latest_date(block_raw)

        def _parse(raw: list, deal_type: str, filter_date: str) -> list[Deal]:
            deals = []
            for item in raw:
                if not isinstance(item, dict):
                    continue
                if filter_date and item.get("BD_DT_DATE", "") != filter_date:
                    continue
                sym = item.get("BD_SYMBOL", "").upper().strip()
                if not sym:
                    continue
                try:
                    deals.append(Deal(
                        symbol=sym,
                        scrip_name=item.get("BD_SCRIP_NAME", ""),
                        client_name=item.get("BD_CLIENT_NAME", ""),
                        buy_sell=item.get("BD_BUY_SELL", "").upper(),
                        qty=int(item.get("BD_QTY_TRD", 0)),
                        price=float(item.get("BD_TP_WATP", 0)),
                        deal_type=deal_type,
                        deal_date=item.get("BD_DT_DATE", ""),
                    ))
                except Exception:
                    continue
            return deals

        return DailyDeals(
            bulk=_parse(bulk_raw, "bulk", bulk_date),
            block=_parse(block_raw, "block", block_date),
            as_of=date.today().isoformat(),
        )

    except Exception as e:
        logger.debug("Bulk deals fetch failed: %s", e)
        return DailyDeals(as_of=date.today().isoformat())


def _load_cache() -> Optional[DailyDeals]:
    from src.storage.cache_store import cache_store
    data = cache_store.get(_CACHE_KEY, _CACHE_TTL)
    if data is None or data.get("date") != date.today().isoformat():
        return None
    return DailyDeals(
        bulk=[Deal(**d) for d in data.get("bulk", [])],
        block=[Deal(**d) for d in data.get("block", [])],
        as_of=data.get("date", ""),
    )


def _save_cache(deals: DailyDeals) -> None:
    from src.storage.cache_store import cache_store
    cache_store.set(_CACHE_KEY, {
        "date": deals.as_of,
        "bulk": [d.__dict__ for d in deals.bulk],
        "block": [d.__dict__ for d in deals.block],
    })
