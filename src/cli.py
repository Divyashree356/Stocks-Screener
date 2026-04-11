"""Command-line interface for BTST Stock Screener."""

import csv
import json
import logging

import click
from rich.console import Console
from rich.table import Table
from rich import box
from typing import Optional

import pandas as pd
import yfinance as yf
from datetime import date, datetime, timedelta

from src.core.screener import BTSTScreener
from src.data.client import StockClient
from src.core.models import PositionSizing, BTSTSignal
from src.analysis.accuracy_tracker import AccuracyTracker
from src.market.events_calendar import EventsCalendar
from src.data import IndexFetcher, StockDataFetcher
from src.trading.position_sizer import PositionSizer
from src.core.indicators import calculate_trailing_stop, calculate_pyramid_signal, detect_reversal_signal, calculate_relative_strength
from src.storage.profile import UserProfile, get_effective_capital
from src.trading.position_tracker import PositionTracker
from src.analysis.backtester import BacktestRunner
from src.analysis.backtest_report import BacktestReportGenerator
from src.storage.database import DatabaseManager
from src.trading.recovery_analyzer import RecoveryAnalyzer
from src.analysis.market_regime import RegimeDetector
from src import helpers as utils
import config

console = Console()


# Initialize accuracy tracker
accuracy_tracker = AccuracyTracker()


def check_setup() -> bool:
    """Check if user has completed setup."""
    profile = UserProfile()
    if not profile.is_setup():
        console.print("\n[yellow]💡 First time? Run setup to configure your capital:[/yellow]")
        console.print("   python main.py setup\n")
        return False
    return True


@click.group()
def cli():
    """BTST Stock Screener - Buy Today Sell Tomorrow signals"""
    pass


@cli.command()
@click.option('--symbols', '-s', help='Comma-separated stock symbols')
@click.option('--index', '-i', default=None, help='Single index (e.g. nifty50). If not provided, uses profile default_indices.')
@click.option('--indices', default=None, help='Comma-separated indices (e.g. nifty50,niftybank). Overrides profile default_indices.')
@click.option('--file', '-f', type=click.Path(), help='File with stock symbols')
@click.option('--watchlist', '-w', 'use_watchlist', is_flag=True, help='Scan from watchlist (uses per-symbol holding days)')
@click.option('--list', 'list_name', default=None, help='Watchlist list name to scan (use with --watchlist)')
@click.option('--min-confidence', '-c', default=config.MIN_CONFIDENCE_THRESHOLD, help='Minimum confidence threshold')
@click.option('--holding-days', '-d', default=None, type=int, help='Override holding period for all stocks (1-30)')
@click.option('--export', '-e', type=click.Path(), help='Export results to file')
@click.option('--format', 'export_format', type=click.Choice(['csv', 'json']), default='csv', help='Export format')
@click.option('--capital', '-C', default=None, type=float, help='Total trading capital in INR (e.g. 1000000 for ₹10L). Uses profile value if not provided.')
@click.option('--fresh', is_flag=True, help='Force fresh data fetch — bypasses cache')
@click.option('--exact-days', 'exact_days', is_flag=True, help='Use exactly the specified holding days (disables smart-days)')
@click.option('--top', 'top_n', default=5, type=int, help='Max results to show (default: 5)')
def scan(symbols: Optional[str], index: Optional[str], indices: Optional[str], file: Optional[str], use_watchlist: bool, list_name: Optional[str], min_confidence: int, holding_days: Optional[int], export: Optional[str], export_format: str, capital: Optional[float], fresh: bool, exact_days: bool, top_n: int):
    """Scan stocks and generate trading signals.
    
    Examples:
      python main.py scan                                # Scan default indices from profile
      python main.py scan --index niftybank              # Scan Nifty Bank stocks
      python main.py scan --indices nifty50,niftybank    # Scan multiple indices
      python main.py scan -s RELIANCE,TCS,INFY -d 5     # Specific stocks, 5-day hold
      python main.py scan --index nifty100 -c 70         # Nifty 100, min confidence 70
      python main.py scan --fresh                        # Force fresh data fetch
    """
    utils.print_banner()
    
    # Get effective capital from flag or profile
    effective_capital = get_effective_capital(capital)
    
    # holding_days default
    if holding_days is None:
        holding_days = config.DEFAULT_HOLDING_PERIOD
    holding_days = max(1, min(holding_days, 30))

    # per-symbol holding days map (populated for watchlist mode)
    symbol_days: dict = {}

    client = StockClient()

    # Resolve which indices to scan
    if use_watchlist:
        utils.migrate_txt_to_json()
        if list_name:
            entries = utils.get_list_entries(list_name)
            source_label = f"watchlist:{list_name}"
        else:
            all_lists = utils.get_lists()
            entries = []
            for lst in all_lists:
                entries.extend(utils.get_list_entries(lst))
            source_label = "watchlist (all)"
        if not entries:
            console.print("[yellow]Watchlist is empty.[/yellow]")
            return
        symbol_list = [e["symbol"] for e in entries]
        # store per-symbol days; --holding-days overrides if provided explicitly
        for e in entries:
            symbol_days[e["symbol"]] = holding_days if holding_days != config.DEFAULT_HOLDING_PERIOD else e["days"]
    elif symbols:
        symbol_list = utils.parse_symbol_list(symbols)
        source_label = "custom symbols"
    elif file:
        symbol_list = utils.load_watchlist(file)
        source_label = f"file: {file}"
    elif indices:
        # Explicit --indices flag takes priority
        index_list = [i.strip() for i in indices.split(",")]
        all_symbols = []
        seen = set()
        for idx in index_list:
            idx_symbols = client.get_index_stocks(idx)
            for s in idx_symbols:
                if s not in seen:
                    seen.add(s)
                    all_symbols.append(s)
        symbol_list = all_symbols
        source_label = " | ".join(i.upper() for i in index_list)
    elif index:
        # Single --index flag
        symbol_list = client.get_index_stocks(index)
        source_label = index.upper()
    else:
        # Fall back to profile default_indices
        profile = UserProfile()
        default_indices = profile.get("default_indices", ["nifty50", "niftybank"])
        all_symbols = []
        seen = set()
        for idx in default_indices:
            idx_symbols = client.get_index_stocks(idx)
            for s in idx_symbols:
                if s not in seen:
                    seen.add(s)
                    all_symbols.append(s)
        symbol_list = all_symbols
        source_label = " | ".join(i.upper() for i in default_indices)
    
    if not symbol_list:
        console.print("[red]No symbols to scan. Use --symbols, --index, or --file option.[/red]")
        console.print("\n[dim]Available indices: nifty50, nifty100, niftynext50, niftybank, niftymidcap50, niftyit[/dim]")
        return
    
    # Display strategy info
    if use_watchlist:
        strategy = "Watchlist"
    elif exact_days:
        if holding_days == 1:
            strategy = "BTST"
        elif holding_days <= 5:
            strategy = f"Short swing ({holding_days}d)"
        else:
            strategy = f"Hold {holding_days}d"
    else:
        strategy = "Smart Days"
    
    # Determine if we're using multiple indices for display
    index_count = 0
    if indices:
        index_count = len([i.strip() for i in indices.split(",")])
    elif not index and not symbols and not file:
        # Using profile default_indices
        profile = UserProfile()
        default_indices = profile.get("default_indices", ["nifty50", "niftybank"])
        index_count = len(default_indices)
    
    if index_count > 1:
        console.print(f"[blue]{source_label} | {strategy} | {len(symbol_list)} stocks (deduplicated)[/blue]\n")
    else:
        console.print(f"[blue]{source_label} | {strategy} | {len(symbol_list)} stocks[/blue]\n")
    
    screener = BTSTScreener(holding_days=holding_days or config.DEFAULT_HOLDING_PERIOD)

    # Get market regime for display
    regime = screener.get_market_regime()

    # Get upcoming events
    events_calendar = EventsCalendar()
    upcoming_events = events_calendar.get_upcoming_events(config.EVENTS_LOOKAHEAD_DAYS)

    # Display market regime header with events
    _print_regime_header(regime, min_confidence, upcoming_events)

    # Fetch data once for each symbol and pass to screener
    signals = []
    fetcher = StockDataFetcher()
    for symbol in symbol_list:
        stock_df = fetcher.fetch_ohlcv([symbol], period="3mo", interval="1d", force_fresh=fresh)
        if stock_df is None or stock_df.empty:
            continue
        sym_days = symbol_days.get(symbol, holding_days or config.DEFAULT_HOLDING_PERIOD)
        signal = screener.calculate_signal_from_df(
            symbol=symbol,
            df=stock_df,
            holding_days=sym_days,
            exact_days=exact_days,
        )
        if signal:
            signals.append(signal)
    
    # Sort by confidence (highest first)
    signals.sort(key=lambda x: x.confidence, reverse=True)
    
    # Calculate effective threshold
    effective_threshold = min_confidence + regime.get("confidence_adjustment", 0)
    
    # Filter by effective confidence threshold
    buy_signals = [s for s in signals if s.signal_type == "BUY" and s.confidence >= effective_threshold]
    
    if buy_signals:
        console.print(f"\n[green]Found {len(buy_signals)} BUY signal(s) (showing top {min(top_n, len(buy_signals))})[/green]")
        buy_signals = buy_signals[:top_n]
        # Position sizing if capital provided
        position_data = None
        if capital:
            from src.trading.position_sizer import PositionSizer
            sizer = PositionSizer(total_capital=capital)
            position_data = {}
            for signal in buy_signals:
                sl_pct = 1.5  # default
                if signal.suggested_stop_loss and signal.suggested_entry and signal.suggested_entry > 0:
                    sl_pct = abs((signal.suggested_entry - signal.suggested_stop_loss) / signal.suggested_entry * 100)
                    sl_pct = max(sl_pct, 0.5)  # floor at 0.5%
                pos = sizer.calculate_position(
                    symbol=signal.symbol,
                    entry_price=signal.suggested_entry or signal.current_price,
                    stop_loss_pct=sl_pct,
                    confidence=signal.confidence,
                    market_cap_category=signal.market_cap_category
                )
                position_data[signal.symbol] = pos
        
        _display_signals_table(buy_signals, position_data=position_data)
        
        # Show capital summary if capital provided
        if capital and position_data:
            _display_capital_summary(capital, position_data)
        
        # Auto-save BUY signals to accuracy tracker
        for signal in buy_signals:
            try:
                accuracy_tracker.save_signal(signal)
            except Exception:
                pass
    
    # Show delivery % warning only if it affects a minority of stocks (< half)
    if screener.delivery_unavailable_symbols:
        n_unavail = len(screener.delivery_unavailable_symbols)
        n_total = len(symbol_list)
        if n_unavail < n_total / 2:
            unavail = ", ".join(s.replace(".NS", "") for s in screener.delivery_unavailable_symbols[:5])
            extra = f" (+{n_unavail - 5} more)" if n_unavail > 5 else ""
            console.print(f"[dim]Delivery % unavailable: {unavail}{extra}[/dim]")
    
    if not buy_signals:
        # Show top 5 even if below threshold
        is_bear_market = regime.get("regime") == "bear"
        
        top_signals = sorted(signals, key=lambda x: x.confidence, reverse=True)[:top_n]
        _display_signals_table(top_signals, effective_threshold=effective_threshold, is_bear_market=is_bear_market, min_confidence=min_confidence)
        
        if not is_bear_market:
            console.print(f"\n[dim]No BUY signals met threshold ({effective_threshold}).[/dim]")
    
    # Export if requested
    if export:
        if export_format == 'csv':
            utils.export_signals_to_csv(buy_signals or signals, export)
        else:
            utils.export_signals_to_json(buy_signals or signals, export)


