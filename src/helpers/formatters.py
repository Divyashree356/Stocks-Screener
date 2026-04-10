"""Formatting utilities."""


def format_currency(value: float, currency: str = "₹") -> str:
    """Format value as currency."""
    if value is None:
        return f"{currency}--"

    if abs(value) >= 10000000:  # Crores
        return f"{currency}{value/10000000:.2f} Cr"
    elif abs(value) >= 100000:  # Lakhs
        return f"{currency}{value/100000:.2f} L"
    else:
        return f"{currency}{value:,.2f}"


def format_number(value: float) -> str:
    """Format large numbers."""
    if value is None:
        return "--"

    if abs(value) >= 10000000:  # Crores
        return f"{value/10000000:.2f} Cr"
    elif abs(value) >= 100000:  # Lakhs
        return f"{value/100000:.2f} L"
    elif abs(value) >= 1000:
        return f"{value/1000:.1f} K"
    else:
        return f"{value:,.0f}"


def format_percentage(value: float, include_sign: bool = True) -> str:
    """Format percentage value."""
    if value is None:
        return "--"

    sign = "+" if include_sign and value > 0 else ""
    return f"{sign}{value:.2f}%"