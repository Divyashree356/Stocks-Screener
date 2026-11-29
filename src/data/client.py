"""Stock data client for BTST Stock Screener.

Uses:
- data_fetcher.IndexFetcher for index constituents (single source of truth)
- yfinance for stock price data and historical OHLCV
"""

import logging
from typing import List, Optional
from datetime import date, datetime, timedelta
import yfinance as yf
import pandas as pd
from src.core.models import Stock, StockList, SearchResult
from src.data import IndexFetcher, StockDataFetcher, clear_yfinance_cache

logger = logging.getLogger(__name__)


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
    
    def fetch_stock_fast(self, symbol: str, meta: Optional[dict] = None) -> Optional[Stock]:
        """Lightweight fetch using fast_info only + pre-fetched sector/industry meta.

        Skips ticker.info (heavy, rate-limited). Use during bulk scan where
        fetch_meta_bulk has already populated sector/industry in DB cache.
        volume_spike is omitted — scoring falls back to df-based Volume_Spike.
        """
        if not symbol.endswith((".NS", ".BO")):
            symbol = f"{symbol}.NS"
        meta = meta or {}
        try:
            fi = yf.Ticker(symbol).fast_info
            current_price = fi.last_price
            previous_close = fi.previous_close
            if not current_price or not previous_close:
                return None
            change = current_price - previous_close
            change_percent = (change / previous_close) * 100
            try:
                day_high = fi.day_high or 0
                day_low = fi.day_low or 0
                open_price = fi.open or 0
            except Exception:
                day_high = day_low = open_price = 0
            try:
                market_cap = fi.market_cap
            except Exception:
                market_cap = None
            try:
                volume = fi.last_volume or 0
            except Exception:
                volume = 0
            exchange = "NSE" if symbol.endswith(".NS") else "BSE"
            return Stock(
                symbol=symbol,
                company_name=meta.get("long_name") or symbol,
                exchange=exchange,
                current_price=current_price,
                previous_close=previous_close,
                open_price=open_price,
                day_high=day_high,
                day_low=day_low,
                change=change,
                change_percent=change_percent,
                volume=volume,
                avg_volume_20d=None,
                volume_spike=None,
                market_cap=market_cap,
                pe_ratio=None,
                sector=meta.get("sector"),
                industry=meta.get("industry"),
                timestamp=datetime.now(),
            )
        except Exception as e:
            logger.debug(f"fetch_stock_fast failed {symbol}: {e}")
            return None

    def fetch_meta_bulk(self, symbols: List[str]) -> dict:
        """Fetch static metadata (sector, industry, shares, earnings) for symbols.

        Reads from stock_meta DB cache (today's date). Falls back to yfinance API
        for misses, then writes results back. Subsequent calls same day are instant.
        Returns dict: symbol → {sector, industry, shares_outstanding, long_name, earnings_date}
        """
        from concurrent.futures import ThreadPoolExecutor, as_completed
        from src.storage.database import get_db

        today = date.today().isoformat()
        result: dict = {}

        # 1. Bulk read from DB — one query for all symbols
        conn = get_db()
        try:
            placeholders = ",".join("?" * len(symbols))
            rows = conn.execute(
                f"SELECT symbol, shares_outstanding, sector, industry, long_name, earnings_date "
                f"FROM stock_meta WHERE cache_date = ? AND symbol IN ({placeholders})",
                [today] + list(symbols),
            ).fetchall()
            for row in rows:
                result[row["symbol"]] = {
                    "shares_outstanding": row["shares_outstanding"],
                    "sector": row["sector"],
                    "industry": row["industry"],
                    "long_name": row["long_name"],
                    "earnings_date": row["earnings_date"],
                }
        finally:
            conn.close()

        misses = [s for s in symbols if s not in result]
        if not misses:
            return result

        # 2. Fetch misses in parallel (raised workers — pure IO)
        def _fetch_one(sym):
            try:
                ticker = yf.Ticker(sym)
                info = ticker.info or {}
                shares = None
                try:
                    shares = ticker.fast_info.shares
                except Exception:
                    shares = info.get("sharesOutstanding")

                earnings_date = None
                try:
                    cal = ticker.calendar
                    if cal:
                        today_d = date.today()
                        future = []
                        for d in (cal.get("Earnings Date") or []):
                            try:
                                d_norm = d.date() if isinstance(d, datetime) else d
                                if isinstance(d_norm, date) and d_norm >= today_d:
                                    future.append(d_norm)
                            except Exception:
                                pass
                        if future:
                            earnings_date = min(future).isoformat()
                except Exception:
                    pass

                return sym, {
                    "shares_outstanding": shares,
                    "sector": info.get("sector"),
                    "industry": info.get("industry"),
                    "long_name": info.get("longName") or info.get("shortName"),
                    "earnings_date": earnings_date,
                }
            except Exception as e:
                logger.debug(f"Meta fetch failed {sym}: {e}")
                return sym, {}

        fetched: dict = {}
        with ThreadPoolExecutor(max_workers=10) as executor:
            futures = {executor.submit(_fetch_one, sym): sym for sym in misses}
            for future in as_completed(futures):
                sym, meta = future.result()
                # only store real fetches — {} or all-None (rate-limited yfinance) = retry next run
                if meta and any(v is not None for v in meta.values()):
                    fetched[sym] = meta
                result[sym] = meta

        # 3. Write successful fetches back to DB (failures excluded — not poisoning daily cache)
        if fetched:
            conn = get_db()
            try:
                with conn:
                    conn.executemany(
                        """INSERT OR REPLACE INTO stock_meta
                           (symbol, shares_outstanding, sector, industry, long_name, earnings_date, cache_date)
                           VALUES (?, ?, ?, ?, ?, ?, ?)""",
                        [
                            (sym, m.get("shares_outstanding"), m.get("sector"),
                             m.get("industry"), m.get("long_name"), m.get("earnings_date"), today)
                            for sym, m in fetched.items()
                        ],
                    )
            finally:
                conn.close()

        return result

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