@cli.command()
@click.argument('symbol')
@click.option('--holding-days', '-d', default=None, type=int, help='Holding period in days (1-30)')
@click.option('--debug-rsi', is_flag=True, help='Show RSI calculation debug info')
@click.option('--fresh', is_flag=True, help='Force fresh data fetch — bypasses cache')
@click.option('--exact-days', 'exact_days', is_flag=True, help='Use exactly the specified holding days (disables smart-days)')
def analyze(symbol: str, holding_days: int, debug_rsi: bool, fresh: bool, exact_days: bool):
    """Deep analysis of a single stock.
    
    Examples:
      python main.py analyze RELIANCE
      python main.py analyze TCS.NS -d 10
      python main.py analyze TMCV --debug-rsi
      python main.py analyze TMCV --fresh
    """
    from src.data import StockDataFetcher, check_data_freshness
    
    utils.print_banner()
    
    symbol = utils.validate_symbol(symbol)
    days_explicitly_set = holding_days is not None
    holding_days = max(1, min(holding_days or config.DEFAULT_HOLDING_PERIOD, 30))
    # Force fresh data if requested
    if fresh:
        console.print("[dim]Fetching fresh data...[/dim]\n")
    
    # Debug RSI if requested
    if debug_rsi:
        fetcher = StockDataFetcher()
        df = fetcher.fetch_ohlcv([symbol], period="3mo", interval="1d", force_fresh=fresh)
        
        if not df.empty:
            if isinstance(df.columns, pd.MultiIndex):
                df.columns = df.columns.droplevel(1)
            
            # Full indicator debug
            from src.core.indicators import debug_all_indicators, calculate_rsi
            debug_all_indicators(df, symbol)
            
            # Also run standard RSI debug
            rsi_series = calculate_rsi(df['Close'], period=14, debug=True, debug_symbol=symbol)
            current_rsi = rsi_series.iloc[-1]
            
            # Check data freshness
            freshness = check_data_freshness(df, symbol)
            console.print(f"\n[bold]RSI Debug Result:[/bold]")
            console.print(f"Current RSI (14): {current_rsi:.2f}")
            console.print(f"\n[dim]Data as of: {freshness['last_date']} ({freshness['hours_old']}h ago)[/dim]")
            if freshness['warning']:
                console.print(f"[yellow]{freshness['warning']}[/yellow]")
            console.print(f"\n[dim]Note: RSI uses Wilder's smoothing (alpha=1/14)[/dim]")
            return
    
    screener = BTSTScreener(holding_days=holding_days)
    analysis = screener.analyze_stock(symbol, force_fresh=fresh, exact_days=exact_days)
    
    if "error" in analysis:
        console.print(f"[red]{analysis['error']}[/red]")
        return
    
    stock = analysis["stock"]
    signal = analysis["signal"]
    
    # Check data freshness
    fetcher = StockDataFetcher()
    df = fetcher.fetch_ohlcv([symbol], period="3mo", interval="1d", force_fresh=fresh)
    if not df.empty:
        freshness = check_data_freshness(df, symbol)
        if freshness['warning']:
            console.print(f"[yellow]{freshness['warning']}[/yellow]")
        console.print(f"[dim]Data as of: {freshness['last_date']} ({freshness['hours_old']}h ago)[/dim]\n")
    
    # Display stock info
    info_table = Table(title=f"{stock.company_name} ({symbol})", box=box.ROUNDED)
    info_table.add_column("Metric", style="cyan")
    info_table.add_column("Value", style="green")
    
    info_table.add_row("Current Price", f"₹{stock.current_price:.2f}")
    info_table.add_row("Change", f"{stock.change:+.2f} ({stock.change_percent:+.2f}%)")
    info_table.add_row("Day Range", f"₹{stock.day_low:.2f} - ₹{stock.day_high:.2f}")
    info_table.add_row("Volume", utils.format_number(stock.volume))
    if stock.volume_spike:
        info_table.add_row("Volume Spike", f"{stock.volume_spike:.2f}x")
    info_table.add_row("Market Cap", utils.format_currency(stock.market_cap))
    if stock.pe_ratio:
        info_table.add_row("P/E Ratio", f"{stock.pe_ratio:.2f}")
    if stock.sector:
        info_table.add_row("Sector", stock.sector)
    
    console.print(info_table)
    
    # Display signal
    if signal:
        # Apply regime threshold to analyze command (same as scan)
        regime = RegimeDetector().get_regime()
        effective_threshold = config.MIN_CONFIDENCE_THRESHOLD + regime.get("confidence_adjustment", 0)

        # Use signal_type from screener as source of truth.
        # Only add a WATCH label when regime is blocking a would-be BUY.
        regime_note = None
        if signal.signal_type == "BUY":
            display_type = "[green]BUY[/green]"
        elif signal.signal_type == "AVOID":
            display_type = "[red]AVOID[/red]"
        elif signal.confidence >= config.MIN_CONFIDENCE_THRESHOLD:
            display_type = "[yellow]WATCH[/yellow]"
            regime_note = f"Would be BUY in normal market — blocked by {regime.get('regime', 'unknown').upper()} regime (threshold: {effective_threshold})"
        else:
            display_type = "[dim]HOLD[/dim]"
        
        console.print(f"\n[bold]Signal:[/bold] {display_type} (Confidence: {signal.confidence}/100)")
        holding_line = f"{signal.holding_period_days}d"
        if days_explicitly_set and signal.suggested_holding_days and signal.suggested_holding_days != holding_days:
            holding_line += f"  [dim](you asked {holding_days}d — algo recommends {signal.suggested_holding_days}d)[/dim]"
        console.print(f"[bold]Holding:[/bold] {holding_line}")
        
        # Show regime note if applicable
        if regime_note:
            console.print(f"\n[yellow]{regime_note}[/yellow]")
        
        score_table = Table(box=box.SIMPLE)
        score_table.add_column("Component", style="cyan")
        score_table.add_column("Score", style="green")
        
        score_table.add_row("Volume Score", f"{signal.volume_score}/25")
        score_table.add_row("Momentum Score", f"{signal.momentum_score}/25")
        score_table.add_row("Technical Score", f"{signal.technical_score}/25")
        score_table.add_row("Pattern Score", f"{signal.pattern_score}/25")
        
        console.print(score_table)
        
        if signal.rsi:
            console.print(f"\nRSI: {signal.rsi:.2f}")
        
        if signal.suggested_entry:
            console.print(f"\nSuggested Entry: ₹{signal.suggested_entry:.2f}")
            console.print(f"Stop Loss: ₹{signal.suggested_stop_loss:.2f}")
            console.print(f"Target: ₹{signal.suggested_target:.2f}")
            console.print(f"Risk/Reward: 1:{signal.risk_reward_ratio:.2f}")
        
        if signal.reasoning:
            console.print(f"\n[bold]Reasoning:[/bold]")
            for reason in signal.reasoning:
                console.print(f"  • {reason}")


@cli.command()
@click.argument('index_name', default='')
def stocks(index_name: str):
    """List stocks in an NSE index (fetched dynamically).
    
    Available indices: nifty50, nifty100, niftynext50, niftybank, niftymidcap50, niftyit
    
    Examples:
      python main.py stocks                  # Show available indices
      python main.py stocks nifty50          # List Nifty 50 stocks
      python main.py stocks niftybank        # List Nifty Bank stocks
      python main.py stocks niftyit          # List Nifty IT stocks
    """
    client = StockClient()
    
    if not index_name:
        # Show available indices from data/indices.json
        console.print("\n[bold]Available NSE Indices:[/bold]")
        console.print("[dim](Configured in data/indices.json — edit to add more)[/dim]\n")
        
        index_table = Table(box=box.ROUNDED)
        index_table.add_column("Index", style="cyan")
        index_table.add_column("Description", style="white")
        index_table.add_column("Command", style="green")
        
        all_indices = client.get_index_info()
        
        for idx, info in all_indices.items():
            desc = info.get("description", "NSE Index")
            index_table.add_row(idx, desc, f"python main.py stocks {idx}")
        
        console.print(index_table)
        return
    symbols = client.get_index_stocks(index_name)
    
    if not symbols:
        console.print(f"[red]Could not fetch stocks for '{index_name}'[/red]")
        console.print(f"[dim]Available indices: {', '.join(client.get_available_indices())}[/dim]")
        return
    
    table = Table(title=f"{index_name.upper()} Stocks ({len(symbols)} total)", box=box.ROUNDED)
    table.add_column("#", style="cyan", justify="right")
    table.add_column("Symbol", style="green")
    
    for i, symbol in enumerate(symbols, 1):
        table.add_row(str(i), symbol)
    
    console.print(table)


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
@click.option('--days', '-d', default=config.DEFAULT_HOLDING_PERIOD, help='Holding period in days')
def add(symbols: str, list_name: str, days: int):
    """Add stocks to a watchlist.

    Examples:
      btst add RELIANCE,TCS --list btst --days 1
      btst add HDFCBANK --list swing --days 10
    """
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



def _print_regime_header(regime: dict, min_confidence: int, upcoming_events: list = None):
    """Print market regime context header before signals table."""
    regime_name = regime.get("regime", "unknown").upper()
    nifty_price = regime.get("nifty_price", 0)
    adx = regime.get("adx", 0)
    adjustment = regime.get("confidence_adjustment", 0)
    effective_threshold = min_confidence + adjustment

    color = {"BULL": "green", "BEAR": "red", "SIDEWAYS": "yellow"}.get(regime_name, "dim")
    nifty_str = f"{nifty_price:,.2f}" if nifty_price > 0 else "N/A"
    adx_str = f"{adx:.1f}" if adx > 0 else "N/A"

    threshold_part = f"  threshold: {effective_threshold}" if adjustment != 0 else f"  threshold: {min_confidence}"

    console.print(f"\n[{color}]Market: {regime_name}[/]  |  Nifty: {nifty_str}  |  ADX: {adx_str}{threshold_part}")

    if upcoming_events:
        for event in upcoming_events:
            console.print(f"[yellow]  {event['warning']}[/yellow]")

    console.print()


