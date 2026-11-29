"""Stock data fetching - OHLCV via yfinance."""

import logging
import os
import shutil
from datetime import datetime, timedelta
from typing import List, Optional

import pandas as pd
import pytz
import yfinance as yf
from datetime import date

logger = logging.getLogger(__name__)

# Suppress yfinance noise (HTTP 404s, "possibly delisted", "1 Failed download")
logging.getLogger("yfinance").setLevel(logging.CRITICAL)
logging.getLogger("peewee").setLevel(logging.CRITICAL)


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


# Set yfinance cache location
try:
    _home = os.path.expanduser("~")
    if _home:
        _cache_dir = os.path.join(_home, ".cache", "py-yfinance")
        os.makedirs(_cache_dir, exist_ok=True)
        yf.set_tz_cache_location(_cache_dir)
except Exception as e:
    logger.debug(f"Could not set yfinance cache location: {e}")


def check_data_freshness(df: pd.DataFrame, symbol: str) -> dict:
    """Check how fresh the fetched data is."""
    if df is None or df.empty:
        return {
            "is_fresh": False,
            "last_date": None,
            "hours_old": None,
            "warning": f"No data available for {symbol}",
        }

    last_date = df.index[-1]
    now_ist = datetime.now(pytz.timezone("Asia/Kolkata"))

    if hasattr(last_date, "tzinfo") and last_date.tzinfo:
        last_date_ist = last_date.astimezone(pytz.timezone("Asia/Kolkata"))
    else:
        last_date_ist = pytz.timezone("Asia/Kolkata").localize(
            pd.Timestamp(last_date).to_pydatetime()
        )

    hours_old = (now_ist - last_date_ist).total_seconds() / 3600
    is_weekend = now_ist.weekday() >= 5
    stale_threshold = 72 if is_weekend else 30
    is_stale = hours_old > stale_threshold

    warning = None
    if is_stale and not is_weekend:
        warning = (
            f"⚠ Data may be stale — last candle: "
            f"{last_date_ist.strftime('%d %b %Y %H:%M IST')} "
            f"({hours_old:.0f} hours ago)"
        )

    return {
        "is_fresh": not is_stale,
        "last_date": last_date_ist.strftime("%d %b %Y"),
        "last_time": last_date_ist.strftime("%H:%M IST"),
        "hours_old": round(hours_old, 1),
        "warning": warning,
    }



def _fake_mask(df: pd.DataFrame) -> pd.Series:
    """Flat (O=H=L=C) + zero-volume bar = yfinance placeholder on an NSE holiday (P4-4d)."""
    return (
        (df["Volume"].fillna(0) == 0)
        & (df["High"] == df["Low"]) & (df["Open"] == df["Close"]) & (df["High"] == df["Close"])
    )


def drop_fake_bars(df: pd.DataFrame) -> pd.DataFrame:
    """Single-symbol frame without holiday placeholder bars."""
    if df is None or df.empty or not {"Open", "High", "Low", "Close", "Volume"} <= set(df.columns):
        return df
    return df[~_fake_mask(df)]


def blank_fake_bars(data: pd.DataFrame) -> pd.DataFrame:
    """Multi-symbol (MultiIndex columns) frame: set each symbol's placeholder rows to NaN."""
    if data is None or data.empty or not isinstance(data.columns, pd.MultiIndex):
        return drop_fake_bars(data)
    data = data.copy()
    for sym in data.columns.get_level_values(0).unique():
        sub = data[sym]
        if not {"Open", "High", "Low", "Close", "Volume"} <= set(sub.columns):
            continue
        mask = _fake_mask(sub)
        if mask.any():
            data.loc[mask, sym] = float("nan")
    return data


