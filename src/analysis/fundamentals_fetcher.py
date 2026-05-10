"""Fundamentals fetcher — scrapes Screener.in with yfinance fallback.

Returns a 0–5 score based on:
  PE < 40           → +1
  Debt/Equity < 1   → +1
  Revenue growth > 0 → +1
  Profit margin > 0  → +1
  ROE > 10%         → +1
"""

import logging
import time as _time
from dataclasses import dataclass, field
from typing import Optional

import pandas as pd

logger = logging.getLogger(__name__)

_SCREENER_BASE = "https://www.screener.in/company/{symbol}/"

_CACHE_TTL_SECONDS = 24 * 3600
_UNAVAILABLE_CACHE_TTL_SECONDS = 3600  # retry unavailable after 1h, not 24h


def load_from_cache_only(symbol: str) -> Optional["FundamentalsResult"]:
    """Return cached fundamentals without any network fetch. Returns None if not cached."""
    return _load_from_cache(symbol)


def _load_from_cache(symbol: str) -> Optional["FundamentalsResult"]:
    from src.storage.cache_store import cache_store
    # Always fetch with max TTL; per-entry TTL stored in payload to handle unavailable differently
    data = cache_store.get(f"fundamentals:{symbol.upper()}", _CACHE_TTL_SECONDS)
    if data is None:
        return None
    # Respect per-entry TTL (unavailable = 1h, real data = 24h)
    entry_ttl = data.get("_ttl", _CACHE_TTL_SECONDS)
    if _time.time() - data.get("_cached_at", _time.time()) > entry_ttl:
        return None
    return FundamentalsResult(
        score=data.get("score"),
        detail=data.get("detail", ""),
        source=data.get("source", "cache"),
        metrics=data.get("metrics", {}),
    )


def _save_to_cache(symbol: str, result: "FundamentalsResult") -> None:
    from src.storage.cache_store import cache_store
    ttl = _UNAVAILABLE_CACHE_TTL_SECONDS if result.source == "unavailable" else _CACHE_TTL_SECONDS
    cache_store.set(f"fundamentals:{symbol.upper()}", {
        "score": result.score,
        "detail": result.detail,
        "source": result.source,
        "metrics": result.metrics,
        "_ttl": ttl,
        "_cached_at": _time.time(),
    })


@dataclass
class FundamentalsResult:
    score: Optional[int]          # 0–5, None if unavailable
    detail: str                   # e.g. "PE✓ D/E✓ Rev✗ Mgn✓ ROE✗"
    source: str                   # "screener", "yfinance", "unavailable"
    metrics: dict = field(default_factory=dict)  # raw values for debugging


def _score_metrics(pe, de, rev_growth, profit_margin, roe) -> tuple[int, str]:
    """Compute 0–5 score and detail string from raw metric values."""
    checks = [
        ("PE",  pe is not None and not pd.isna(pe) and pe < 40),
        ("D/E", de is not None and not pd.isna(de) and de < 1.0),
        ("Rev", rev_growth is not None and not pd.isna(rev_growth) and rev_growth > 0),
        ("Mgn", profit_margin is not None and not pd.isna(profit_margin) and profit_margin > 0),
        ("ROE", roe is not None and not pd.isna(roe) and roe > 0.10),
    ]
    score = sum(1 for _, met in checks if met)
    detail = " ".join(f"{label}{'✓' if met else '✗'}" for label, met in checks)
    return score, detail