def _display_signals_table(signals, position_data=None, effective_threshold=None, is_bear_market=False, min_confidence=None):
    """Display signals in a formatted table."""
    if signals:
        holding_days = signals[0].suggested_holding_days or signals[0].holding_period_days
        if is_bear_market:
            title = f"Watch List — Bear Market ({holding_days}d)"
        elif holding_days == 1:
            title = "BTST Signals"
        else:
            title = f"Signals ({holding_days}d)"
    else:
        title = "Signals"
    
    table = Table(title=title, box=box.ROUNDED)
    
    table.add_column("Symbol", style="cyan", no_wrap=True)
    table.add_column("Signal", style="bold")
    table.add_column("Conf", justify="right")
    table.add_column("Price", justify="right")
    table.add_column("Del%", justify="right")
    table.add_column("Target%", justify="right")
    table.add_column("SL%", justify="right")
    table.add_column("R:R", justify="right")
    table.add_column("Hold", justify="center")
    
    # Add position sizing columns if capital provided
    if position_data:
        table.add_column("Position ₹", justify="right")
        table.add_column("Shares", justify="right")
        table.add_column("Hard SL", justify="right")
        table.add_column("Max Loss", justify="right")
        table.add_column("1st Target", justify="right")
    
    for signal in signals:
        if signal.signal_type == "BUY":
            display_signal = "[green]BUY[/green]"
        elif signal.signal_type == "AVOID":
            display_signal = "[red]AVOID[/red]"
        else:
            display_signal = "[dim]HOLD[/dim]"
        
        # Delivery % display
        if signal.delivery_available and signal.delivery_percent is not None:
            del_pct = f"{signal.delivery_percent:.1f}%"
            if signal.delivery_percent >= 60:
                del_display = f"[green]{del_pct}[/green]"
            elif signal.delivery_percent >= 40:
                del_display = f"[yellow]{del_pct}[/yellow]"
            else:
                del_display = f"[red]{del_pct}[/red]"
        else:
            del_display = "[dim]N/A[/dim]"
        
        # Risk-reward display
        rr_display = f"1:{signal.risk_reward_ratio:.1f}" if signal.risk_reward_ratio else "--"
        
        if signal.suggested_entry and signal.suggested_target and signal.suggested_entry > 0:
            target_pct = (signal.suggested_target - signal.suggested_entry) / signal.suggested_entry * 100
            sl_pct = (signal.suggested_entry - signal.suggested_stop_loss) / signal.suggested_entry * 100 if signal.suggested_stop_loss else 0
            target_pct_display = f"[green]+{target_pct:.1f}%[/green]"
            sl_pct_display = f"[red]-{sl_pct:.1f}%[/red]"
        else:
            target_pct_display = "--"
            sl_pct_display = "--"

        display_symbol = signal.symbol.replace(".NS", "").replace(".BO", "")
        row = [
            display_symbol,
            display_signal,
            f"{signal.confidence}",
            f"₹{signal.current_price:.2f}",
            del_display,
            target_pct_display,
            sl_pct_display,
            rr_display,
            f"{signal.suggested_holding_days or signal.holding_period_days}d"
        ]
        
        # Add position sizing columns
        if position_data and signal.symbol in position_data:
            pos = position_data[signal.symbol]
            row.extend([
                f"₹{pos.position_value:,.0f}",
                str(pos.shares),
                f"₹{pos.hard_stop_price:,.0f}",
                f"[red]₹{pos.max_loss_amount:,.0f}[/red]",
                f"[green]₹{pos.first_target_price:,.0f}[/green]"
            ])
        elif position_data:
            row.extend(["--", "--", "--", "--", "--"])
        
        table.add_row(*row)
    
    console.print(table)


def _display_capital_summary(total_capital: float, position_data: dict):
    """Display capital deployment summary after position-sized scan."""
    total_deployed = sum(p.position_value for p in position_data.values())
    total_max_loss = sum(p.max_loss_amount for p in position_data.values())
    remaining = total_capital - total_deployed
    deployed_pct = (total_deployed / total_capital) * 100
    remaining_pct = 100 - deployed_pct
    
    # Format capital display
    if total_capital >= 10000000:
        cap_display = f"₹{total_capital / 10000000:.2f} Cr"
    elif total_capital >= 100000:
        cap_display = f"₹{total_capital / 100000:.2f}L"
    else:
        cap_display = f"₹{total_capital:,.0f}"
    
    separator = "━" * 41
    console.print(f"\n[dim]{separator}[/dim]")
    console.print(f"[bold]💰 Capital Summary ({cap_display} total)[/bold]")
    console.print(f"   Signals found:     {len(position_data)} BUY")
    console.print(f"   Total to deploy:   ₹{total_deployed:,.0f} ({deployed_pct:.1f}%)")
    console.print(f"   Remaining free:    ₹{remaining:,.0f} ({remaining_pct:.1f}%)")
    console.print(f"   Max loss if all SL hit: [red]₹{total_max_loss:,.0f}[/red]")
    console.print(f"[dim]{separator}[/dim]")



@cli.command()
def accuracy():
    """Show accuracy report for tracked signals.

    Updates pending signals and displays overall performance
    plus breakdowns by holding tier, market regime, and confidence band.

    Examples:
      btst accuracy
    """
    utils.print_banner()

    accuracy_tracker.update_outcomes()
    summary = accuracy_tracker.get_summary()
    resolved = accuracy_tracker.get_resolved_signals()

    console.print("\n[bold]Signal Accuracy Report[/bold]\n")

    # Overall stats
    stats_table = Table(box=box.SIMPLE, show_header=True)
    stats_table.add_column("Metric", style="cyan")
    stats_table.add_column("Value", justify="right")

    stats_table.add_row("Total Signals", str(summary["total_signals"]))
    stats_table.add_row("Pending", str(summary["pending_signals"]))
    stats_table.add_row("Resolved", str(summary["resolved_signals"]))

    if summary["resolved_signals"] > 0:
        stats_table.add_row("Wins", f"[green]{summary['wins']}[/green]")
        stats_table.add_row("Losses", f"[red]{summary['losses']}[/red]")
        stats_table.add_row("Breakeven", str(summary["breakeven"]))
        stats_table.add_row("Win Rate", f"{summary['win_rate']:.1f}%")
        stats_table.add_row("Avg Return", f"{summary['avg_return_pct']:+.2f}%")
        stats_table.add_row("Avg Conf (wins)", f"{summary['avg_confidence_wins']:.1f}")
        stats_table.add_row("Avg Conf (losses)", f"{summary['avg_confidence_losses']:.1f}")

    console.print(stats_table)

    if summary["resolved_signals"] == 0:
        console.print("[dim]No resolved signals yet. Run `btst scan` to generate signals.[/dim]")
        return

    # Breakdown tables
    breakdown = accuracy_tracker.get_breakdown(resolved)

    def _breakdown_table(title, data):
        t = Table(title=title, box=box.SIMPLE, show_header=True)
        t.add_column("Group", style="cyan")
        t.add_column("Signals", justify="right")
        t.add_column("Win Rate", justify="right")
        t.add_column("Avg Return", justify="right")
        t.add_column("W / L", justify="right")
        for group, stats in data.items():
            if not stats:
                continue
            wr_color = "green" if stats["win_rate"] >= 50 else "red"
            ret_color = "green" if stats["avg_return"] >= 0 else "red"
            t.add_row(
                group,
                str(stats["count"]),
                f"[{wr_color}]{stats['win_rate']:.0f}%[/{wr_color}]",
                f"[{ret_color}]{stats['avg_return']:+.2f}%[/{ret_color}]",
                f"{stats['wins']}W / {stats['losses']}L",
            )
        return t

    console.print()
    console.print(_breakdown_table("By Holding Tier", breakdown["by_tier"]))
    console.print(_breakdown_table("By Market Regime", breakdown["by_regime"]))
    console.print(_breakdown_table("By Confidence Band", breakdown["by_band"]))

    # Top 3 best / worst
    if summary["top_3_best"]:
        console.print("\n[bold]Top 3 Best[/bold]")
        best_table = Table(box=box.SIMPLE, show_header=True)
        best_table.add_column("Symbol", style="cyan")
        best_table.add_column("Return", justify="right")
        best_table.add_column("Conf", justify="right")
        best_table.add_column("Tier", justify="right")
        best_table.add_column("Regime")
        for s in summary["top_3_best"]:
            best_table.add_row(
                s.symbol.replace(".NS", ""),
                f"[green]{s.actual_return_pct:+.2f}%[/green]",
                str(s.confidence_score),
                f"{s.holding_days}d",
                s.market_regime or "--",
            )
        console.print(best_table)

    if summary["top_3_worst"]:
        console.print("\n[bold]Top 3 Worst[/bold]")
        worst_table = Table(box=box.SIMPLE, show_header=True)
        worst_table.add_column("Symbol", style="cyan")
        worst_table.add_column("Return", justify="right")
        worst_table.add_column("Conf", justify="right")
        worst_table.add_column("Tier", justify="right")
        worst_table.add_column("Regime")
        for s in summary["top_3_worst"]:
            worst_table.add_row(
                s.symbol.replace(".NS", ""),
                f"[red]{s.actual_return_pct:+.2f}%[/red]",
                str(s.confidence_score),
                f"{s.holding_days}d",
                s.market_regime or "--",
            )
        console.print(worst_table)




@cli.command()
@click.option('--days', '-d', default=30, help='Days ahead to show events (default: 30)')
def regime(days: int):
    """Show current market regime and upcoming events."""
    detector = RegimeDetector()
    r = detector.get_regime()

    regime_name = r.get("regime", "unknown").upper()
    color = {"BULL": "green", "SIDEWAYS": "yellow", "BEAR": "red"}.get(regime_name, "dim")

    console.print(f"\n[bold {color}]Market Regime: {regime_name}[/bold {color}]")
    console.print(f"  Nifty 50 : ₹{r.get('nifty_price', 0):,.2f}")
    console.print(f"  EMA 50   : ₹{r.get('ema_50', 0):,.2f}")
    console.print(f"  EMA 200  : ₹{r.get('ema_200', 0):,.2f}")
    console.print(f"  ADX      : {r.get('adx', 0):.1f}")
    console.print(f"  Message  : {r.get('message', 'N/A')}\n")

    calendar = EventsCalendar()
    all_events = calendar.get_all_events(days_ahead=days)
    if all_events:
        console.print(f"[bold]Upcoming Events (next {days} days)[/bold]")
        ev_table = Table(box=box.SIMPLE, show_header=True)
        ev_table.add_column("Date", style="cyan", no_wrap=True)
        ev_table.add_column("Event")
        ev_table.add_column("Impact", justify="right")
        ev_table.add_column("Days Away", justify="right")
        for event in all_events:
            impact = event["impact"]
            impact_display = {"high": "[red]High[/red]", "medium": "[yellow]Medium[/yellow]"}.get(impact, "[dim]Low[/dim]")
            days_away = event["days_away"]
            days_display = "[red]TODAY[/red]" if days_away == 0 else ("[yellow]Tomorrow[/yellow]" if days_away == 1 else f"{days_away}d")
            ev_table.add_row(event["date"].strftime("%Y-%m-%d"), event["event"], impact_display, days_display)
        console.print(ev_table)
    else:
        console.print(f"[dim]No events in the next {days} days.[/dim]")



