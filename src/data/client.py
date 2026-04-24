"""Stock data client for BTST Stock Screener.

Uses:
- data_fetcher.IndexFetcher for index constituents (single source of truth)
- yfinance for stock price data and historical OHLCV
"""

from typing import List, Optional
from datetime import datetime, timedelta
import yfinance as yf
import pandas as pd
from src.core.models import Stock, StockList, SearchResult
from src.data import IndexFetcher, StockDataFetcher, clear_yfinance_cache


class StockClient:
    """Client for fetching stock data.
    
    Delegates index fetching to IndexFetcher (data_fetcher.py).
    Handles stock price data via yfinance.
    """
    
    def __init__(self):
        self.cache = {}
        self.cache_ttl = 300  # 5 minutes
        self.index_fetcher = IndexFetcher()
        self.stock_fetcher = StockDataFetcher()
    
    def _get_cache_key(self, symbol: str, period: str = "1d") -> str:
        """Generate cache key."""
        return f"{symbol}_{period}"
    
    def _is_cached(self, key: str) -> bool:
        """Check if data is cached and not expired."""
        if key not in self.cache:
            return False
        cached_time = self.cache[key]["timestamp"]
        return datetime.now() - cached_time < timedelta(seconds=self.cache_ttl)
    
    def _get_from_cache(self, key: str):
        """Get data from cache."""
        return self.cache[key]["data"]
    
    def _set_cache(self, key: str, data):
        """Set data in cache."""
        self.cache[key] = {
            "data": data,
            "timestamp": datetime.now()
        }
    
    def fetch_stock(self, symbol: str, period: str = "6mo", force_fresh: bool = False) -> Optional[Stock]:
        """Fetch stock data for a single symbol."""
        if not symbol.endswith((".NS", ".BO")):
            symbol = f"{symbol}.NS"
        
        cache_key = self._get_cache_key(symbol, period)
        
        # Clear cache if force_fresh requested
        if force_fresh:
            clear_yfinance_cache()
            self.cache = {}
        
        if not force_fresh and self._is_cached(cache_key):
            ticker_data = self._get_from_cache(cache_key)
        else:
            try:
                ticker = yf.Ticker(symbol)
                ticker_data = {
                    "info": ticker.info,
                    "fast_info": ticker.fast_info,
                }
                self._set_cache(cache_key, ticker_data)
            except Exception as e:
                print(f"Error fetching {symbol}: {e}")
                return None
        
        return self._parse_stock_data(symbol, ticker_data)
    
    def _parse_stock_data(self, symbol: str, data: dict) -> Optional[Stock]:
        """Parse Yahoo Finance data into Stock model."""
        try:
            info = data.get("info", {})
            fast_info = data.get("fast_info")

            # fast_info.last_price is more reliable for live price than info.currentPrice
            current_price = None
            if fast_info is not None:
                try:
                    current_price = fast_info.last_price
                except Exception:
                    pass
            if not current_price:
                current_price = info.get("currentPrice") or info.get("regularMarketPrice")

            previous_close = info.get("previousClose")
            if not previous_close and fast_info is not None:
                try:
                    previous_close = fast_info.previous_close
                except Exception:
                    pass
            
            if not current_price or not previous_close:
                return None
            
            change = current_price - previous_close
            change_percent = (change / previous_close) * 100
            
            volume = info.get("volume", 0)
            avg_volume = info.get("averageVolume", 0)
            volume_spike = volume / avg_volume if avg_volume > 0 else None
            
            exchange = "NSE" if symbol.endswith(".NS") else "BSE" if symbol.endswith(".BO") else "NSE"
            
            return Stock(
                symbol=symbol,
                company_name=info.get("longName") or info.get("shortName", symbol),
                exchange=exchange,
                current_price=current_price,
                previous_close=previous_close,
                open_price=info.get("open") or info.get("regularMarketOpen", 0),
                day_high=info.get("dayHigh") or info.get("regularMarketDayHigh", 0),
                day_low=info.get("dayLow") or info.get("regularMarketDayLow", 0),
                change=change,
                change_percent=change_percent,
                volume=volume,
                avg_volume_20d=avg_volume if avg_volume > 0 else None,
                volume_spike=volume_spike,
                market_cap=info.get("marketCap"),
                pe_ratio=info.get("trailingPE") or info.get("forwardPE"),
                sector=info.get("sector"),
                industry=info.get("industry"),
                timestamp=datetime.now()
            )
        except Exception as e:
            print(f"Error parsing data for {symbol}: {e}")
            return None
    
    def fetch_multiple(self, symbols: List[str], period: str = "6mo") -> StockList:
        """Fetch data for multiple stocks."""
        stocks = []
        for symbol in symbols:
            stock = self.fetch_stock(symbol, period)
            if stock:
                stocks.append(stock)
        
        return StockList(stocks=stocks, timestamp=datetime.now())
    
    def fetch_history(self, symbol: str, period: str = "6mo", force_fresh: bool = False) -> pd.DataFrame:
        """Fetch historical OHLCV data."""
        if not symbol.endswith((".NS", ".BO")):
            symbol = f"{symbol}.NS"
        
        # Clear cache if force_fresh requested
        if force_fresh:
            clear_yfinance_cache()
            self.stock_fetcher.cache = {}
        
        # Use StockDataFetcher which supports force_fresh
        df = self.stock_fetcher.fetch_ohlcv([symbol], period=period, interval="1d", force_fresh=force_fresh)
        
        # Return single symbol's data (remove symbol column if present)
        if not df.empty and 'symbol' in df.columns:
            df = df.drop('symbol', axis=1)
        
        return df
    
    def search_stocks(self, query: str) -> List[SearchResult]:
        """Search for stocks by company name."""
        try:
            ticker = yf.Ticker(query)
            info = ticker.info
            
            results = []
            if info and info.get("symbol"):
                results.append(SearchResult(
                    symbol=info.get("symbol"),
                    name=info.get("longName") or info.get("shortName", query),
                    exchange="NSE" if info.get("exchange") == "NSI" else "BSE",
                    sector=info.get("sector"),
                    industry=info.get("industry"),
                    match_score=1.0
                ))
            
            return results
        except Exception as e:
            print(f"Error searching for {query}: {e}")
            return []
    
    # --- Index methods (delegated to IndexFetcher) ---
    
    def get_index_stocks(self, index_name: str = "nifty50") -> List[str]:
        """Fetch stocks for a given NSE index. Delegates to IndexFetcher."""
        return self.index_fetcher.get_index_symbols(index_name)
    
    def get_available_indices(self) -> List[str]:
        """Return list of available index names from data/indices.json."""
        return self.index_fetcher.get_available_indices()
    
    def get_index_info(self) -> dict:
        """Return full index info for CLI display."""
        return self.index_fetcher.get_index_info()
    
    def get_nifty50_list(self) -> List[str]:
        """Get list of Nifty 50 stocks."""
        return self.index_fetcher.get_index_symbols("nifty50")
    
    def fetch_earnings_date(self, symbol: str):
        """Fetch next scheduled earnings date for a stock. Returns date or None."""
        return self.stock_fetcher.fetch_earnings_date(symbol)

    def get_default_watchlist(self) -> List[str]:
        """Get default watchlist for screening (Nifty 50)."""
        symbols = self.index_fetcher.get_index_symbols("nifty50")
        if not symbols:
            print("Could not fetch default watchlist. Use --symbols or --file to provide stocks.")
        return symbols