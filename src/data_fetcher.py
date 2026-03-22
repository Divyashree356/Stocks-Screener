"""Data fetching layer for BTST Stock Screener.

Uses:
- nse library for index constituents (with 24hr file cache)
- yfinance for historical OHLCV data
"""

import os
import json
import logging
import shutil
from datetime import datetime, timedelta
from pathlib import Path
from typing import List, Optional, Dict

import pandas as pd
import yfinance as yf
import pytz

# Setup logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# yfinance cache handling
def clear_yfinance_cache():
    """Clear yfinance local cache to force fresh data fetch."""
    try:
        home_dir = os.path.expanduser("~")
        if not home_dir:
            logger.debug("Could not determine home directory")
            return False
        
        cache_dir = os.path.join(home_dir, ".cache", "py-yfinance")
        if os.path.exists(cache_dir):
            try:
                shutil.rmtree(cache_dir)
                os.makedirs(cache_dir, exist_ok=True)
                logger.info("Cleared yfinance cache")
                return True
            except Exception as e:
                logger.warning(f"Could not clear yfinance cache: {e}")
        return False
    except Exception as e:
        logger.debug(f"Error in clear_yfinance_cache: {e}")
        return False

# Set yfinance cache location to a valid directory (not None to avoid errors)
try:
    _home = os.path.expanduser("~")
    if _home:
        _cache_dir = os.path.join(_home, ".cache", "py-yfinance")
        os.makedirs(_cache_dir, exist_ok=True)
        yf.set_tz_cache_location(_cache_dir)
except Exception as e:
    logger.debug(f"Could not set yfinance cache location: {e}")