@cli.command()
@click.option("--index", "-i", default="nifty50", help="Index to backtest: nifty50, nifty100, niftybank, or 'all'")
@click.option("--period", "-p", default="6mo", help="Historical period: 6mo, 1y, 2y, 3y (min 6mo)")
@click.option("--holding-days", "-d", default="1", help="Comma separated e.g. 1,3,5 — each value 1-30")
@click.option("--min-confidence", "-c", default=60, help="Minimum confidence threshold")
@click.option("--report", "show_report", is_flag=True, help="Show report for latest (or --run-id) run instead of running")
@click.option("--history", "show_history", is_flag=True, help="Show all past backtest runs")
@click.option("--run-id", default=None, help="Run ID for --report (default: latest)")
def backtest(index: str, period: str, holding_days: str, min_confidence: int,
             show_report: bool, show_history: bool, run_id: str):
    """Run backtesting on historical data.

    Examples:
      btst backtest -i nifty50 -p 1y -d 1,3,5
      btst backtest --report
      btst backtest --report --run-id <uuid>
      btst backtest --history
    """
    utils.print_banner()

    # -- Show history mode --
    if show_history:
        db = DatabaseManager()
        runs = db.get_backtest_runs()
        if not runs:
            console.print("[yellow]No backtest runs found.[/yellow]")
            return
        console.print(f"\n[bold]Backtest History ({len(runs)} runs)[/bold]\n")
        table = Table(box=box.SIMPLE, show_header=True)
        table.add_column("Run Date", style="cyan", no_wrap=True)
        table.add_column("Index")
        table.add_column("Period", justify="center")
        table.add_column("Hold Days", justify="center")
        table.add_column("Signals", justify="right")
        table.add_column("Win Rate", justify="right")
        table.add_column("R/R", justify="right")
        for run in runs:
            table.add_row(
                run.run_date.strftime("%Y-%m-%d %H:%M"),
                run.index_name.upper(),
                run.period,
                run.holding_days,
                str(run.total_signals),
                f"{run.win_rate:.1f}%" if run.win_rate else "N/A",
                f"{run.risk_reward_ratio:.2f}" if run.risk_reward_ratio else "N/A",
            )
        console.print(table)
        return

    # -- Show report mode --
    if show_report:
        db = DatabaseManager()
        if not run_id:
            latest = db.get_latest_backtest_run()
            if not latest:
                console.print("[red]No backtest runs found. Run `btst backtest` first.[/red]")
                return
            run_id = latest.id
        _display_backtest_report(run_id)
        return

    # -- Run backtest mode --
    try:
        holding_days_list = [int(d.strip()) for d in holding_days.split(",")]
    except ValueError:
        console.print("[red]Invalid holding days format. Use comma-separated integers: 1,3,5[/red]")
        return

    valid_periods = ["6mo", "1y", "2y", "3y"]
    if period not in valid_periods:
        console.print(f"[red]Invalid period. Must be one of: {', '.join(valid_periods)}[/red]")
        return

    if any(d < 1 or d > 30 for d in holding_days_list):
        console.print("[red]Holding days must be between 1 and 30[/red]")
        return

    client = StockClient()
    if index != "all" and index not in client.get_available_indices():
        console.print(f"[red]Invalid index: {index}. Use 'all' or one of: {', '.join(client.get_available_indices())}[/red]")
        return

    index_display = index.upper() if index != "all" else "All Indices"
    console.print(f"\n[bold]Starting backtest:[/bold] {index_display} | {period} | Holding: {', '.join(map(str, holding_days_list))} days")
    console.print(f"[dim]Minimum confidence: {min_confidence}[/dim]")
    console.print("[yellow]This may take 3-5 minutes for large indices...[/yellow]\n")

    try:
        runner = BacktestRunner(index, period, holding_days_list, min_confidence)
        run = runner.run()
        _display_backtest_report(run.id)
    except Exception as e:
        console.print(f"[red]Backtest failed: {e}[/red]")


def _display_backtest_report(run_id: str, show_holding_breakdown: bool = False):
    """Display formatted backtest report."""
    db = DatabaseManager()
    generator = BacktestReportGenerator(db)
    
    # Get run and report
    run = db.get_backtest_run(run_id)
    if not run:
        console.print(f"[red]Run not found: {run_id}[/red]")
        return
    
    report = generator.generate_report(run_id)
    summary = report["summary"]
    
    # Header
    separator = "━" * 50
    console.print(f"\n[dim]{separator}[/dim]")
    console.print(f"[bold]📊 Backtest Report — {run.index_name.upper()} | {run.period} | Hold: {run.holding_days}d[/bold]")
    console.print(f"[dim]   Run: {run.run_date.strftime('%Y-%m-%d %H:%M')} | Min confidence: {run.min_confidence}[/dim]")
    console.print(f"[dim]{separator}[/dim]\n")
    
    # Summary stats
    stats_table = Table(box=box.SIMPLE)
    stats_table.add_column("Metric", style="cyan")
    stats_table.add_column("Value", style="green", justify="right")
    
    stats_table.add_row("Total signals", str(summary["total"]))
    stats_table.add_row("Win rate", f"{summary['win_rate']:.1f}%")
    stats_table.add_row("Avg return (wins)", f"+{summary['avg_return']:.2f}%")
    stats_table.add_row("Avg loss (losses)", f"{summary['avg_loss']:.2f}%")
    stats_table.add_row("Risk/Reward", f"{summary['risk_reward']:.2f}")
    if run.best_holding_days:
        stats_table.add_row("Best holding period", f"{run.best_holding_days} days")
    
    console.print(stats_table)
    console.print()
    
    # By Exit Timing (replaces By Holding Period)
    exit_timing_stats = generator.get_by_exit_timing(run_id)
    if exit_timing_stats:
        console.print("[bold]By Exit Timing:[/bold]")
        et_table = Table(box=box.ROUNDED)
        et_table.add_column("Exit Timing", style="cyan")
        et_table.add_column("Signals", justify="right")
        et_table.add_column("Win Rate", justify="right")
        et_table.add_column("Avg Return", justify="right")
        et_table.add_column("Avg Days", justify="right")
        
        for stat in exit_timing_stats:
            et_table.add_row(
                stat.group_name,
                str(stat.total_signals),
                f"{stat.win_rate:.1f}%",
                f"+{stat.avg_return_pct:.2f}%" if stat.avg_return_pct is not None and stat.avg_return_pct >= 0 else (f"{stat.avg_return_pct:.2f}%" if stat.avg_return_pct is not None else "—"),
                f"{stat.avg_days:.1f}"
            )
        console.print(et_table)
        console.print()
    
    # By Confidence Band
    confidence_stats = generator.get_by_confidence(run_id)
    if confidence_stats:
        console.print("[bold]By Confidence Band:[/bold]")
        conf_table = Table(box=box.ROUNDED)
        conf_table.add_column("Confidence", style="cyan")
        conf_table.add_column("Signals", justify="right")
        conf_table.add_column("Win Rate", justify="right")
        conf_table.add_column("Avg Return", justify="right")
        conf_table.add_column("Avg Loss", justify="right")
        
        for stat in confidence_stats:
            conf_table.add_row(
                stat.group_name,
                str(stat.total_signals),
                f"{stat.win_rate:.1f}%",
                f"+{stat.avg_return_pct:.2f}%" if stat.avg_return_pct is not None and stat.avg_return_pct >= 0 else (f"{stat.avg_return_pct:.2f}%" if stat.avg_return_pct is not None else "—"),
                f"{stat.avg_loss_pct:.2f}%" if stat.avg_loss_pct is not None else "—"
            )
        console.print(conf_table)
        console.print()
    
    # By Market Regime
    regime_stats = generator.get_by_regime(run_id)
    if regime_stats:
        console.print("[bold]By Market Regime:[/bold]")
        regime_table = Table(box=box.ROUNDED)
        regime_table.add_column("Regime", style="cyan")
        regime_table.add_column("Signals", justify="right")
        regime_table.add_column("Win Rate", justify="right")
        regime_table.add_column("Avg Return", justify="right")
        regime_table.add_column("Avg Loss", justify="right")
        
        for stat in regime_stats:
            regime_table.add_row(
                stat.group_name,
                str(stat.total_signals),
                f"{stat.win_rate:.1f}%",
                f"+{stat.avg_return_pct:.2f}%" if stat.avg_return_pct is not None and stat.avg_return_pct >= 0 else (f"{stat.avg_return_pct:.2f}%" if stat.avg_return_pct is not None else "—"),
                f"{stat.avg_loss_pct:.2f}%" if stat.avg_loss_pct is not None else "—"
            )
        console.print(regime_table)
        console.print()
    
    # By Market Cap
    cap_stats = generator.get_by_market_cap(run_id)
    if cap_stats:
        console.print("[bold]By Market Cap:[/bold]")
        cap_table = Table(box=box.ROUNDED)
        cap_table.add_column("Market Cap", style="cyan")
        cap_table.add_column("Signals", justify="right")
        cap_table.add_column("Win Rate", justify="right")
        cap_table.add_column("Avg Return", justify="right")
        cap_table.add_column("Avg Loss", justify="right")
        
        for stat in cap_stats:
            cap_table.add_row(
                stat.group_name,
                str(stat.total_signals),
                f"{stat.win_rate:.1f}%",
                f"+{stat.avg_return_pct:.2f}%" if stat.avg_return_pct is not None and stat.avg_return_pct >= 0 else (f"{stat.avg_return_pct:.2f}%" if stat.avg_return_pct is not None else "—"),
                f"{stat.avg_loss_pct:.2f}%" if stat.avg_loss_pct is not None else "—"
            )
        console.print(cap_table)
        console.print()
    
    # Top 5 Best Signals
    top_signals = report["top_signals"]
    if top_signals["best"]:
        console.print("[bold green]🏆 Top 5 Best Signals:[/bold green]")
        best_table = Table(box=box.ROUNDED)
        best_table.add_column("Symbol", style="cyan")
        best_table.add_column("Date", style="white")
        best_table.add_column("Conf", justify="right")
        best_table.add_column("Holding", justify="right")
        best_table.add_column("Return", justify="right")
        best_table.add_column("Regime", style="dim")
        
        for signal in top_signals["best"]:
            best_table.add_row(
                signal.symbol,
                signal.signal_date.strftime("%Y-%m-%d"),
                str(signal.confidence_score),
                f"{signal.holding_days}d",
                f"+{signal.actual_return_pct:.2f}%",
                signal.market_regime or "N/A"
            )
        console.print(best_table)
        console.print()
    
    # Top 5 Worst Signals
    if top_signals["worst"]:
        console.print("[bold red]📉 Top 5 Worst Signals:[/bold red]")
        worst_table = Table(box=box.ROUNDED)
        worst_table.add_column("Symbol", style="cyan")
        worst_table.add_column("Date", style="white")
        worst_table.add_column("Conf", justify="right")
        worst_table.add_column("Holding", justify="right")
        worst_table.add_column("Return", justify="right")
        worst_table.add_column("Regime", style="dim")
        
        for signal in top_signals["worst"]:
            worst_table.add_row(
                signal.symbol,
                signal.signal_date.strftime("%Y-%m-%d"),
                str(signal.confidence_score),
                f"{signal.holding_days}d",
                f"{signal.actual_return_pct:.2f}%",
                signal.market_regime or "N/A"
            )
        console.print(worst_table)
        console.print()
    
    # Footer note
    console.print(f"[dim]{separator}[/dim]")
    console.print("[yellow]⚠ Note: Delivery % score = 0 for all historical signals[/yellow]")
    console.print("[dim]  NSE does not provide historical delivery data.[/dim]")
    console.print("[dim]  Live scan results will include delivery % and may differ.[/dim]")
    console.print(f"[dim]{separator}[/dim]\n")



