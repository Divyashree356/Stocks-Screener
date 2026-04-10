"""Validation utilities."""

from typing import List


def validate_symbol(symbol: str) -> str:
    """Validate and format stock symbol."""
    symbol = symbol.upper().strip()

    # Add .NS suffix if no exchange specified
    if not symbol.endswith((".NS", ".BO")):
        symbol = f"{symbol}.NS"

    return symbol


def parse_symbol_list(symbols_str: str) -> List[str]:
    """Parse comma-separated symbol string."""
    symbols = []
    for symbol in symbols_str.split(","):
        symbol = symbol.strip()
        if symbol:
            symbols.append(validate_symbol(symbol))
    return symbols