def _fetch_from_screener(symbol: str) -> Optional[FundamentalsResult]:
    """Scrape Screener.in company page. Returns None on any failure."""
    try:
        import requests
        from bs4 import BeautifulSoup

        url = _SCREENER_BASE.format(symbol=symbol.upper())
        resp = requests.get(url, timeout=8, headers={"User-Agent": "Mozilla/5.0"})
        if resp.status_code != 200:
            logger.debug("screener.in returned %s for %s", resp.status_code, symbol)
            return None

        soup = BeautifulSoup(resp.text, "html.parser")

        def _num(text: str) -> Optional[float]:
            """Strip ₹, commas, %, Cr. and parse to float."""
            cleaned = text.replace(",", "").replace("%", "").replace("₹", "").replace("Cr.", "").strip()
            try:
                return float(cleaned)
            except (ValueError, TypeError):
                return None

        # ── 1. Top ratios bar (PE, ROE, ROCE) ───────────────────────────
        ratios: dict[str, Optional[float]] = {}
        for li in soup.select("ul.company-ratios li, #top-ratios li"):
            name_el = li.select_one(".name")
            val_el  = li.select_one(".value, .number")
            if name_el and val_el:
                key = name_el.get_text(strip=True).lower()
                ratios[key] = _num(val_el.get_text(strip=True))

        pe   = ratios.get("stock p/e")
        roe  = ratios.get("roe")   # e.g. 65.2 (percent)
        roce = ratios.get("roce")  # e.g. 76.7 (percent)

        # ── 2. OPM % — latest year from P&L table ───────────────────────
        profit_margin: Optional[float] = None
        for td in soup.find_all("td", class_="text", string=lambda t: t and "OPM %" in t):
            row = td.find_parent("tr")
            if row:
                cells = row.find_all("td")
                # cells[0] = label, cells[1] = most recent year value
                if len(cells) >= 2:
                    profit_margin = _num(cells[1].get_text(strip=True))
                break

        # ── 3. Revenue growth — Compounded Sales Growth TTM ─────────────
        rev_growth: Optional[float] = None
        for th in soup.find_all("th", string=lambda t: t and "Compounded Sales Growth" in (t or "")):
            table = th.find_parent("table")
            if table:
                for row in table.find_all("tr"):
                    cells = row.find_all(["th", "td"])
                    if len(cells) >= 2 and "TTM" in cells[0].get_text(strip=True):
                        rev_growth = _num(cells[1].get_text(strip=True))
                break

        # ── 4. Debt/Equity — computed from balance sheet ─────────────────
        # D/E = Borrowings / (Equity Capital + Reserves)
        de: Optional[float] = None
        bs_vals: dict[str, Optional[float]] = {}
        for label in ["Borrowings", "Equity Capital", "Reserves"]:
            for td in soup.find_all("td", class_="text"):
                if label in td.get_text():
                    row = td.find_parent("tr")
                    if row:
                        cells = row.find_all("td")
                        if len(cells) >= 2:
                            bs_vals[label] = _num(cells[-1].get_text(strip=True))  # most recent
                    break

        borrowings = bs_vals.get("Borrowings")
        equity     = bs_vals.get("Equity Capital")
        reserves   = bs_vals.get("Reserves")
        if borrowings is not None and equity is not None and reserves is not None:
            net_worth = equity + reserves
            de = (borrowings / net_worth) if net_worth > 0 else None

        if all(v is None for v in [pe, roe, profit_margin, rev_growth]):
            logger.debug("screener.in parse yielded no metrics for %s", symbol)
            return None

        # Normalise units: screener gives % values, scoring expects decimals for margin/ROE
        roe_dec           = (roe / 100)           if roe is not None else None
        profit_margin_dec = (profit_margin / 100) if profit_margin is not None else None
        rev_growth_dec    = (rev_growth / 100)    if rev_growth is not None else None

        score, detail = _score_metrics(pe, de, rev_growth_dec, profit_margin_dec, roe_dec)
        return FundamentalsResult(
            score=score,
            detail=detail,
            source="screener",
            metrics={"pe": pe, "de": de, "rev_growth": rev_growth,
                     "profit_margin": profit_margin, "roe": roe},
        )

    except ImportError:
        logger.warning("beautifulsoup4 not installed — cannot scrape screener.in")
        return None
    except Exception as e:
        logger.debug("screener.in fetch failed for %s: %s", symbol, e)
        return None