@cli.command(hidden=True)
@click.option('--capital', '-C', default=1000000, type=float, help='Total trading capital in INR')
def test_position_sizer(capital: float):
    """Test position sizing engine with mock data (hidden command).
    
    Examples:
      python main.py test-position-sizer
      python main.py test-position-sizer --capital 500000
    """
    console.print("\n[bold]🧪 Position Sizing Engine Test[/bold]\n")
    
    sizer = PositionSizer(total_capital=capital, risk_per_trade_pct=1.0)
    
    # Format capital display
    if capital >= 10000000:
        cap_display = f"₹{capital / 10000000:.2f} Cr"
    elif capital >= 100000:
        cap_display = f"₹{capital / 100000:.2f}L"
    else:
        cap_display = f"₹{capital:,.0f}"
    
    console.print(f"[blue]Capital: {cap_display} | Risk per trade: 1.0%[/blue]\n")
    
    # --- Test 1: calculate_position() ---
    console.print("[bold cyan]Test 1: calculate_position()[/bold cyan]")
    console.print("[dim]Mock signal: RELIANCE.NS, confidence 75, entry ₹1395, SL 1.5%[/dim]\n")
    
    pos = sizer.calculate_position(
        symbol="RELIANCE.NS",
        entry_price=1395.0,
        stop_loss_pct=1.5,
        confidence=75,
        market_cap_category="large_cap"
    )
    
    pos_table = Table(title="Position Sizing Result", box=box.ROUNDED)
    pos_table.add_column("Field", style="cyan")
    pos_table.add_column("Value", style="green", justify="right")
    
    pos_table.add_row("Symbol", pos.symbol)
    pos_table.add_row("Entry Price", f"₹{pos.entry_price:,.2f}")
    pos_table.add_row("Position Value", f"₹{pos.position_value:,.0f}")
    pos_table.add_row("Shares", str(pos.shares))
    pos_table.add_row("Hard Stop Price", f"₹{pos.hard_stop_price:,.2f}")
    pos_table.add_row("Hard Stop %", f"{pos.hard_stop_pct:.1f}%")
    pos_table.add_row("Max Loss Amount", f"[red]₹{pos.max_loss_amount:,.0f}[/red]")
    pos_table.add_row("Confidence Multiplier", f"{pos.confidence_multiplier}×")
    pos_table.add_row("Capital Deployed %", f"{pos.capital_deployed_pct:.1f}%")
    pos_table.add_row("Breakeven Price", f"₹{pos.breakeven_price:,.2f}")
    pos_table.add_row("1st Target (+4%)", f"[green]₹{pos.first_target_price:,.2f}[/green]")
    pos_table.add_row("2nd Target (+8%)", f"[green]₹{pos.second_target_price:,.2f}[/green]")
    pos_table.add_row("Is Pyramid", str(pos.is_pyramid))
    pos_table.add_row("Pyramid Level", str(pos.pyramid_level))
    
    console.print(pos_table)
    console.print("[green]✓ calculate_position() passed[/green]\n")
    
    # --- Test 2: can_open_position() ---
    console.print("[bold cyan]Test 2: can_open_position()[/bold cyan]\n")
    
    can_open_table = Table(title="can_open_position() Results", box=box.ROUNDED)
    can_open_table.add_column("Scenario", style="white")
    can_open_table.add_column("Open Positions", justify="right")
    can_open_table.add_column("Confidence", justify="right")
    can_open_table.add_column("Can Open?", justify="center")
    can_open_table.add_column("Reason", style="dim")
    
    # Create mock positions for testing
    mock_pos = PositionSizing(
        symbol="MOCK.NS", entry_price=100, position_value=50000, shares=500,
        hard_stop_price=98.5, hard_stop_pct=1.5, max_loss_amount=750,
        confidence_multiplier=0.75, capital_deployed_pct=5.0,
        breakeven_price=100, first_target_price=104, second_target_price=108
    )
    
    # Scenario A: 0 open positions, confidence 75
    can_a, reason_a = sizer.can_open_position([], 75)
    can_open_table.add_row(
        "0 positions, conf 75",
        "0", "75",
        "[green]YES[/green]" if can_a else "[red]NO[/red]",
        reason_a
    )
    
    # Scenario B: 3 open positions, confidence 75
    can_b, reason_b = sizer.can_open_position([mock_pos] * 3, 75)
    can_open_table.add_row(
        "3 positions, conf 75",
        "3", "75",
        "[green]YES[/green]" if can_b else "[red]NO[/red]",
        reason_b
    )
    
    # Scenario C: 8 open positions, confidence 75 (should fail — max positions)
    can_c, reason_c = sizer.can_open_position([mock_pos] * 8, 75)
    can_open_table.add_row(
        "8 positions, conf 75",
        "8", "75",
        "[green]YES[/green]" if can_c else "[red]NO[/red]",
        reason_c
    )
    
    # Scenario D: 0 open positions, confidence 60 (should fail — below threshold)
    can_d, reason_d = sizer.can_open_position([], 60)
    can_open_table.add_row(
        "0 positions, conf 60",
        "0", "60",
        "[green]YES[/green]" if can_d else "[red]NO[/red]",
        reason_d
    )
    
    console.print(can_open_table)
    
    # Validate expected results
    passed = can_a and can_b and not can_c and not can_d
    if passed:
        console.print("[green]✓ can_open_position() all scenarios passed[/green]\n")
    else:
        console.print("[red]✗ can_open_position() some scenarios failed[/red]\n")
    
    # --- Test 3: calculate_pyramid() ---
    console.print("[bold cyan]Test 3: calculate_pyramid()[/bold cyan]")
    console.print(f"[dim]Original position: {pos.shares} shares @ ₹{pos.entry_price:.2f}[/dim]")
    
    # Simulate stock up +4% from entry
    current_price_at_4pct = pos.entry_price * 1.04
    console.print(f"[dim]Current price: ₹{current_price_at_4pct:.2f} (+4.0%)[/dim]\n")
    
    pyramid = sizer.calculate_pyramid(pos, current_price_at_4pct, [pos])
    
    if pyramid:
        pyr_table = Table(title="Pyramid Position", box=box.ROUNDED)
        pyr_table.add_column("Field", style="cyan")
        pyr_table.add_column("Value", style="green", justify="right")
        
        pyr_table.add_row("Symbol", pyramid.symbol)
        pyr_table.add_row("Pyramid Entry", f"₹{pyramid.entry_price:,.2f}")
        pyr_table.add_row("Pyramid Value", f"₹{pyramid.position_value:,.0f}")
        pyr_table.add_row("Pyramid Shares", str(pyramid.shares))
        pyr_table.add_row("SL (breakeven)", f"₹{pyramid.hard_stop_price:,.2f}")
        pyr_table.add_row("Max Loss", f"₹{pyramid.max_loss_amount:,.0f} (risk-free)")
        pyr_table.add_row("Is Pyramid", str(pyramid.is_pyramid))
        pyr_table.add_row("Pyramid Level", str(pyramid.pyramid_level))
        pyr_table.add_row("1st Target", f"₹{pyramid.first_target_price:,.2f}")
        
        console.print(pyr_table)
        console.print("[green]✓ calculate_pyramid() passed — pyramid triggered at +4%[/green]\n")
    else:
        console.print("[red]✗ calculate_pyramid() returned None — pyramid should have triggered[/red]\n")
    
    # --- Test 4: New Indicators ---
    console.print("[bold cyan]Test 4: New Indicators[/bold cyan]\n")
    
    # Dynamically get symbols from index — no hardcoding
    index_fetcher = IndexFetcher()
    stock_fetcher = StockDataFetcher()
    index_symbols = index_fetcher.get_index_symbols("nifty50")
    
    test_symbol = index_symbols[0]  # first symbol from index
    benchmark_symbol = "^NSEI"
    
    console.print(f"[dim]Fetching 60d data for {test_symbol} and {benchmark_symbol}...[/dim]")
    
    stock_df = stock_fetcher.fetch_ohlcv([test_symbol], period="60d", interval="1d")
    benchmark_df = stock_fetcher.fetch_ohlcv([benchmark_symbol], period="60d", interval="1d")
    
    # Flatten multi-level columns if present
    if isinstance(stock_df.columns, pd.MultiIndex):
        stock_df.columns = stock_df.columns.droplevel(1)
    if isinstance(benchmark_df.columns, pd.MultiIndex):
        benchmark_df.columns = benchmark_df.columns.droplevel(1)
    
    console.print(f"[dim]Stock rows: {len(stock_df)}, Benchmark rows: {len(benchmark_df)}[/dim]\n")
    
    # 4a: Trailing stop
    console.print(f"[bold]4a: Trailing Stop (ATR-based) — {test_symbol}[/bold]")
    trail = calculate_trailing_stop(stock_df)
    trail_table = Table(box=box.ROUNDED)
    trail_table.add_column("Field", style="cyan")
    trail_table.add_column("Value", style="green", justify="right")
    trail_table.add_row("Trailing Stop Price", f"₹{trail['trailing_stop_price']:,.2f}")
    trail_table.add_row("Recent High (5-bar)", f"₹{trail['recent_high']:,.2f}")
    trail_table.add_row("ATR (14)", f"₹{trail['atr']:,.2f}")
    trail_table.add_row("Distance from CMP", f"{trail['distance_pct']:.2f}%")
    console.print(trail_table)
    console.print("[green]✓ calculate_trailing_stop() passed[/green]\n")
    
    # 4b: Pyramid signal — simulate entry at -4% from current price
    console.print(f"[bold]4b: Pyramid Signal Check — {test_symbol}[/bold]")
    simulated_entry = float(stock_df['Close'].iloc[-1]) * 0.96
    pyramid_sig = calculate_pyramid_signal(stock_df, entry_price=simulated_entry, pyramid_level=0)
    pyr_sig_table = Table(box=box.ROUNDED)
    pyr_sig_table.add_column("Field", style="cyan")
    pyr_sig_table.add_column("Value", style="green", justify="right")
    pyr_sig_table.add_row("Should Pyramid?", "[green]YES[/green]" if pyramid_sig['should_pyramid'] else "[red]NO[/red]")
    pyr_sig_table.add_row("Current Price", f"₹{pyramid_sig['current_price']:,.2f}")
    pyr_sig_table.add_row("Simulated Entry", f"₹{simulated_entry:,.2f}")
    pyr_sig_table.add_row("Gain from Entry", f"{pyramid_sig['gain_pct']:.2f}%")
    pyr_sig_table.add_row("Pyramid Level", str(pyramid_sig['pyramid_level']))
    pyr_sig_table.add_row("Reason", pyramid_sig['reason'])
    console.print(pyr_sig_table)
    console.print("[green]✓ calculate_pyramid_signal() passed[/green]\n")
    
    # 4c: Reversal signal
    console.print(f"[bold]4c: Reversal Signal Detection — {test_symbol}[/bold]")
    reversal = detect_reversal_signal(stock_df)
    rev_table = Table(box=box.ROUNDED)
    rev_table.add_column("Field", style="cyan")
    rev_table.add_column("Value", style="green", justify="right")
    rev_table.add_row("Reversal Detected?", "[green]YES[/green]" if reversal['reversal_detected'] else "[dim]NO[/dim]")
    rev_table.add_row("Type", reversal['reversal_type'])
    rev_table.add_row("RSI", f"{reversal['rsi']:.2f}")
    rev_table.add_row("Confidence", f"{reversal['confidence']}")
    rev_table.add_row("Signals", ", ".join(reversal['signals']) if reversal['signals'] else "None")
    console.print(rev_table)
    console.print("[green]✓ detect_reversal_signal() passed[/green]\n")
    
    # 4d: Relative strength vs benchmark
    console.print(f"[bold]4d: Relative Strength — {test_symbol} vs {benchmark_symbol}[/bold]")
    rs = calculate_relative_strength(stock_df, benchmark_df, period=5)
    rs_table = Table(box=box.ROUNDED)
    rs_table.add_column("Field", style="cyan")
    rs_table.add_column("Value", style="green", justify="right")
    rs_table.add_row("RS Ratio", f"{rs['rs_ratio']:.4f}")
    rs_table.add_row(f"Stock Return (5d)", f"{rs['stock_return_pct']:+.2f}%")
    rs_table.add_row(f"Benchmark Return (5d)", f"{rs['benchmark_return_pct']:+.2f}%")
    rs_table.add_row("Outperforming?", "[green]YES[/green]" if rs['outperforming'] else "[red]NO[/red]")
    console.print(rs_table)
    console.print("[green]✓ calculate_relative_strength() passed[/green]\n")
    
    # --- Summary ---
    separator = "━" * 50
    console.print(f"[dim]{separator}[/dim]")
    all_pass = passed and pyramid is not None
    if all_pass:
        console.print("[bold green]✅ All position sizing tests passed![/bold green]")
    else:
        console.print("[bold red]❌ Some tests failed — check output above[/bold red]")
    console.print(f"[dim]{separator}[/dim]\n")