# Last-resort fallback: hardcoded Nifty 50 symbols (only used if NSE + cache both fail)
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
    """Fetch index constituent stocks using nse library.
    
    All index configuration lives in data/indices.json.
    Each index entry has:
      - "name": Display name (e.g., "Nifty 50")
      - "description": What this index contains
      - "nse_index_id": Official NSE index identifier (e.g., "NIFTY 50")
                        This is what NSE's API expects when you ask for constituents.
    
    Fallback chain:
      1. nse library (live fetch from NSE)
      2. Disk cache in data/cache/ (valid or expired)
      3. Hardcoded NIFTY50_FALLBACK_SYMBOLS (only for nifty50, last resort)
    """
    
    CACHE_DIR = Path("data/cache")
    INDICES_FILE = Path("data/indices.json")
    CACHE_TTL_HOURS = 24
    
    def __init__(self):
        self.CACHE_DIR.mkdir(parents=True, exist_ok=True)
        self.nse_client = None
        self.indices_config = None
    
    def load_nse_client(self):
        """Initialize NSE client (lazy — only when first needed)."""
        if self.nse_client is None:
            try:
                from nse import NSE
                self.nse_client = NSE(str(self.CACHE_DIR))
            except ImportError:
                logger.error("nse library not installed. Run: pip install nse")
                raise
        return self.nse_client
    
    def get_cache_path(self, index_name: str) -> Path:
        """Get cache file path for an index."""
        return self.CACHE_DIR / f"{index_name.lower()}_constituents.json"
    
    def is_cache_valid(self, index_name: str) -> bool:
        """Check if cache exists and is less than 24 hours old."""
        cache_path = self.get_cache_path(index_name)
        if not cache_path.exists():
            return False
        
        try:
            with open(cache_path, 'r') as f:
                cache_data = json.load(f)
            
            cached_time = datetime.fromisoformat(cache_data.get('timestamp', '2000-01-01'))
            age = datetime.now() - cached_time
            
            return age < timedelta(hours=self.CACHE_TTL_HOURS)
        except (json.JSONDecodeError, ValueError):
            return False
    
    def load_from_cache(self, index_name: str) -> Optional[List[str]]:
        """Load symbols from local cache file."""
        cache_path = self.get_cache_path(index_name)
        
        try:
            with open(cache_path, 'r') as f:
                cache_data = json.load(f)
            
            symbols = cache_data.get('symbols', [])
            if symbols:
                logger.info(f"Loaded {len(symbols)} symbols from cache for {index_name}")
                return symbols
        except Exception as e:
            logger.warning(f"Failed to load cache for {index_name}: {e}")
        
        return None
    
    def save_to_cache(self, index_name: str, symbols: List[str]):
        """Save symbols to local cache file for future use."""
        cache_path = self.get_cache_path(index_name)
        
        cache_data = {
            'index': index_name,
            'symbols': symbols,
            'timestamp': datetime.now().isoformat(),
            'count': len(symbols)
        }
        
        try:
            with open(cache_path, 'w') as f:
                json.dump(cache_data, f, indent=2)
            logger.info(f"Saved {len(symbols)} symbols to cache for {index_name}")
        except Exception as e:
            logger.warning(f"Failed to save cache for {index_name}: {e}")
    
    def load_indices_config(self) -> dict:
        """Load index configuration from data/indices.json.
        
        To add a new index, edit data/indices.json — no code changes needed.
        Each entry needs at minimum: {"nse_index_id": "NIFTY 50"}
        """
        if self.indices_config is not None:
            return self.indices_config
        
        try:
            with open(self.INDICES_FILE, 'r') as f:
                self.indices_config = json.load(f)
                return self.indices_config
        except FileNotFoundError:
            logger.error(f"Index config not found: {self.INDICES_FILE}")
            return {}
        except json.JSONDecodeError as e:
            logger.error(f"Invalid JSON in {self.INDICES_FILE}: {e}")
            return {}
    
    def get_index_symbols(self, index_name: str = "nifty50") -> List[str]:
        """Fetch constituent symbols for a given NSE index.
        
        Fallback chain:
        1. nse library — live fetch from NSE using nse_index_id from data/indices.json
        2. Disk cache — load from data/cache/ (valid or expired)
        3. Hardcoded Nifty 50 — NIFTY50_FALLBACK_SYMBOLS (only for nifty50)
        
        Args:
            index_name: Index key like 'nifty50', 'nifty100', etc.
        
        Returns:
            List of stock symbols with .NS suffix
        """
        # Normalize index name
        index_key = index_name.lower().replace(" ", "").replace("_", "").replace("-", "")
        
        # Validate index exists in config
        indices_config = self.load_indices_config()
        if index_key not in indices_config:
            available = ', '.join(indices_config.keys()) if indices_config else "none (check data/indices.json)"
            logger.error(f"Unknown index: {index_key}. Available: {available}")
            return []
        
        # 1. Try nse library first (live data)
        try:
            nse_index_id = indices_config[index_key].get("nse_index_id")
            if nse_index_id:
                symbols = self.fetch_from_nse(nse_index_id)
                if symbols:
                    self.save_to_cache(index_key, symbols)
                    return symbols
        except Exception as e:
            logger.warning(f"NSE library failed for {index_key}: {e}, using cache")
        
        # 2. Try disk cache (valid or expired)
        cached = self.load_from_cache(index_key)
        if cached:
            cache_status = "valid" if self.is_cache_valid(index_key) else "expired"
            logger.warning(f"Using {cache_status} cache for {index_key}")
            return cached
        
        # 3. Last resort: hardcoded fallback (only for nifty50)
        if index_key == "nifty50":
            logger.warning(f"Cache missing for {index_key}, using hardcoded fallback")
            return NIFTY50_FALLBACK_SYMBOLS.copy()
        
        logger.error(f"No data available for {index_key}. NSE failed, no cache, no fallback.")
        return []
    
    def fetch_from_nse(self, nse_index_name: str) -> Optional[List[str]]:
        """Fetch symbols from NSE using the nse library.
        
        Args:
            nse_index_name: Official NSE index name like "NIFTY 50", "NIFTY BANK"
        """
        nse = self.load_nse_client()
        result = nse.listEquityStocksByIndex(nse_index_name)
        
        if not result or 'data' not in result:
            return None
        
        stocks = result['data']
        symbols = []
        
        for stock in stocks:
            symbol = stock.get('symbol')
            # Skip the index itself, keep only constituent stocks
            if symbol and symbol != nse_index_name:
                # Ensure .NS suffix for Yahoo Finance compatibility
                if not symbol.endswith('.NS'):
                    symbol = f"{symbol}.NS"
                symbols.append(symbol)
        
        if symbols:
            logger.info(f"Fetched {len(symbols)} symbols from NSE for {nse_index_name}")
            return symbols
        
        return None
    
    def get_available_indices(self) -> List[str]:
        """Return list of supported index keys from data/indices.json."""
        return list(self.load_indices_config().keys())
    
    def get_index_info(self) -> dict:
        """Return full index info for display purposes."""
        return self.load_indices_config()
    
    def classify_market_cap(self, symbol: str) -> str:
        """Classify a stock as large_cap, mid_cap, or small_cap based on index membership.
        
        Classification logic:
          - Symbol in Nifty 100        → "large_cap"
          - Symbol in Nifty Midcap 150 → "mid_cap"
          - Anything else              → "small_cap"
        
        Uses cached index data (no extra network calls if cache is warm).
        
        Args:
            symbol: Stock symbol (with or without .NS/.BO suffix)
        
        Returns:
            "large_cap", "mid_cap", or "small_cap"
        """
        # Strip exchange suffix for comparison
        clean = symbol.replace('.NS', '').replace('.BO', '').upper()
        
        # Fetch Nifty 100 constituents (uses cache)
        nifty100 = self.get_index_symbols("nifty100")
        nifty100_clean = {s.replace('.NS', '').replace('.BO', '').upper() for s in nifty100}
        
        if clean in nifty100_clean:
            return "large_cap"
        
        # Fetch Nifty Midcap 150 constituents (uses cache)
        midcap150 = self.get_index_symbols("niftymidcap150")
        midcap150_clean = {s.replace('.NS', '').replace('.BO', '').upper() for s in midcap150}
        
        if clean in midcap150_clean:
            return "mid_cap"
        
        return "small_cap"