def _fetch_from_yfinance(symbol: str) -> Optional[FundamentalsResult]:
    """Fetch fundamentals from yfinance .info as fallback. Returns None on failure."""
    try:
        import yfinance as yf
        info = yf.Ticker(f"{symbol}.NS").info

        def _get(key) -> Optional[float]:
            val = info.get(key)
            if val is None or (isinstance(val, float) and pd.isna(val)):
                return None
            try:
                return float(val)
            except (ValueError, TypeError):
                return None

        pe            = _get("trailingPE")
        de_raw        = _get("debtToEquity")   # yfinance gives this as % (100 = 1×)
        de            = de_raw / 100 if de_raw is not None else None
        rev_growth    = _get("revenueGrowth")  # already decimal (0.05 = 5%)
        profit_margin = _get("profitMargins")  # already decimal
        roe           = _get("returnOnEquity") # already decimal
        # Fallback: EPS / bookValue when returnOnEquity missing
        if roe is None:
            eps = _get("trailingEps")
            bv  = _get("bookValue")
            if eps is not None and bv and bv > 0:
                roe = eps / bv

        if all(v is None for v in [pe, de, rev_growth, profit_margin, roe]):
            return None

        score, detail = _score_metrics(pe, de, rev_growth, profit_margin, roe)
        return FundamentalsResult(
            score=score,
            detail=detail,
            source="yfinance",
            metrics={
                "pe": pe,
                "de": de,
                "rev_growth": (rev_growth * 100) if rev_growth is not None else None,
                "profit_margin": (profit_margin * 100) if profit_margin is not None else None,
                "roe": (roe * 100) if roe is not None else None,
            },
        )

    except Exception as e:
        logger.debug("yfinance fundamentals failed for %s: %s", symbol, e)
        return None


_TT_BASE = "https://api.tickertape.in"
_TT_HEADERS = {
    "Accept": "application/json",
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
}
_tt_sid_cache: dict[str, Optional[str]] = {}  # NSE symbol → Tickertape SID


