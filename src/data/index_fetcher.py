"""Index fetching - fetch index constituents from NSE."""

import json
import logging
from datetime import datetime, timedelta
from pathlib import Path
from typing import List, Optional

logger = logging.getLogger(__name__)

# Last-resort fallback: hardcoded Nifty 50 symbols (NSE list as of 2026-11-16 — refresh on
# index rebalances in Mar/Sep; live fetch + 7d cache normally make this unused)
NIFTY50_FALLBACK_SYMBOLS = [
    "ADANIENT.NS", "ADANIPORTS.NS", "APOLLOHOSP.NS", "ASIANPAINT.NS", "AXISBANK.NS",
    "BAJAJ-AUTO.NS", "BAJAJFINSV.NS", "BAJFINANCE.NS", "BEL.NS", "BHARTIARTL.NS",
    "BSE.NS", "CIPLA.NS", "COALINDIA.NS", "DRREDDY.NS", "EICHERMOT.NS",
    "ETERNAL.NS", "GRASIM.NS", "HCLTECH.NS", "HDFCBANK.NS", "HDFCLIFE.NS",
    "HINDALCO.NS", "HINDUNILVR.NS", "ICICIBANK.NS", "INDIGO.NS", "INFY.NS",
    "ITC.NS", "JIOFIN.NS", "JSWSTEEL.NS", "KOTAKBANK.NS", "LT.NS",
    "M&M.NS", "MARUTI.NS", "MAXHEALTH.NS", "NESTLEIND.NS", "NTPC.NS",
    "ONGC.NS", "POWERGRID.NS", "RELIANCE.NS", "SBILIFE.NS", "SBIN.NS",
    "SHRIRAMFIN.NS", "SUNPHARMA.NS", "TATACONSUM.NS", "TATASTEEL.NS", "TCS.NS",
    "TECHM.NS", "TITAN.NS", "TMPV.NS", "TRENT.NS", "ULTRACEMCO.NS",
]


class IndexFetcher:
    """Fetch index constituent stocks using nse library."""

    _NSE_CACHE_DIR = Path("data/cache")  # NSE library needs a real dir for cookie storage
    INDICES_FILE = Path("data/indices.json")
    CACHE_TTL_HOURS = 168  # 7 days — index constituents change weekly at most

    def __init__(self):
        self._NSE_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        self.nse_client = None
        self.indices_config = None

    def load_nse_client(self):
        """Initialize NSE client (lazy)."""
        if self.nse_client is None:
            try:
                from nse import NSE
                self.nse_client = NSE(str(self._NSE_CACHE_DIR))
            except ImportError:
                logger.error("nse library not installed. Run: pip install nse")
                raise
        return self.nse_client

    def _cache_key(self, index_name: str) -> str:
        return f"constituents:{index_name.lower()}"

    def is_cache_valid(self, index_name: str) -> bool:
        from src.storage.cache_store import cache_store
        return cache_store.get(self._cache_key(index_name), self.CACHE_TTL_HOURS * 3600) is not None

    def load_from_cache(self, index_name: str) -> Optional[List[str]]:
        from src.storage.cache_store import cache_store
        data = cache_store.get(self._cache_key(index_name), self.CACHE_TTL_HOURS * 3600)
        if data is None:
            return None
        symbols = data.get("symbols", [])
        if symbols:
            logger.info(f"Loaded {len(symbols)} symbols from cache for {index_name}")
        return symbols or None

    def save_to_cache(self, index_name: str, symbols: List[str]):
        from src.storage.cache_store import cache_store
        cache_store.set(self._cache_key(index_name), {
            "index": index_name,
            "symbols": symbols,
            "count": len(symbols),
        })
        logger.info(f"Saved {len(symbols)} symbols to cache for {index_name}")

    def _load_stale_cache(self, index_name: str) -> Optional[List[str]]:
        """Load cached constituents ignoring TTL — last resort when NSE is unreachable."""
        from src.storage.cache_store import cache_store
        data = cache_store.get(self._cache_key(index_name), 365 * 24 * 3600)
        if data is None:
            return None
        symbols = data.get("symbols", [])
        return symbols or None

    def load_indices_config(self) -> dict:
        if self.indices_config is not None:
            return self.indices_config

        try:
            with open(self.INDICES_FILE, "r") as f:
                self.indices_config = json.load(f)
                return self.indices_config
        except FileNotFoundError:
            logger.error(f"Index config not found: {self.INDICES_FILE}")
            return {}
        except json.JSONDecodeError as e:
            logger.error(f"Invalid JSON in {self.INDICES_FILE}: {e}")
            return {}

    def get_index_symbols(self, index_name: str = "nifty50") -> List[str]:
        index_key = index_name.lower().replace(" ", "").replace("_", "").replace("-", "")

        indices_config = self.load_indices_config()
        if index_key not in indices_config:
            available = (
                ", ".join(indices_config.keys())
                if indices_config
                else "none (check data/indices.json)"
            )
            logger.error(f"Unknown index: {index_key}. Available: {available}")
            return []

        try:
            nse_index_id = indices_config[index_key].get("nse_index_id")
            if nse_index_id:
                symbols = self.fetch_from_nse(nse_index_id)
                if symbols:
                    self.save_to_cache(index_key, symbols)
                    return symbols
        except Exception as e:
            logger.warning(f"NSE library failed for {index_key}: {e}, using cache")

        cached = self.load_from_cache(index_key)
        if cached:
            cache_status = "valid" if self.is_cache_valid(index_key) else "expired"
            logger.warning(f"Using {cache_status} cache for {index_key}")
            return cached

        # TTL expired but stale data still beats failing — index constituents change quarterly
        stale = self._load_stale_cache(index_key)
        if stale:
            logger.warning(f"Using stale cache for {index_key} (NSE down, constituents change rarely)")
            return stale

        if index_key == "nifty50":
            logger.warning(f"Cache missing for {index_key}, using hardcoded fallback")
            return NIFTY50_FALLBACK_SYMBOLS.copy()

        logger.error(
            f"No data available for {index_key}. NSE failed, no cache, no fallback."
        )
        return []

    def fetch_from_nse(self, nse_index_name: str) -> Optional[List[str]]:
        nse = self.load_nse_client()
        result = nse.listEquityStocksByIndex(nse_index_name)

        if not result or "data" not in result:
            return None

        stocks = result["data"]
        symbols = []

        for stock in stocks:
            symbol = stock.get("symbol")
            if symbol and symbol != nse_index_name:
                if not symbol.endswith(".NS"):
                    symbol = f"{symbol}.NS"
                symbols.append(symbol)

        if symbols:
            logger.info(f"Fetched {len(symbols)} symbols from NSE for {nse_index_name}")
            return symbols

        return None

    def get_available_indices(self) -> List[str]:
        return list(self.load_indices_config().keys())

    def get_index_info(self) -> dict:
        return self.load_indices_config()

    def classify_market_cap(self, symbol: str) -> str:
        """Classify stock as large_cap, mid_cap, or small_cap."""
        clean = symbol.replace(".NS", "").replace(".BO", "").upper()

        nifty100 = self.get_index_symbols("nifty100")
        nifty100_clean = {
            s.replace(".NS", "").replace(".BO", "").upper() for s in nifty100
        }

        if clean in nifty100_clean:
            return "large_cap"

        midcap150 = self.get_index_symbols("niftymidcap150")
        midcap150_clean = {
            s.replace(".NS", "").replace(".BO", "").upper() for s in midcap150
        }

        if clean in midcap150_clean:
            return "mid_cap"

        return "small_cap"