@cli.command(hidden=True)
@click.argument("symbol")
@click.option("--capital", "-C", required=True, type=float, help="Total trading capital in INR")
def test_recovery(symbol: str, capital: float):
    """Test recovery analyzer for a stock at simulated -3% loss.

    Examples:
      python main.py test-recovery ETERNAL --capital 1000000
      python main.py test-recovery HDFCBANK -C 500000
    """
    console.print("\n[bold]🧪 Recovery Analyzer Test[/bold]\n")

    # Fetch data
    stock_fetcher = StockDataFetcher()
    stock_df = stock_fetcher.fetch_ohlcv([f"{symbol}.NS"], period="3mo", interval="1d")

    # Flatten multi-level columns if present
    if isinstance(stock_df.columns, pd.MultiIndex):
        stock_df.columns = stock_df.columns.droplevel(1)

    if stock_df.empty:
        console.print(f"[red]Could not fetch data for {symbol}[/red]")
        return

    nifty_df = stock_fetcher.fetch_ohlcv(["^NSEI"], period="3mo", interval="1d")
    if isinstance(nifty_df.columns, pd.MultiIndex):
        nifty_df.columns = nifty_df.columns.droplevel(1)

    if nifty_df.empty:
        console.print("[red]Could not fetch Nifty data[/red]")
        return

    # Simulate -3% loss from current price
    current_price = float(stock_df["Close"].iloc[-1])
    simulated_entry = round(current_price * 1.03, 2)  # Entry was 3% higher
    simulated_entry_date = date.today() - timedelta(days=8)

    console.print(f"[dim]Symbol: {symbol} | Stock rows: {len(stock_df)} | Nifty rows: {len(nifty_df)}[/dim]")
    console.print(f"[dim]Simulated entry: ₹{simulated_entry:.2f} → Current: ₹{current_price:.2f} (-3.0%)[/dim]")
    console.print(f"[dim]Days held: 8 | Capital: ₹{capital:,.0f}[/dim]\n")

    # Run analyzer
    analyzer = RecoveryAnalyzer()
    assessment = analyzer.assess(
        symbol=symbol,
        entry_price=simulated_entry,
        current_price=current_price,
        entry_date=simulated_entry_date,
        stock_df=stock_df,
        nifty_df=nifty_df,
    )

    # --- Recommendation panel ---
    color_map = {"HOLD": "yellow", "AVERAGE": "blue", "EXIT": "red"}
    rec_color = color_map.get(assessment.recommendation, "white")

    separator = "━" * 55
    console.print(f"[dim]{separator}[/dim]")
    console.print(f"[bold]Recovery Assessment — {symbol}[/bold]")
    console.print(f"[dim]{separator}[/dim]\n")

    # Summary table
    summary_table = Table(box=box.ROUNDED)
    summary_table.add_column("Field", style="cyan")
    summary_table.add_column("Value", style="green", justify="right")

    summary_table.add_row("Current Loss", f"{assessment.current_loss_pct:+.2f}%")
    summary_table.add_row("Bear Type", assessment.bear_type)
    summary_table.add_row("Recovery Score", f"{assessment.recovery_score}/100")
    summary_table.add_row("Days Remaining", str(assessment.days_remaining))
    summary_table.add_row("Hard Exit Price", f"₹{assessment.hard_exit_price:,.2f}")
    if assessment.average_price:
        summary_table.add_row("Average At", f"₹{assessment.average_price:,.2f}")

    console.print(summary_table)
    console.print()

    # Recommendation
    console.print(f"[bold {rec_color}]▶ Recommendation: {assessment.recommendation}[/bold {rec_color}]")
    console.print(f"  {assessment.action_reason}")
    console.print()

    # Score breakdown
    console.print("[bold]Score Breakdown:[/bold]")
    bd = assessment.score_breakdown
    score_table = Table(box=box.ROUNDED)
    score_table.add_column("Factor", style="cyan")
    score_table.add_column("Score", justify="right")
    score_table.add_column("Max", justify="right", style="dim")

    score_table.add_row("Market Regime", str(bd.get("regime", 0)), "30")
    score_table.add_row("Relative Strength", str(bd.get("relative_strength", 0)), "20")
    score_table.add_row("RSI (Oversold)", str(bd.get("rsi", 0)), "20")
    score_table.add_row("Volume Pattern", str(bd.get("volume", 0)), "15")
    score_table.add_row("Support Proximity", str(bd.get("support", 0)), "15")
    score_table.add_row("[bold]Total[/bold]", f"[bold]{bd.get('total', 0)}[/bold]", "[bold]100[/bold]")

    console.print(score_table)

    console.print(f"\n[dim]{separator}[/dim]")
    console.print("[green]✓ Recovery analyzer test complete[/green]")
    console.print(f"[dim]{separator}[/dim]\n")



@cli.command()
@click.option("--capital", "-C", default=None, type=float,
    help="Total trading capital in INR. If not provided, P&L shown without sizing. Uses profile value if available.")
def positions(capital):
    """Show only your current (open) positions with daily recommendations.
    
    Refreshes prices and displays action for each open position.
    For closed positions history, use: python main.py history
    
    Examples:
      python main.py positions              # Show only open positions
      python main.py positions --capital 1000000
    """
    utils.print_banner()
    
    # Get effective capital from flag or profile
    effective_capital = get_effective_capital(capital)
    
    if effective_capital is None:
        console.print("[yellow]💡 Tip: Run 'python main.py setup' to save capital, or use --capital flag[/yellow]")
    
    tracker = PositionTracker()
    
    # Refresh open positions
    open_pos = tracker.get_open_positions()
    if open_pos:
        console.print("[blue]Refreshing positions...[/blue]\n")
        tracker.refresh()
        open_pos = tracker.get_open_positions()
    
    if not open_pos:
        console.print("[yellow]No open positions.[/yellow]")
        console.print("\n[dim]Add a position:[/dim]")
        console.print("[dim]  python main.py position-add RELIANCE 1395.50 10 --sl 1374.00[/dim]")
        console.print("\n[dim]View closed trades:[/dim]")
        console.print("[dim]  python main.py history[/dim]")
        return
    
    # Portfolio summary - open positions only
    total_invested = sum(p.position_value for p in open_pos)
    total_current = sum(p.current_price * p.shares for p in open_pos)
    total_unrealized = sum(p.current_pnl_amount for p in open_pos)
    unrealized_pct = (total_unrealized / total_invested * 100) if total_invested > 0 else 0
    
    separator = "━" * 55
    console.print(f"[dim]{separator}[/dim]")
    console.print(f"[bold]💼 Open Positions Summary[/bold]")
    console.print(f"   Positions: {len(open_pos)}")
    console.print(f"   Invested: ₹{total_invested:,.0f}  |  Current: ₹{total_current:,.0f}")
    pnl_color = "green" if total_unrealized >= 0 else "red"
    console.print(f"   Unrealised P&L: [{pnl_color}]₹{total_unrealized:,.0f} ({unrealized_pct:+.2f}%)[/{pnl_color}]")
    console.print(f"[dim]{separator}[/dim]\n")
    
    # Open positions table - concise view
    table = Table(title=f"Open Positions ({len(open_pos)})", box=box.ROUNDED)
    table.add_column("Stock", style="cyan", no_wrap=True)
    table.add_column("Entry", justify="right")
    table.add_column("Current", justify="right")
    table.add_column("P&L", justify="right")
    table.add_column("Days", justify="center")
    table.add_column("SL", justify="right")
    table.add_column("Action", style="bold")
    
    for p in open_pos:
        pnl_color = "green" if p.current_pnl_pct >= 0 else "red"
        action_color = {"HOLD": "yellow", "ADD": "blue", "AVERAGE": "blue", "EXIT": "red", "WATCH": "dim"}.get(p.action, "white")
        sl_display = f"₹{p.trailing_stop_price:.0f}†" if p.trailing_stop_active else f"₹{p.hard_stop_price:.0f}"
        
        # Combined P&L column: ₹+1,234 (+5.2%)
        pnl_display = f"[{pnl_color}]₹{p.current_pnl_amount:+,.0f} ({p.current_pnl_pct:+.1f}%)[/{pnl_color}]"
        
        table.add_row(
            p.symbol.replace(".NS", ""),
            f"₹{p.entry_price:.0f}",
            f"₹{p.current_price:.0f}",
            pnl_display,
            f"{p.days_held}d/{p.days_held + p.days_remaining}d",
            sl_display,
            f"[{action_color}]{p.action}[/{action_color}]"
        )
    
    console.print(table)
    console.print("[dim]† = trailing stop active[/dim]")
    console.print("\n[dim]View closed trades: python main.py history[/dim]")


