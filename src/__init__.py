"""Indian Stock Market BTST Screener.

A Python tool for BTST (Buy Today Sell Tomorrow) stock screening and algo-based
buy/sell suggestions using Yahoo Finance data.

Features:
- Fetch historical and real-time stock data
- BTST signal detection (volume spike, momentum, RSI, etc.)
- Portfolio tracking
- Buy/Sell suggestions with confidence scores
- Export to CSV/JSON
"""

__version__ = "0.1.0"
__author__ = "BTST Stock Screener"

# Ensure the project root is on sys.path so that config.py (a root-level module)
# is importable when running via the installed `btst` console script.
import sys as _sys
import os as _os
_project_root = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
if _project_root not in _sys.path:
    _sys.path.insert(0, _project_root)

from .data.client import StockClient
from .core.models import Stock, StockList, BTSTSignal, Portfolio
from .core.screener import BTSTScreener

__all__ = [
    "StockClient",
    "Stock", 
    "StockList",
    "BTSTSignal",
    "Portfolio",
    "BTSTScreener"
]