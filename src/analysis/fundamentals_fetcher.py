"""Fundamentals fetcher — scrapes Screener.in with yfinance fallback.

Returns a 0–5 score based on:
  PE < 40           → +1
  Debt/Equity < 1   → +1
  Revenue growth > 0 → +1
  Profit margin > 0  → +1
  ROE > 10%         → +1
"""

import json
import logging
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import pandas as pd

logger = logging.getLogger(__name__)

_SCREENER_BASE = "https://www.screener.in/company/{symbol}/"
_CACHE_DIR = Path(os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "data", "cache"))
_CACHE_TTL_SECONDS = 24 * 3600


def _cache_path(symbol: str) -> Path:
    return _CACHE_DIR / f"fundamentals_{symbol.upper()}.json"


def _load_from_cache(symbol: str) -> Optional["FundamentalsResult"]:
    path = _cache_path(symbol)
    try:
        if not path.exists():
            return None
        data = json.loads(path.read_text())
        if time.time() - data.get("_ts", 0) > _CACHE_TTL_SECONDS:
            return None
        score = data.get("score")
        return FundamentalsResult(
            score=score,
            detail=data.get("detail", ""),
            source=data.get("source", "cache"),
            metrics=data.get("metrics", {}),
        )
    except Exception:
        return None


def _save_to_cache(symbol: str, result: "FundamentalsResult") -> None:
    try:
        _CACHE_DIR.mkdir(parents=True, exist_ok=True)
        data = {
            "_ts": time.time(),
            "score": result.score,
            "detail": result.detail,
            "source": result.source,
            "metrics": result.metrics,
        }
        _cache_path(symbol).write_text(json.dumps(data))
    except Exception:
        pass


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


# Module-level failure counter to detect broad screener.in outage
_screener_consecutive_failures = 0
_SCREENER_OUTAGE_THRESHOLD = 3


def fetch_fundamentals(symbol: str) -> FundamentalsResult:
    """Fetch fundamentals for a symbol. Cache first, then Screener.in, then yfinance.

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

    yf_result = _fetch_from_yfinance(clean)
    if yf_result is not None:
        _save_to_cache(clean, yf_result)
        return yf_result

    unavailable = FundamentalsResult(score=None, detail="N/A", source="unavailable", metrics={})
    return unavailable


def screener_is_down() -> bool:
    """True if screener.in has failed consecutively enough to suggest an outage."""
    return _screener_consecutive_failures >= _SCREENER_OUTAGE_THRESHOLD
