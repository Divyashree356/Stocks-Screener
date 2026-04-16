"""Watchlist commands: watchlist, add, remove."""

from typing import Optional

import click
from rich.table import Table
from rich import box

from src import helpers as utils
from ._group import cli, console


@cli.command()
@click.option('--list', 'list_name', default=None, help='Show a specific list')
def watchlist(list_name: Optional[str]):
    """View watchlists.

    Examples:
      btst watchlist               # Show all lists (grouped)
      btst watchlist --list btst   # Show one list
    """
    # One-time migration from watchlist.txt if needed
    utils.migrate_txt_to_json()

    if list_name:
        entries = utils.get_list_entries(list_name)
        if not entries:
            console.print(f"[yellow]List '{list_name}' is empty or does not exist.[/yellow]")
            return
        table = Table(title=list_name, box=box.ROUNDED)
        table.add_column("#", style="cyan", justify="right")
        table.add_column("Symbol", style="green")
        table.add_column("Days", justify="right")
        for i, e in enumerate(entries, 1):
            table.add_row(str(i), e["symbol"].replace(".NS", "").replace(".BO", ""), str(e["days"]))
        console.print(table)
    else:
        lists = utils.get_lists()
        if not lists:
            console.print("[yellow]Watchlist is empty.[/yellow]")
            return
        for lst in lists:
            entries = utils.get_list_entries(lst)
            symbols_str = ", ".join(e["symbol"].replace(".NS", "").replace(".BO", "") for e in entries)
            console.print(f"[cyan]{lst:<14}[/cyan] {symbols_str} [dim]({len(entries)})[/dim]")


@cli.command()
@click.argument('symbols')
@click.option('--list', 'list_name', default='default', help='Watchlist name (default: default)')
@click.option('--days', '-d', default=None, type=int, help='Holding period in days')
def add(symbols: str, list_name: str, days: int):
    """Add stocks to a watchlist.

    Examples:
      btst add RELIANCE,TCS --list btst --days 1
      btst add HDFCBANK --list swing --days 10
    """
    import config
    if days is None:
        days = config.DEFAULT_HOLDING_PERIOD
    
    symbol_list = utils.parse_symbol_list(symbols)
    added = []
    for symbol in symbol_list:
        if utils.add_to_watchlist(symbol, list_name=list_name, holding_days=days):
            added.append(symbol.replace(".NS", "").replace(".BO", ""))
    if added:
        console.print(f"[green]Added to '{list_name}': {', '.join(added)}[/green]")
    else:
        console.print("[yellow]Stock(s) already in watchlist[/yellow]")


@cli.command()
@click.argument('symbols')
@click.option('--list', 'list_name', default=None, help='Remove from specific list only')
def remove(symbols: str, list_name: Optional[str]):
    """Remove stocks from watchlist.

    Examples:
      btst remove RELIANCE
      btst remove TCS --list btst
    """
    symbol_list = utils.parse_symbol_list(symbols)
    removed = []
    for symbol in symbol_list:
        if utils.remove_from_watchlist(symbol, list_name=list_name):
            removed.append(symbol.replace(".NS", "").replace(".BO", ""))
    if removed:
        console.print(f"[green]Removed: {', '.join(removed)}[/green]")
    else:
        console.print("[yellow]Stock(s) not found in watchlist[/yellow]")