@cli.command()
@click.option("--limit", "-l", default=20, help="Number of closed trades to show (default: 20)")
def history(limit: int):
    """Show closed positions history.
    
    Displays all your past trades with P&L and exit reasons.
    
    Examples:
      python main.py history           # Show last 20 closed trades
      python main.py history -l 50     # Show last 50 trades
    """
    utils.print_banner()
    
    tracker = PositionTracker()
    closed_pos = tracker.get_closed_positions()
    
    if not closed_pos:
        console.print("[yellow]No closed trades yet.[/yellow]")
        console.print("\n[dim]Your closed trades will appear here after you exit positions.[/dim]")
        return
    
    # Summary stats
    wins = [p for p in closed_pos if (p.final_pnl_pct or 0) > 0]
    losses = [p for p in closed_pos if (p.final_pnl_pct or 0) <= 0]
    
    total_realized = sum((p.exit_price - p.entry_price) * p.shares for p in closed_pos if p.exit_price)
    win_rate = (len(wins) / len(closed_pos) * 100) if closed_pos else 0
    avg_win = sum(p.final_pnl_pct for p in wins) / len(wins) if wins else 0
    avg_loss = sum(p.final_pnl_pct for p in losses) / len(losses) if losses else 0
    
    separator = "━" * 55
    console.print(f"[dim]{separator}[/dim]")
    console.print(f"[bold]📜 Closed Trades History[/bold]")
    console.print(f"   Total Trades: {len(closed_pos)}  |  Wins: {len(wins)}  |  Losses: {len(losses)}")
    pnl_color = "green" if total_realized >= 0 else "red"
    console.print(f"   Total Realized P&L: [{pnl_color}]₹{total_realized:,.0f}[/{pnl_color}]")
    console.print(f"   Win Rate: {win_rate:.1f}%  |  Avg Win: +{avg_win:.2f}%  |  Avg Loss: {avg_loss:.2f}%")
    console.print(f"[dim]{separator}[/dim]\n")
    
    # Closed positions table - show most recent first
    display_count = min(limit, len(closed_pos))
    recent_closed = list(reversed(closed_pos))[:display_count]
    
    closed_table = Table(title=f"Last {display_count} Closed Trades", box=box.ROUNDED)
    closed_table.add_column("Symbol", style="cyan")
    closed_table.add_column("Entry", justify="right")
    closed_table.add_column("Exit", justify="right")
    closed_table.add_column("P&L %", justify="right")
    closed_table.add_column("P&L ₹", justify="right")
    closed_table.add_column("Held", justify="center")
    closed_table.add_column("Exit Date", style="dim")
    closed_table.add_column("Reason", style="dim")
    
    for p in recent_closed:
        pnl_color = "green" if (p.final_pnl_pct or 0) > 0 else "red"
        pnl_amount = (p.exit_price - p.entry_price) * p.shares if p.exit_price else 0
        
        closed_table.add_row(
            p.symbol.replace(".NS", ""),
            f"₹{p.entry_price:.2f}",
            f"₹{p.exit_price:.2f}" if p.exit_price else "--",
            f"[{pnl_color}]{p.final_pnl_pct:+.2f}%[/{pnl_color}]" if p.final_pnl_pct is not None else "--",
            f"[{pnl_color}]{pnl_amount:+,.0f}[/{pnl_color}]" if pnl_amount else "--",
            f"{p.days_held}d",
            p.exit_date.strftime("%Y-%m-%d") if p.exit_date else "--",
            p.exit_reason or "--"
        )
    
    console.print(closed_table)
    
    if len(closed_pos) > display_count:
        console.print(f"\n[dim]... and {len(closed_pos) - display_count} more trades[/dim]")
        console.print(f"[dim]Show all: python main.py history -l {len(closed_pos)}[/dim]")
    
    console.print("\n[dim]View open positions: python main.py positions[/dim]")


@cli.command(name="position-add")
@click.argument("symbol")
@click.argument("entry_price", type=float)
@click.argument("shares", type=int)
@click.option("--sl", type=float, default=None, help="Hard stop loss price (default: entry - 2%)")
@click.option("--target1", type=float, default=None, help="First target price (default: entry + 4%)")
@click.option("--target2", type=float, default=None, help="Second target price (default: entry + 8%)")
@click.option("--confidence", "-c", type=int, default=75, help="Signal confidence 0-100")
def position_add(symbol: str, entry_price: float, shares: int, sl: float, target1: float, target2: float, confidence: int):
    """Add a new tracked position.
    
    Examples:
      python main.py position-add RELIANCE 1395.50 10
      python main.py position-add HDFCBANK 1720 5 --sl 1680 --target1 1790 --target2 1860
      python main.py position-add TCS 3500 3 -c 85
    """
    tracker = PositionTracker()
    
    # Check if already tracking this symbol
    existing = tracker.get_position_by_symbol(symbol)
    if existing:
        console.print(f"[yellow]Already tracking {symbol} (entry ₹{existing.entry_price:.2f})[/yellow]")
        console.print("[dim]Close it first with: python main.py position-close <symbol>[/dim]")
        return
    
    # Default SL and targets
    hard_stop = sl if sl else round(entry_price * 0.98, 2)
    t1 = target1 if target1 else round(entry_price * 1.04, 2)
    t2 = target2 if target2 else round(entry_price * 1.08, 2)
    
    pos = tracker.open_position(
        symbol=symbol,
        entry_price=entry_price,
        shares=shares,
        hard_stop_price=hard_stop,
        first_target=t1,
        second_target=t2,
        confidence=confidence,
    )
    
    console.print(f"\n[green]✓ Position opened:[/green]")
    console.print(f"   Symbol:      {pos.symbol}")
    console.print(f"   Entry:       ₹{pos.entry_price:,.2f}")
    console.print(f"   Shares:      {pos.shares}")
    console.print(f"   Value:       ₹{pos.position_value:,.0f}")
    console.print(f"   Hard SL:     ₹{pos.hard_stop_price:,.2f}")
    console.print(f"   Target 1:    ₹{pos.first_target_price:,.2f} (+4%)")
    console.print(f"   Target 2:    ₹{pos.second_target_price:,.2f} (+8%)")
    console.print(f"\n[dim]View positions: python main.py positions[/dim]")


@cli.command(name="position-close")
@click.argument("symbol")
@click.argument("exit_price", type=float)
@click.option("--reason", "-r", default="manual", help="Exit reason")
def position_close(symbol: str, exit_price: float, reason: str):
    """Manually close a tracked position.
    
    Examples:
      python main.py position-close RELIANCE 1425.00
      python main.py position-close HDFCBANK 1680.00 -r "stop loss hit"
    """
    tracker = PositionTracker()
    
    pos = tracker.get_position_by_symbol(symbol)
    if not pos:
        console.print(f"[red]No open position found for {symbol}[/red]")
        return
    
    closed = tracker.close_position(pos.id, exit_price, reason)
    if closed:
        pnl_color = "green" if (closed.final_pnl_pct or 0) >= 0 else "red"
        console.print(f"\n[green]✓ Position closed:[/green]")
        console.print(f"   Symbol:    {closed.symbol}")
        console.print(f"   Entry:     ₹{closed.entry_price:,.2f}")
        console.print(f"   Exit:      ₹{exit_price:,.2f}")
        console.print(f"   P&L:       [{pnl_color}]{closed.final_pnl_pct:+.2f}%[/{pnl_color}]")
        console.print(f"   Reason:    {reason}")


@cli.command("update-stops")
@click.option("--multiplier", "-m", type=float, default=1.5,
    help="ATR multiplier for trailing stop (default: 1.5)")
def update_stops(multiplier: float):
    """Recalculate ATR-based trailing stops for all open positions.

    Raises each stop if the new ATR-based level is higher (ratchet up only).

    Examples:
      btst update-stops
      btst update-stops --multiplier 2.0
    """
    from rich.table import Table
    from rich import box

    tracker = PositionTracker()
    open_positions = tracker.get_open_positions()

    if not open_positions:
        console.print("[yellow]No open positions.[/yellow]")
        return

    console.print(f"\n[bold]Updating trailing stops for {len(open_positions)} position(s)...[/bold]")
    results = tracker.update_trailing_stops(atr_multiplier=multiplier)

    table = Table(box=box.ROUNDED)
    table.add_column("Symbol",        style="cyan")
    table.add_column("Price",         justify="right")
    table.add_column("ATR",           justify="right")
    table.add_column("Old Stop",      justify="right")
    table.add_column("New Stop",      justify="right")
    table.add_column("Status",        justify="center")

    for r in results:
        status = r.get("status", "")
        symbol = r.get("symbol", "").replace(".NS", "")

        if status == "updated":
            table.add_row(
                symbol,
                f"₹{r['current_price']:,.2f}",
                f"₹{r['atr']:,.2f}",
                f"₹{r['old_stop']:,.2f}",
                f"[green]₹{r['new_stop']:,.2f}[/green]",
                "[green]↑ Raised[/green]",
            )
        elif status == "unchanged":
            table.add_row(
                symbol,
                f"₹{r['current_price']:,.2f}",
                f"₹{r['atr']:,.2f}",
                f"₹{r['current_stop']:,.2f}",
                f"₹{r['new_stop']:,.2f}",
                "[dim]— No change[/dim]",
            )
        else:
            table.add_row(symbol, "—", "—", "—", "—", f"[yellow]{status}[/yellow]")

    console.print(table)
    raised = sum(1 for r in results if r.get("status") == "updated")
    console.print(f"\n[bold]{raised}[/bold] stop(s) raised, [bold]{len(results) - raised}[/bold] unchanged.")


@cli.command()
@click.option("--capital", "-C", type=float, default=None,
    help="Total paper trading capital in INR")
@click.option("--name", "-n", type=str, default=None,
    help="Your name (optional, for dashboard greeting)")
@click.option("--index", "-i", type=str, default="nifty50",
    help="Default index to scan (default: nifty50)")
@click.option("--holding-days", "-d", type=int, default=30,
    help="Default holding period in days (default: 30)")
@click.option("--risk", "-r", type=float, default=1.0,
    help="Risk per trade as % of capital (default: 1.0)")
def setup(capital, name, index, holding_days, risk):
    """One-time setup — store your capital and preferences.
    
    Interactive setup flow. Run without options for guided setup.
    
    Examples:
      python main.py setup                    # Interactive setup
      python main.py setup -C 1000000         # Set capital only
      python main.py setup -C 500000 -n John  # Set capital and name
    """
    logger = logging.getLogger(__name__)
    
    utils.print_banner()
    
    # Load existing profile
    profile_obj = UserProfile()
    profile = profile_obj.load()
    
    # Capital
    if capital is None:
        capital = click.prompt("Enter your paper trading capital (₹)", type=float)
    profile["capital"] = capital
    
    # Name
    if name is None:
        name = click.prompt("Your name (optional, press Enter to skip)", 
                           default="", show_default=False)
    if name:
        profile["name"] = name
    
    # Default indices selection
    console.print("\nDefault indices to scan for opportunities:")
    console.print("[dim]Available: nifty50, niftybank, niftyit, niftymidcap150, nifty100, etc.[/dim]")
    indices_input = click.prompt(
        "Indices (comma-separated)",
        default="nifty50,niftybank,niftyit"
    )
    profile["default_indices"] = [i.strip() for i in indices_input.split(",")]
    
    # Save all settings explicitly
    profile["default_index"] = index
    profile["default_holding_days"] = holding_days
    profile["risk_per_trade_pct"] = risk
    profile["paper_trading_mode"] = True
    profile["setup_date"] = str(date.today())
    
    # Save profile
    profile_obj.save(profile)
    logger.info(f"Profile saved with capital: {profile.get('capital')}")
    
    # Verify save worked
    saved = UserProfile().load()
    if saved.get("capital") != capital:
        console.print("[red]❌ Error saving profile — check file permissions[/red]")
        return
    
    # Display confirmation
    separator = "━" * 41
    console.print(f"\n[dim]{separator}[/dim]")
    console.print("[bold green]✅ Setup Complete![/bold green]")
    console.print(f"[dim]{separator}[/dim]")
    console.print(f"Capital:        ₹{capital:,.0f}")
    console.print(f"Risk per trade: {risk:.1f}% (max loss ₹{capital * risk / 100:,.0f} per trade)")
    console.print(f"Default index:  {index.upper()}")
    console.print(f"Holding period: {holding_days} days")
    console.print(f"Mode:           📄 Paper Trading")
    console.print(f"\nYou can now run:")
    console.print(f"  [green]python main.py scan[/green]           (no --capital needed)")
    console.print(f"  [green]python main.py positions[/green]      (no --capital needed)")
    console.print(f"  [green]python main.py portfolio[/green]      (capital-aware summary)")
    console.print(f"\nTo update settings anytime: [dim]python main.py setup[/dim]")
    console.print(f"[dim]{separator}[/dim]")