def check_data_freshness(df: pd.DataFrame, symbol: str) -> dict:
    """
    Check how fresh the fetched data is.
    Returns freshness info and warning if stale.
    """
    if df is None or df.empty:
        return {
            "is_fresh": False,
            "last_date": None,
            "hours_old": None,
            "warning": f"No data available for {symbol}"
        }
    
    last_date = df.index[-1]
    
    # Convert to timezone-aware datetime
    now_ist = datetime.now(pytz.timezone("Asia/Kolkata"))
    
    if hasattr(last_date, 'tzinfo') and last_date.tzinfo:
        last_date_ist = last_date.astimezone(pytz.timezone("Asia/Kolkata"))
    else:
        last_date_ist = pytz.timezone("Asia/Kolkata").localize(
            pd.Timestamp(last_date).to_pydatetime()
        )
    
    hours_old = (now_ist - last_date_ist).total_seconds() / 3600
    
    # Data is stale if:
    # - More than 30 hours old on a weekday (missed today's candle)
    # - More than 72 hours old on weekend
    is_weekend = now_ist.weekday() >= 5
    stale_threshold = 72 if is_weekend else 30
    is_stale = hours_old > stale_threshold
    
    warning = None
    if is_stale and not is_weekend:
        warning = (f"⚠ Data may be stale — last candle: "
                  f"{last_date_ist.strftime('%d %b %Y %H:%M IST')} "
                  f"({hours_old:.0f} hours ago)")
    
    return {
        "is_fresh": not is_stale,
        "last_date": last_date_ist.strftime("%d %b %Y"),
        "last_time": last_date_ist.strftime("%H:%M IST"),
        "hours_old": round(hours_old, 1),
        "warning": warning
    }