class StockDataFetcher:
    """Fetch historical OHLCV data using yfinance."""

    # OHLCV history cached 15min — aligns with yfinance's own 15-20min delay, so the cache
    # is never older than the source. Keeps the last bar fresh enough to source a Stock price
    # when per-symbol fast_info throttles (avoids silently dropping stocks).
    # Live/intraday fetches (period="5d", interval != "1d") still expire quickly.
    _HISTORY_TTL = 15 * 60    # 15 minutes — daily OHLCV history
    _LIVE_TTL    = 300         # 5 minutes — intraday / live price fetches

    def __init__(self):
        self.cache = {}

    def fetch_ohlcv(
        self,
        symbols: List[str],
        period: str = "6mo",
        interval: str = "1d",
        force_fresh: bool = False,
    ) -> pd.DataFrame:
        """Fetch historical OHLCV data for multiple symbols."""
        if force_fresh:
            self.cache = {}

        all_data = []

        for symbol in symbols:
            if not symbol.startswith("^") and not symbol.endswith((".NS", ".BO")):
                symbol = f"{symbol}.NS"

            try:
                df = self._fetch_single_ohlcv(symbol, period, interval, force_fresh)
                if not df.empty:
                    df["symbol"] = symbol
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
        force_fresh: bool = False,
    ) -> pd.DataFrame:
        cache_key = f"{symbol}_{period}_{interval}"
        ttl = self._HISTORY_TTL if interval == "1d" else self._LIVE_TTL

        if not force_fresh and cache_key in self.cache:
            cached_time, cached_data = self.cache[cache_key]
            if datetime.now() - cached_time < timedelta(seconds=ttl):
                return cached_data

        ticker = yf.Ticker(symbol)

        try:
            _ = ticker.history_metadata
        except:
            pass

        df = ticker.history(
            period=period,
            interval=interval,
            auto_adjust=True,
            actions=False,
            raise_errors=False,
        )
        if interval == "1d":
            df = drop_fake_bars(df)  # P4-4d: holiday placeholder bars

        if not df.empty:
            self.cache[cache_key] = (datetime.now(), df)

        return df

    def _fetch_sequential(self, symbols: List[str], period: str, result: dict) -> None:
        """Fetch symbols one-by-one and populate result + cache in-place."""
        for sym in symbols:
            df = self._fetch_single_ohlcv(sym, period, "1d")
            if not df.empty:
                self.cache[f"{sym}_{period}_1d"] = (datetime.now(), df)
                result[sym] = df

    def fetch_ohlcv_bulk(self, symbols: List[str], period: str = "3mo") -> dict:
        """Fetch OHLCV for many symbols in one yf.download() call.

        Returns dict mapping symbol → DataFrame. Much faster than sequential
        _fetch_single_ohlcv calls for large watchlists.
        """
        if not symbols:
            return {}

        # Check cache first — return cached entries, only download missing ones
        result = {}
        missing = []
        for sym in symbols:
            cache_key = f"{sym}_{period}_1d"
            if cache_key in self.cache:
                cached_time, cached_df = self.cache[cache_key]
                if datetime.now() - cached_time < timedelta(seconds=self._HISTORY_TTL):
                    result[sym] = cached_df
                    continue
            missing.append(sym)

        if not missing:
            return result

        try:
            data = yf.download(
                missing,
                period=period,
                interval="1d",
                auto_adjust=True,
                actions=False,
                progress=False,
                group_by="ticker",
                threads=True,
            )
        except Exception as e:
            logger.warning(f"Bulk OHLCV fetch failed, falling back to sequential: {e}")
            self._fetch_sequential(missing, period, result)
            return result

        if data is None or data.empty:
            return result

        if len(missing) == 1:
            sym = missing[0]
            # yf.download with group_by='ticker' always returns MultiIndex columns
            # even for a single symbol — slice by sym to get flat (field-only) columns
            try:
                df = drop_fake_bars(data[sym].dropna(subset=["Close"]))
            except KeyError:
                df = drop_fake_bars(data.dropna(subset=["Close"]))
            if not df.empty:
                self.cache[f"{sym}_{period}_1d"] = (datetime.now(), df)
                result[sym] = df
            return result

        failed = []
        for sym in missing:
            try:
                df = drop_fake_bars(data[sym].dropna(subset=["Close"]))
                if not df.empty:
                    self.cache[f"{sym}_{period}_1d"] = (datetime.now(), df)
                    result[sym] = df
                else:
                    failed.append(sym)
            except (KeyError, TypeError):
                failed.append(sym)

        if failed:
            logger.debug(f"Bulk miss for {len(failed)} symbols — sequential fallback")
            self._fetch_sequential(failed, period, result)

        return result

    def fetch_single_stock_info(self, symbol: str, force_fresh: bool = False) -> Optional[dict]:
        """Fetch current info for a single stock."""
        if not symbol.startswith("^") and not symbol.endswith((".NS", ".BO")):
            symbol = f"{symbol}.NS"

        try:
            ticker = yf.Ticker(symbol)

            if force_fresh:
                try:
                    _ = ticker.history_metadata
                except:
                    pass

            info = ticker.info
            return {
                "symbol": symbol,
                "name": info.get("longName") or info.get("shortName"),
                "current_price": info.get("currentPrice")
                or info.get("regularMarketPrice"),
                "previous_close": info.get("previousClose"),
                "open": info.get("open"),
                "day_high": info.get("dayHigh"),
                "day_low": info.get("dayLow"),
                "volume": info.get("volume"),
                "market_cap": info.get("marketCap"),
                "pe_ratio": info.get("trailingPE"),
                "sector": info.get("sector"),
                "industry": info.get("industry"),
            }
        except Exception as e:
            logger.warning(f"Failed to fetch info for {symbol}: {e}")
            return None

    def fetch_earnings_date(self, symbol: str) -> Optional[date]:
        """Fetch next scheduled earnings/results date. NSE event-calendar first, yfinance fallback."""
        if not symbol.startswith("^") and not symbol.endswith((".NS", ".BO")):
            symbol = f"{symbol}.NS"

        # NSE official board meeting dates — more reliable for Indian stocks
        try:
            from src.data.earnings_fetcher import fetch_earnings_date_nse
            nse_date = fetch_earnings_date_nse(symbol)
            if nse_date is not None:
                return nse_date
        except Exception as e:
            logger.debug("NSE earnings fetch error for %s: %s", symbol, e)

        # yfinance fallback — often wrong/missing for Indian stocks, but better than nothing
        try:
            calendar = yf.Ticker(symbol).calendar
            if not calendar:
                return None

            earnings_dates = calendar.get("Earnings Date")
            if not earnings_dates:
                return None

            today = date.today()
            future_dates = []
            for d in earnings_dates:
                try:
                    nd = d.date() if hasattr(d, "date") and callable(d.date) else d
                    if isinstance(nd, date) and nd >= today:
                        future_dates.append(nd)
                except (TypeError, AttributeError):
                    continue
            if not future_dates:
                return None

            return min(future_dates)
        except Exception as e:
            logger.debug("yfinance earnings fallback failed for %s: %s", symbol, e)
            return None