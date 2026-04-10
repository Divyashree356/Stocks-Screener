"""Watchlist management utilities."""

import os
from datetime import datetime
from typing import List, Optional

import config


def load_watchlist(filepath: Optional[str] = None) -> List[str]:
    """Load stock symbols from watchlist file."""
    if filepath is None:
        filepath = config.WATCHLIST_FILE

    if not os.path.exists(filepath):
        return []

    symbols = []
    with open(filepath, "r") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#"):
                symbols.append(line)

    return symbols


def save_watchlist(symbols: List[str], filepath: Optional[str] = None) -> None:
    """Save stock symbols to watchlist file."""
    if filepath is None:
        filepath = config.WATCHLIST_FILE

    os.makedirs(os.path.dirname(filepath), exist_ok=True)

    with open(filepath, "w") as f:
        f.write("# BTST Watchlist\n")
        f.write(f'# Last updated: {datetime.now().strftime("%Y-%m-%d %H:%M:%S")}\n')
        f.write("# Add one symbol per line (e.g., RELIANCE.NS)\n\n")
        for symbol in sorted(set(symbols)):
            f.write(f"{symbol}\n")


def add_to_watchlist(symbol: str, filepath: Optional[str] = None) -> bool:
    """Add a symbol to watchlist."""
    symbols = load_watchlist(filepath)
    symbol = symbol.upper().strip()

    if symbol not in symbols:
        symbols.append(symbol)
        save_watchlist(symbols, filepath)
        return True
    return False


def remove_from_watchlist(symbol: str, filepath: Optional[str] = None) -> bool:
    """Remove a symbol from watchlist."""
    symbols = load_watchlist(filepath)
    symbol = symbol.upper().strip()

    if symbol in symbols:
        symbols.remove(symbol)
        save_watchlist(symbols, filepath)
        return True
    return False