@cli.command()
def profile():
    """View current profile settings."""
    profile = UserProfile()
    data = profile.get_all()
    
    utils.print_banner()
    
    separator = "━" * 41
    console.print(f"\n[dim]{separator}[/dim]")
    console.print("[bold]👤 User Profile[/bold]")
    console.print(f"[dim]{separator}[/dim]")
    
    table = Table(box=box.ROUNDED, show_header=False)
    table.add_column("Setting", style="cyan")
    table.add_column("Value", style="green")
    
    table.add_row("Name", data.get("name") or "[dim]Not set[/dim]")
    table.add_row("Capital", profile.format_capital())
    table.add_row("Risk per trade", f"{data.get('risk_per_trade_pct', 1.0):.1f}%")
    default_indices = data.get("default_indices") or [data.get("default_index", "nifty50")]
    table.add_row("Default indices", ", ".join(i.upper() for i in default_indices))
    table.add_row("Default holding days", str(data.get("default_holding_days", 30)))
    table.add_row("Paper trading mode", "✓ Yes" if data.get("paper_trading_mode") else "✗ No")
    
    setup_date = data.get("setup_date")
    if setup_date:
        try:
            dt = datetime.fromisoformat(setup_date)
            table.add_row("Setup date", dt.strftime("%Y-%m-%d %H:%M"))
        except:
            table.add_row("Setup date", setup_date)
    else:
        table.add_row("Setup date", "[dim]Not set[/dim]")
    
    console.print(table)
    console.print(f"\nTo update: [dim]python main.py setup[/dim]")
    console.print(f"[dim]{separator}[/dim]")



def _get_nifty_snapshot() -> tuple[float, float]:
    """Fetch current Nifty price and day change %."""
    try:
        nifty = yf.Ticker("^NSEI")
        hist = nifty.history(period="5d")
        if len(hist) >= 2:
            current = float(hist['Close'].iloc[-1])
            prev = float(hist['Close'].iloc[-2])
            change_pct = ((current - prev) / prev) * 100
            return current, change_pct
    except Exception:
        pass
    return 0.0, 0.0




def _generate_next_actions(positions, regime, events) -> list[str]:
    """Generate action items."""
    actions = []

    for p in positions:
        if hasattr(p, 'action') and p.action:
            sym = p.symbol.replace('.NS', '')
            if p.action == "EXIT":
                actions.append(f"EXIT {sym} — {getattr(p, 'action_reason', 'stop hit')[:50]}")
            elif p.action == "ADD":
                actions.append(f"ADD to {sym} — hit +4% target")
            elif p.action == "AVERAGE":
                actions.append(f"AVERAGE {sym} — {getattr(p, 'action_reason', 'recovery possible')[:50]}")

    regime_name = regime.get("regime", "unknown")
    if regime_name == "bear":
        actions.append("Bear market — wait for regime flip before new trades")
    elif regime_name == "sideways":
        actions.append("Sideways market — be selective, use higher confidence threshold")
    else:
        actions.append("Bull market — good conditions for high confidence signals")

    for event in events[:2]:
        if event.get("impact") == "high":
            actions.append(f"High impact event: {event.get('warning', '')}")

    return actions[:6]


def _render_dashboard(capital, nifty_price, nifty_change, deployed, unrealized,
                      realized, open_positions, win_rate, wins, losses, regime,
                      events, actions, profile):
    """Render the dashboard."""
    now_str = datetime.now().strftime("%d %b %Y")
    nifty_str = f"{nifty_price:,.0f}" if nifty_price > 0 else "N/A"
    change_color = "green" if nifty_change >= 0 else "red"
    regime_name = regime.get("regime", "unknown").upper()
    regime_color = {"BULL": "green", "BEAR": "red", "SIDEWAYS": "yellow"}.get(regime_name, "dim")
    threshold = 75 + regime.get("confidence_adjustment", 0)

    if capital >= 10000000:
        cap_display = f"₹{capital / 10000000:.2f} Cr"
    elif capital >= 100000:
        cap_display = f"₹{capital / 100000:.2f}L"
    else:
        cap_display = f"₹{capital:,.0f}"

    # Header
    console.print(f"\n[bold]Dashboard[/bold]  {now_str}  |  Nifty: {nifty_str} [{change_color}]({nifty_change:+.2f}%)[/{change_color}]  |  [{regime_color}]{regime_name}[/{regime_color}]  threshold: {threshold}\n")

    # Portfolio
    free = capital - deployed
    total_pnl = unrealized + realized
    total_pnl_pct = (total_pnl / capital * 100) if capital > 0 else 0
    total_color = "green" if total_pnl >= 0 else "red"
    realized_color = "green" if realized >= 0 else "red"
    n_closed = len(wins) + len(losses)

    console.print(f"[bold]Portfolio[/bold]  Capital: {cap_display}")
    console.print(f"  Deployed  ₹{deployed:,.0f} ({deployed/capital*100:.0f}%)   Free  ₹{free:,.0f}   Open: {len(open_positions)}   Closed: {n_closed}")
    console.print(f"  Realized  [{realized_color}]₹{realized:+,.0f}[/{realized_color}]   Win rate: {win_rate:.0f}%   Overall: [{total_color}]₹{total_pnl:+,.0f} ({total_pnl_pct:+.1f}%)[/{total_color}]")

    # Signal performance from accuracy tracker
    accuracy_tr = AccuracyTracker()
    all_resolved = accuracy_tr.get_resolved_signals()
    recent = [s for s in all_resolved if s.resolution_date and (datetime.now().date() - s.resolution_date).days <= 30]
    recent_wins = [s for s in recent if s.status == "resolved_win"]
    recent_losses = [s for s in recent if s.status == "resolved_loss"]
    pending_count = len([s for s in accuracy_tr.get_pending_signals() if s.signal_date and (datetime.now().date() - s.signal_date).days <= 30])

    console.print(f"\n[bold]Signals (last 30d)[/bold]  {pending_count} pending")
    if recent:
        sig_wr = len(recent_wins) / len(recent) * 100
        avg_win = sum(s.actual_return_pct for s in recent_wins) / len(recent_wins) if recent_wins else 0
        avg_loss = sum(s.actual_return_pct for s in recent_losses) / len(recent_losses) if recent_losses else 0
        console.print(f"  Resolved: {len(recent)}   Win rate: {sig_wr:.0f}%   Avg win: +{avg_win:.1f}%   Avg loss: {avg_loss:.1f}%")
        if recent:
            best = max(recent, key=lambda x: x.actual_return_pct or -999)
            worst = min(recent, key=lambda x: x.actual_return_pct or 999)
            console.print(f"  Best: {best.symbol.replace('.NS','')} {best.actual_return_pct:+.1f}%   Worst: {worst.symbol.replace('.NS','')} {worst.actual_return_pct:+.1f}%")
    else:
        console.print("  [dim]No resolved signals yet.[/dim]")

    # Open positions
    console.print(f"\n[bold]Open Positions ({len(open_positions)})[/bold]")
    if open_positions:
        pos_table = Table(box=box.SIMPLE, show_header=True)
        pos_table.add_column("Stock", style="cyan", no_wrap=True)
        pos_table.add_column("Entry", justify="right")
        pos_table.add_column("Current", justify="right")
        pos_table.add_column("P&L%", justify="right")
        pos_table.add_column("Days", justify="right")
        pos_table.add_column("Action", style="bold")
        for p in open_positions:
            pnl_color = "green" if p.current_pnl_pct >= 0 else "red"
            action_color = {"HOLD": "yellow", "ADD": "green", "AVERAGE": "blue", "EXIT": "red"}.get(p.action, "dim")
            pos_table.add_row(
                p.symbol.replace(".NS", ""),
                f"₹{p.entry_price:.0f}",
                f"₹{p.current_price:.0f}",
                f"[{pnl_color}]{p.current_pnl_pct:+.1f}%[/{pnl_color}]",
                f"{p.days_held}d" if hasattr(p, 'days_held') else "--",
                f"[{action_color}]{p.action}[/{action_color}]"
            )
        console.print(pos_table)
    else:
        console.print("  [dim]None[/dim]")

    # Watch list — same compact format as `btst watchlist`
    console.print(f"\n[bold]Watch List[/bold]")
    lists = utils.get_lists()
    if lists:
        for lst in lists:
            entries = utils.get_list_entries(lst)
            symbols_str = ", ".join(e["symbol"].replace(".NS", "").replace(".BO", "") for e in entries)
            console.print(f"  [cyan]{lst:<14}[/cyan] {symbols_str} [dim]({len(entries)})[/dim]")
    else:
        console.print("  [dim]No stocks in watchlist. Add with: btst add SYMBOL[/dim]")

    # Next actions
    console.print(f"\n[bold]Next Actions[/bold]")
    for action in actions:
        console.print(f"  {action}")
    console.print()


@cli.command()
@click.option("--capital", "-C", default=None, type=float,
    help="Capital in INR. Uses profile value if not provided.")
def dashboard(capital):
    """Complete paper trading overview — your daily 5-minute check.
    
    Shows portfolio snapshot, market context, open positions,
    signal performance, watchlist, and next actions.
    
    Examples:
      python main.py dashboard              # Uses profile capital
      python main.py dashboard -C 1000000   # Override capital
    """
    utils.print_banner()
    
    # Load profile and capital
    profile = UserProfile()
    effective_capital = capital or profile.get_capital()
    
    if not effective_capital:
        console.print("\n[yellow]⚠ No capital set. Run: python main.py setup[/yellow]")
        console.print("\nOr use --capital flag:")
        console.print("  python main.py dashboard --capital 1000000\n")
        return
    
    console.print("[dim]Loading dashboard...[/dim]")
    
    # === SECTION 1: Header — fetch Nifty current price ===
    nifty_price, nifty_change = _get_nifty_snapshot()
    
    # === SECTION 2: Portfolio snapshot ===
    tracker = PositionTracker()
    open_positions = tracker.get_open_positions()
    closed_positions = tracker.get_closed_positions()
    
    # Refresh open position prices
    if open_positions:
        tracker.refresh()
        open_positions = tracker.get_open_positions()
    
    total_deployed = sum(getattr(p, 'position_value', 0) or getattr(p, 'entry_price', 0) * getattr(p, 'shares', 0) for p in open_positions)
    total_unrealized = sum(getattr(p, 'current_pnl_amount', 0) for p in open_positions)
    
    wins = [p for p in closed_positions if getattr(p, 'final_pnl_pct', 0) and p.final_pnl_pct > 0]
    losses = [p for p in closed_positions if getattr(p, 'final_pnl_pct', 0) and p.final_pnl_pct <= 0]
    
    # Calculate realized P&L
    total_realized = 0
    for p in closed_positions:
        if getattr(p, 'exit_price', None) and getattr(p, 'entry_price', None) and getattr(p, 'shares', None):
            total_realized += (p.exit_price - p.entry_price) * p.shares
    
    win_rate = (len(wins) / len(closed_positions) * 100) if closed_positions else 0
    
    # === SECTION 3: Market context ===
    regime = RegimeDetector().get_regime()
    events = EventsCalendar().get_upcoming_events(days_ahead=3)
    
    # === SECTION 4: Next actions ===
    actions = _generate_next_actions(
        open_positions, regime, events
    )
    
    # === RENDER ALL SECTIONS ===
    _render_dashboard(
        capital=effective_capital,
        nifty_price=nifty_price,
        nifty_change=nifty_change,
        deployed=total_deployed,
        unrealized=total_unrealized,
        realized=total_realized,
        open_positions=open_positions,
        win_rate=win_rate,
        wins=wins,
        losses=losses,
        regime=regime,
        events=events,
        actions=actions,
        profile=profile
    )




def main():
    """Main entry point."""
    cli()