def _fetch_from_tickertape(symbol: str) -> Optional[FundamentalsResult]:
    """Fetch fundamentals from Tickertape JSON API. Returns None on any failure.

    Makes 5 parallel requests. Falls back gracefully if any metric is missing.
    SID resolution: tries symbol directly first (works for most NSE symbols).
    """
    try:
        import requests
        from concurrent.futures import ThreadPoolExecutor, as_completed

        sid = _tt_sid_cache.get(symbol, symbol)  # optimistic: try symbol as SID

        session = requests.Session()
        session.headers.update(_TT_HEADERS)

        def _get(path: str, params: dict = {}) -> Optional[dict]:
            try:
                r = session.get(f"{_TT_BASE}{path}", params=params, timeout=5)
                return r.json() if r.status_code == 200 else None
            except Exception:
                return None

        # 5 parallel requests
        tasks = {
            "peers":    (f"/stocks/peers/{sid}", {"tab": "valuation"}),
            "bs":       (f"/stocks/financials/balancesheet/{sid}/annual/normal", {"count": 1}),
            "growth":   (f"/stocks/financials/income/{sid}/annual/growth", {"count": 4}),
            "margin":   (f"/stocks/financials/income/{sid}/annual/margin", {"count": 2}),
            "income":   (f"/stocks/financials/income/{sid}/annual/normal", {"count": 1}),
        }
        results: dict[str, Optional[dict]] = {}
        with ThreadPoolExecutor(max_workers=5) as ex:
            futs = {ex.submit(_get, path, params): key for key, (path, params) in tasks.items()}
            for fut in as_completed(futs):
                results[futs[fut]] = fut.result()

        # PE — from peers valuation tab; find row where sid matches
        pe: Optional[float] = None
        peers_data = (results.get("peers") or {}).get("data", [])
        for item in peers_data:
            if (item.get("sid") or "").upper() == sid.upper():
                raw = item.get("ttmPe")
                pe = float(raw) if raw is not None else None
                break

        # D/E + equity — from balance sheet
        de: Optional[float] = None
        equity: Optional[float] = None
        bs_rows = (results.get("bs") or {}).get("data", [])
        if bs_rows:
            de_raw = bs_rows[0].get("balTcso")
            de = float(de_raw) if de_raw is not None else None
            eq_raw = bs_rows[0].get("balTeq")
            equity = float(eq_raw) if eq_raw is not None else None

        # Revenue growth — second-to-last row = most recent complete year
        rev_growth: Optional[float] = None
        growth_rows = (results.get("growth") or {}).get("data", [])
        if len(growth_rows) >= 2:
            raw = growth_rows[-2].get("incTrev")
            rev_growth = float(raw) if raw is not None else None
        elif growth_rows:
            raw = growth_rows[-1].get("incTrev")
            rev_growth = float(raw) if raw is not None else None

        # OPM — EBIT margin % from margin endpoint
        profit_margin: Optional[float] = None
        margin_rows = (results.get("margin") or {}).get("data", [])
        if margin_rows:
            raw = margin_rows[0].get("incEbi")
            profit_margin = float(raw) if raw is not None else None

        # ROE — net income / equity (both in Cr from normal income + balance sheet)
        roe: Optional[float] = None
        income_rows = (results.get("income") or {}).get("data", [])
        if income_rows and equity and equity > 0:
            ni_raw = income_rows[0].get("incNinc")
            if ni_raw is not None:
                roe = float(ni_raw) / equity  # already a ratio (Cr / Cr)

        if all(v is None for v in [pe, de, rev_growth, profit_margin, roe]):
            # Wrong SID or API schema changed — clear optimistic cache
            _tt_sid_cache.pop(symbol, None)
            return None

        # Cache the working SID
        _tt_sid_cache[symbol] = sid

        # Tickertape gives percentages as absolute % (15.5 = 15.5%) — convert to decimal
        profit_margin_dec = (profit_margin / 100) if profit_margin is not None else None
        rev_growth_dec = (rev_growth / 100) if rev_growth is not None else None

        score, detail = _score_metrics(pe, de, rev_growth_dec, profit_margin_dec, roe)
        return FundamentalsResult(
            score=score,
            detail=detail,
            source="tickertape",
            metrics={"pe": pe, "de": de, "rev_growth": rev_growth,
                     "profit_margin": profit_margin, "roe": round(roe * 100, 1) if roe else None},
        )

    except Exception as e:
        logger.debug("tickertape fetch failed for %s: %s", symbol, e)
        return None


# Module-level failure counter to detect broad screener.in outage
_screener_consecutive_failures = 0
_SCREENER_OUTAGE_THRESHOLD = 3


def fetch_fundamentals(symbol: str) -> FundamentalsResult:
    """Fetch fundamentals for a symbol. Cache → Screener.in → Tickertape → yfinance.

    Args:
        symbol: NSE symbol without .NS suffix (e.g. "TCS")

    Returns:
        FundamentalsResult with score, detail string, and source label.
    """
    global _screener_consecutive_failures

    clean = symbol.replace(".NS", "").replace(".BO", "").upper()

    cached = _load_from_cache(clean)
    if cached is not None:
        return cached

    result = _fetch_from_screener(clean)
    if result is not None:
        _screener_consecutive_failures = 0
        _save_to_cache(clean, result)
        return result

    _screener_consecutive_failures += 1

    tt_result = _fetch_from_tickertape(clean)
    if tt_result is not None:
        _save_to_cache(clean, tt_result)
        return tt_result

    yf_result = _fetch_from_yfinance(clean)
    if yf_result is not None:
        _save_to_cache(clean, yf_result)
        return yf_result

    unavailable = FundamentalsResult(score=None, detail="N/A", source="unavailable", metrics={})
    _save_to_cache(clean, unavailable)  # cache miss result to avoid re-fetching every scan
    return unavailable


def screener_is_down() -> bool:
    """True if screener.in has failed consecutively enough to suggest an outage."""
    return _screener_consecutive_failures >= _SCREENER_OUTAGE_THRESHOLD