class StockDataFetcher:
    """Fetch historical OHLCV data using yfinance."""
    
    def __init__(self):
        self.cache = {}
        self.cache_ttl_seconds = 60  # 1 minute for OHLCV data (more aggressive)
    
    def fetch_ohlcv(
        self,
        symbols: List[str],
        period: str = "6mo",
        interval: str = "1d",
        force_fresh: bool = False
    ) -> pd.DataFrame:
        """Fetch historical OHLCV data for multiple symbols.
        
        Args:
            symbols: List of stock symbols (with or without .NS suffix)
            period: Data period (1d, 5d, 1mo, 3mo, 6mo, 1y, 2y, 5y, 10y, ytd, max)
            interval: Data interval (1m, 2m, 5m, 15m, 30m, 60m, 90m, 1h, 1d, 5d, 1wk, 1mo, 3mo)
            force_fresh: If True, bypass cache and force fresh fetch
        
        Returns:
            DataFrame with OHLCV data, indexed by date
        """
        # Clear cache if force_fresh requested
        if force_fresh:
            clear_yfinance_cache()
            self.cache = {}  # Clear memory cache too
        
        all_data = []
        
        for symbol in symbols:
            # Ensure .NS suffix for NSE stocks (but never for index symbols like ^NSEI)
            if not symbol.startswith("^") and not symbol.endswith(('.NS', '.BO')):
                symbol = f"{symbol}.NS"
            
            try:
                df = self._fetch_single_ohlcv(symbol, period, interval, force_fresh)
                if not df.empty:
                    df['symbol'] = symbol
                    all_data.append(df)
            except Exception as e:
                logger.warning(f"Failed to fetch {symbol}: {e}")
        
        if not all_data:
            return pd.DataFrame()
        
        combined = pd.concat(all_data, ignore_index=False)
        return combined
    
    def _fetch_single_ohlcv(
        self,
        symbol: str,
        period: str,
        interval: str,
        force_fresh: bool = False
    ) -> pd.DataFrame:
        """Fetch OHLCV for a single symbol with caching."""
        cache_key = f"{symbol}_{period}_{interval}"
        
        # Check memory cache (unless force_fresh)
        if not force_fresh and cache_key in self.cache:
            cached_time, cached_data = self.cache[cache_key]
            if datetime.now() - cached_time < timedelta(seconds=self.cache_ttl_seconds):
                return cached_data
        
        # Fetch from yfinance with better parameters for fresh data
        ticker = yf.Ticker(symbol)
        
        # Clear ticker cache by accessing metadata first (forces refresh)
        try:
            _ = ticker.history_metadata
        except:
            pass
        
        df = ticker.history(
            period=period,
            interval=interval,
            auto_adjust=True,
            actions=False,
            raise_errors=False
        )
        
        if not df.empty:
            # Cache in memory
            self.cache[cache_key] = (datetime.now(), df)
        
        return df
    
    def fetch_single_stock_info(self, symbol: str, force_fresh: bool = False) -> Optional[dict]:
        """Fetch current info for a single stock."""
        if not symbol.startswith("^") and not symbol.endswith(('.NS', '.BO')):
            symbol = f"{symbol}.NS"
        
        try:
            ticker = yf.Ticker(symbol)
            
            # Force refresh if requested
            if force_fresh:
                try:
                    _ = ticker.history_metadata
                except:
                    pass
            
            info = ticker.info
            return {
                'symbol': symbol,
                'name': info.get('longName') or info.get('shortName'),
                'current_price': info.get('currentPrice') or info.get('regularMarketPrice'),
                'previous_close': info.get('previousClose'),
                'open': info.get('open'),
                'day_high': info.get('dayHigh'),
                'day_low': info.get('dayLow'),
                'volume': info.get('volume'),
                'market_cap': info.get('marketCap'),
                'pe_ratio': info.get('trailingPE'),
                'sector': info.get('sector'),
                'industry': info.get('industry'),
            }
        except Exception as e:
            logger.warning(f"Failed to fetch info for {symbol}: {e}")
            return None
