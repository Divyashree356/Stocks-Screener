"""Index fetching - fetch index constituents from NSE."""

import json
import logging
from datetime import datetime, timedelta
from pathlib import Path
from typing import List, Optional

logger = logging.getLogger(__name__)

# Last-resort fallback: hardcoded Nifty 50 symbols
NIFTY50_FALLBACK_SYMBOLS = [
    "RELIANCE.NS", "TCS.NS", "HDFCBANK.NS", "INFY.NS", "ICICIBANK.NS",
    "HINDUNILVR.NS", "ITC.NS", "SBIN.NS", "BHARTIARTL.NS", "KOTAKBANK.NS",
    "LT.NS", "AXISBANK.NS", "ASIANPAINT.NS", "MARUTI.NS", "BAJFINANCE.NS",
    "TITAN.NS", "HCLTECH.NS", "WIPRO.NS", "NESTLEIND.NS", "ULTRACEMCO.NS",
    "SUNPHARMA.NS", "POWERGRID.NS", "NTPC.NS", "COALINDIA.NS", "ONGC.NS",
    "TATAMOTORS.NS", "BAJAJFINSV.NS", "ADANIENT.NS", "ADANIPORTS.NS", "BAJAJ-AUTO.NS",
    "JSWSTEEL.NS", "TATASTEEL.NS", "INDIGO.NS", "DRREDDY.NS", "CIPLA.NS",
    "EICHERMOT.NS", "APOLLOHOSP.NS", "TRENT.NS", "TATACONSUM.NS", "HDFCLIFE.NS",
    "GRASIM.NS", "TECHM.NS", "SBILIFE.NS", "SHRIRAMFIN.NS", "BEL.NS",
    "HINDALCO.NS", "JIOFIN.NS", "MAXHEALTH.NS", "ETERNAL.NS", "TMPV.NS",
]


class IndexFetcher:
    """Fetch index constituent stocks using nse library."""

    CACHE_DIR = Path("data/cache")
    INDICES_FILE = Path("data/indices.json")
    CACHE_TTL_HOURS = 24

    def __init__(self):
        self.CACHE_DIR.mkdir(parents=True, exist_ok=True)
        self.nse_client = None
        self.indices_config = None

    def load_nse_client(self):
        """Initialize NSE client (lazy)."""
        if self.nse_client is None:
            try:
                from nse import NSE

                self.nse_client = NSE(str(self.CACHE_DIR))
            except ImportError:
                logger.error("nse library not installed. Run: pip install nse")
                raise
        return self.nse_client

    def get_cache_path(self, index_name: str) -> Path:
        return self.CACHE_DIR / f"{index_name.lower()}_constituents.json"

    def is_cache_valid(self, index_name: str) -> bool:
        cache_path = self.get_cache_path(index_name)
        if not cache_path.exists():
            return False

        try:
            with open(cache_path, "r") as f:
                cache_data = json.load(f)

            cached_time = datetime.fromisoformat(
                cache_data.get("timestamp", "2000-01-01")
            )
            age = datetime.now() - cached_time

            return age < timedelta(hours=self.CACHE_TTL_HOURS)
        except (json.JSONDecodeError, ValueError):
            return False

    def load_from_cache(self, index_name: str) -> Optional[List[str]]:
        cache_path = self.get_cache_path(index_name)

        try:
            with open(cache_path, "r") as f:
                cache_data = json.load(f)

            symbols = cache_data.get("symbols", [])
            if symbols:
                logger.info(f"Loaded {len(symbols)} symbols from cache for {index_name}")
                return symbols
        except Exception as e:
            logger.warning(f"Failed to load cache for {index_name}: {e}")

        return None

    def save_to_cache(self, index_name: str, symbols: List[str]):
        cache_path = self.get_cache_path(index_name)

        cache_data = {
            "index": index_name,
            "symbols": symbols,
            "timestamp": datetime.now().isoformat(),
            "count": len(symbols),
        }

        try:
            with open(cache_path, "w") as f:
                json.dump(cache_data, f, indent=2)
            logger.info(f"Saved {len(symbols)} symbols to cache for {index_name}")
        except Exception as e:
            logger.warning(f"Failed to save cache for {index_name}: {e}")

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