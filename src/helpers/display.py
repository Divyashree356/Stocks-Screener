"""Display utilities - emojis."""


def get_signal_emoji(signal_type: str) -> str:
    """Get emoji for signal type."""
    emojis = {"BUY": "🟢", "SELL": "🔴", "HOLD": "🟡", "AVOID": "⚠️", "WATCH": "👁"}
    return emojis.get(signal_type, "⚪")


def get_trend_emoji(change_percent: float) -> str:
    """Get emoji for trend."""
    if change_percent > 2:
        return "🚀"
    elif change_percent > 0:
        return "📈"
    elif change_percent > -2:
        return "📉"
    else:
        return "💥"


def print_banner():
    """No-op - banner removed."""
    pass
