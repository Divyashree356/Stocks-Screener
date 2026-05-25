"""CLI package for BTST Stock Screener."""

# Import the CLI group and shared objects from _group
from ._group import cli, console, accuracy_tracker

# Import all submodules to register their commands with the CLI group
from . import scanning
from . import watchlist
from . import accuracy
from . import market
from . import positions
from . import profile as profile_module
from . import dashboard
from . import compare
from . import outcomes

# Import helper functions that may be needed externally
from ._helpers import check_setup, _display_signals_table, _display_capital_summary, _print_regime_header


def main():
    """Main entry point."""
    cli()


__all__ = ["cli", "main", "console", "accuracy_tracker"]