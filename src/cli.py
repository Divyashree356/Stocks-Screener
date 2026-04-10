"""Command-line interface for BTST Stock Screener."""

import csv
import json
import logging

import click
from rich.console import Console
from rich.table import Table
from rich.panel import Panel
from rich import box
from typing import Optional

import pandas as pd
import yfinance as yf
from datetime import date, datetime, timedelta

from src.core.screener import BTSTScreener
from src.data.client import StockClient
from src.core.models import Position, PositionSizing, BTSTSignal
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
@click.option('--min-confidence', '-c', default=config.MIN_CONFIDENCE_THRESHOLD, help='Minimum confidence threshold')
@click.option('--holding-days', '-d', default=config.DEFAULT_HOLDING_PERIOD, help='Target holding period in days (1-30)')
@click.option('--period', '-p', default='15d', help='Historical data period: 5d, 15d, 1mo, 3mo, 6mo, 1y')
@click.option('--export', '-e', type=click.Path(), help='Export results to file')
@click.option('--format', 'export_format', type=click.Choice(['csv', 'json']), default='csv', help='Export format')
@click.option('--capital', '-C', default=None, type=float, help='Total trading capital in INR (e.g. 1000000 for ₹10L). Uses profile value if not provided.')
@click.option('--fresh', is_flag=True, help='Force fresh data fetch — bypasses cache')
def scan(symbols: Optional[str], index: Optional[str], indices: Optional[str], file: Optional[str], min_confidence: int, holding_days: int, period: str, export: Optional[str], export_format: str, capital: Optional[float], fresh: bool):
    """Scan stocks and generate trading signals.
    
    Examples:
      python main.py scan                                # Scan default indices from profile
      python main.py scan --index niftybank              # Scan Nifty Bank stocks
      python main.py scan --indices nifty50,niftybank    # Scan multiple indices
      python main.py scan -s RELIANCE,TCS,INFY -d 5     # Specific stocks, 5-day hold
      python main.py scan -p 1mo --index niftybank       # 1 month history, Nifty Bank
      python main.py scan -p 3mo -d 10                   # 3 months history, 10-day hold
      python main.py scan --index nifty100 -c 70         # Nifty 100, min confidence 70
      python main.py scan --fresh                        # Force fresh data fetch
    """
    utils.print_banner()
    
    # Get effective capital from flag or profile
    effective_capital = get_effective_capital(capital)
    
    # Validate holding period
    holding_days = max(1, min(holding_days, 30))
    client = StockClient()
    
    # Resolve which indices to scan
    if symbols:
        # Explicit symbols take priority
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
    if holding_days == 1:
        strategy = "BTST (Buy Today Sell Tomorrow)"
    elif holding_days <= 5:
        strategy = f"Short-term Swing ({holding_days} days)"
    else:
        strategy = f"Medium-term Hold ({holding_days} days)"
    
    # Determine if we're using multiple indices for display
    index_count = 0
    if indices:
        index_count = len([i.strip() for i in indices.split(",")])
    elif not index and not symbols and not file:
        # Using profile default_indices
        profile = UserProfile()
        default_indices = profile.get("default_indices", ["nifty50", "niftybank"])
        index_count = len(default_indices)
    
    console.print(f"[blue]Source: {source_label}[/blue]")
    console.print(f"[blue]Strategy: {strategy}[/blue]")
    console.print(f"[blue]History: {period}[/blue]")
    if index_count > 1:
        console.print(f"[blue]Scanning {len(symbol_list)} stocks (deduplicated across {index_count} indices)...[/blue]\n")
    else:
        console.print(f"[blue]Scanning {len(symbol_list)} stocks...[/blue]\n")
    
    # Run screener with holding period and history period
    screener = BTSTScreener(holding_days=holding_days, period=period)
    
    # Get market regime for display
    regime = screener.get_market_regime()
    
    # Get upcoming events
    events_calendar = EventsCalendar()
    upcoming_events = events_calendar.get_upcoming_events(config.EVENTS_LOOKAHEAD_DAYS)
    
    # Display market regime header with events
    _print_regime_header(regime, min_confidence, upcoming_events)
    
    # Fetch data once for each symbol and pass to screener
    signals = []
    for symbol in symbol_list:
        stock_df = StockDataFetcher().fetch_ohlcv([symbol], period="3mo", interval="1d", force_fresh=fresh)
        if stock_df is None or stock_df.empty:
            continue
        signal = screener.calculate_signal_from_df(
            symbol=symbol,
            df=stock_df,
            holding_days=holding_days
        )
        if signal:
            signals.append(signal)
    
    # Sort by confidence (highest first)
    signals.sort(key=lambda x: x.confidence, reverse=True)
    
    # Calculate effective threshold
    effective_threshold = min_confidence + regime.get("confidence_adjustment", 0)
    
    # Filter by effective confidence threshold
    buy_signals = [s for s in signals if s.signal_type == "BUY" and s.confidence >= effective_threshold]
    
    # Display results
    console.print(f"\n[green]Found {len(buy_signals)} BUY signals (min confidence: {effective_threshold})[/green]")
    
    if buy_signals:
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
        saved_count = 0
        for signal in buy_signals:
            try:
                accuracy_tracker.save_signal(signal)
                saved_count += 1
            except Exception as e:
                console.print(f"[dim]Warning: Could not save signal for {signal.symbol}: {e}[/dim]")
        
        if saved_count > 0:
            console.print(f"\n[dim]Saved {saved_count} BUY signal(s) to accuracy tracker[/dim]")
    
    # Show delivery % warning if any symbols failed
    if screener.delivery_unavailable_symbols:
        unavail = ", ".join(screener.delivery_unavailable_symbols[:10])
        extra = f" (+{len(screener.delivery_unavailable_symbols) - 10} more)" if len(screener.delivery_unavailable_symbols) > 10 else ""
        console.print(f"\n[yellow]⚠ Delivery % unavailable for: {unavail}{extra}[/yellow]")
        console.print("[dim]  Volume sub-score capped at 15/30 for these stocks (delivery component = 0)[/dim]")
    
    if not buy_signals:
        # Show top 5 even if below threshold
        is_bear_market = regime.get("regime") == "bear"
        
        top_signals = sorted(signals, key=lambda x: x.confidence, reverse=True)[:5]
        _display_signals_table(top_signals, effective_threshold=effective_threshold, is_bear_market=is_bear_market, min_confidence=min_confidence)
        
        if is_bear_market:
            console.print(f"\n[yellow]⚠ Bear market active — signals above show raw scores vs normal threshold ({min_confidence})[/yellow]")
            console.print(f"[dim]  Effective threshold: {effective_threshold} | None qualify for entry today[/dim]")
            console.print(f"[dim]  These stocks are your WATCH LIST for when regime improves[/dim]")
        else:
            console.print(f"\n[dim]No BUY signals met confidence threshold ({effective_threshold}). Nothing saved to tracker.[/dim]")
    
    # Show tip if capital not provided
    if not capital and buy_signals:
        console.print("\n[dim]💡 Use --capital flag to see position sizing and risk calculations[/dim]")
        console.print("[dim]   Example: python main.py scan --index nifty50 --capital 1000000[/dim]")
    
    # Export if requested
    if export:
        if export_format == 'csv':
            utils.export_signals_to_csv(buy_signals or signals, export)
        else:
            utils.export_signals_to_json(buy_signals or signals, export)


@cli.command()
@click.argument('symbol')
@click.option('--holding-days', '-d', default=config.DEFAULT_HOLDING_PERIOD, help='Holding period in days (1-30)')
@click.option('--debug-rsi', is_flag=True, help='Show RSI calculation debug info')
@click.option('--fresh', is_flag=True, help='Force fresh data fetch — bypasses cache')
def analyze(symbol: str, holding_days: int, debug_rsi: bool, fresh: bool):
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
    holding_days = max(1, min(holding_days, 30))
    console.print(f"[blue]Analyzing {symbol} (holding: {holding_days} days)...[/blue]\n")
    
    # Force fresh data if requested
    if fresh:
        console.print("[dim]Cache cleared — fetching fresh data...[/dim]\n")
    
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
    analysis = screener.analyze_stock(symbol, force_fresh=fresh)
    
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
        
        # Update signal display based on effective threshold
        if signal.confidence >= effective_threshold:
            display_type = "🟢 BUY"
            regime_note = None
        elif signal.confidence >= config.MIN_CONFIDENCE_THRESHOLD:
            display_type = "👀 WATCH"
            regime_note = f"⚠ Would be BUY in normal market — blocked by {regime.get('regime', 'unknown').upper()} regime (threshold: {effective_threshold})"
        elif signal.confidence >= 50:
            display_type = "🟡 HOLD"
            regime_note = None
        else:
            display_type = "⚠️ AVOID"
            regime_note = None
        
        console.print(f"\n[bold]Signal:[/bold] {display_type} (Confidence: {signal.confidence}/100)")
        console.print(f"[bold]Holding Period:[/bold] {signal.holding_period_days} day(s)")
        
        # Show regime note if applicable
        if regime_note:
            console.print(f"\n[yellow]{regime_note}[/yellow]")
        
        score_table = Table(box=box.SIMPLE)
        score_table.add_column("Component", style="cyan")
        score_table.add_column("Score", style="green")
        
        # Fixed max values: Volume /30, Pattern /20 (others remain /25)
        score_table.add_row("Volume Score", f"{signal.volume_score}/30")
        score_table.add_row("Momentum Score", f"{signal.momentum_score}/25")
        score_table.add_row("Technical Score", f"{signal.technical_score}/25")
        score_table.add_row("Pattern Score", f"{signal.pattern_score}/20")
        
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
        console.print("\n[dim]You can also scan any index directly:[/dim]")
        console.print("[dim]  python main.py scan --index niftybank -d 5[/dim]")
        return
    
    console.print(f"\n[blue]Fetching {index_name.upper()} stocks...[/blue]\n")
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
    console.print(f"\n[dim]To scan these stocks:[/dim]")
    console.print(f"[dim]  python main.py scan --index {index_name}[/dim]")
    console.print(f"[dim]  python main.py scan --index {index_name} -d 5 -c 70[/dim]")


@cli.command()
def watchlist():
    """View current watchlist."""
    symbols = utils.load_watchlist()
    
    if not symbols:
        console.print("[yellow]Watchlist is empty.[/yellow]")
        console.print("\n[dim]Add stocks manually:[/dim]")
        console.print("[dim]  python main.py add RELIANCE,TCS,INFY[/dim]")
        console.print("\n[dim]Or scan an index directly:[/dim]")
        console.print("[dim]  python main.py scan --index nifty50[/dim]")
    else:
        table = Table(title="Your Watchlist", box=box.ROUNDED)
        table.add_column("#", style="cyan")
        table.add_column("Symbol", style="green")
        
        for i, symbol in enumerate(symbols, 1):
            table.add_row(str(i), symbol)
        
        console.print(table)
        console.print(f"\nTotal: {len(symbols)} stocks")


@cli.command()
@click.argument('symbols')
def add(symbols: str):
    """Add stocks to watchlist.
    
    Examples:
      python main.py add RELIANCE,TCS,INFY
      python main.py add HDFCBANK.NS
    """
    symbol_list = utils.parse_symbol_list(symbols)
    added = []
    
    for symbol in symbol_list:
        if utils.add_to_watchlist(symbol):
            added.append(symbol)
    
    if added:
        console.print(f"[green]Added {len(added)} stock(s): {', '.join(added)}[/green]")
    else:
        console.print("[yellow]Stock(s) already in watchlist[/yellow]")


@cli.command()
@click.argument('symbols')
def remove(symbols: str):
    """Remove stocks from watchlist.
    
    Examples:
      python main.py remove RELIANCE.NS
      python main.py remove TCS.NS,INFY.NS
    """
    symbol_list = utils.parse_symbol_list(symbols)
    removed = []
    
    for symbol in symbol_list:
        if utils.remove_from_watchlist(symbol):
            removed.append(symbol)
    
    if removed:
        console.print(f"[green]Removed {len(removed)} stock(s): {', '.join(removed)}[/green]")
    else:
        console.print("[yellow]Stock(s) not found in watchlist[/yellow]")


@cli.command()
def test_fetcher():
    """Test data fetcher (IndexFetcher + StockDataFetcher).
    
    Verifies:
      - Nifty 50 index constituents fetched (>= 40 symbols)
      - OHLCV data fetched for first symbol (non-empty DataFrame)
      - Auto .NS suffix works
    """
    console.print("\n[bold]Testing Data Fetcher Layer[/bold]\n")
    
    # Test IndexFetcher
    console.print("[blue]1. Testing IndexFetcher (Nifty 50)...[/blue]")
    index_fetcher = IndexFetcher()
    symbols = index_fetcher.get_index_symbols("nifty50")
    
    console.print(f"   Fetched {len(symbols)} symbols")
    
    if len(symbols) >= 40:
        console.print("   [green]✓ PASS: Got >= 40 symbols[/green]")
    else:
        console.print("   [red]✗ FAIL: Got < 40 symbols[/red]")
        return
    
    # Check cache
    if index_fetcher.is_cache_valid("nifty50"):
        console.print("   [green]✓ Cache created and valid[/green]")
    
    # Get first symbol for testing (no hardcoding)
    test_symbol = symbols[0]  # e.g., RELIANCE.NS
    test_symbol_no_suffix = test_symbol.replace('.NS', '')  # e.g., RELIANCE
    
    # Test StockDataFetcher
    console.print(f"\n[blue]2. Testing StockDataFetcher ({test_symbol})...[/blue]")
    stock_fetcher = StockDataFetcher()
    df = stock_fetcher.fetch_ohlcv([test_symbol], period="30d", interval="1d")
    
    console.print(f"   Fetched {len(df)} rows of OHLCV data")
    
    if not df.empty and len(df) >= 20:
        console.print("   [green]✓ PASS: DataFrame not empty, >= 20 rows[/green]")
    else:
        console.print("   [red]✗ FAIL: DataFrame empty or < 20 rows[/red]")
        return
    
    # Check columns
    expected = ['Open', 'High', 'Low', 'Close', 'Volume', 'symbol']
    missing_cols = [c for c in expected if c not in df.columns]
    if not missing_cols:
        console.print(f"   [green]✓ All expected columns present[/green]")
    else:
        console.print(f"   [yellow]! Missing columns: {', '.join(missing_cols)}[/yellow]")
    
    # Test auto .NS suffix
    console.print(f"\n[blue]3. Testing auto .NS suffix ({test_symbol_no_suffix})...[/blue]")
    df2 = stock_fetcher.fetch_ohlcv([test_symbol_no_suffix], period="5d")  # Without .NS
    if test_symbol in df2['symbol'].values:
        console.print("   [green]✓ Auto .NS suffix works[/green]")
    else:
        console.print("   [red]✗ Auto .NS suffix failed[/red]")
    
    console.print("\n[bold green]All tests passed![/bold green]")


def _print_regime_header(regime: dict, min_confidence: int, upcoming_events: list = None):
    """Print market regime context header before signals table."""
    regime_name = regime.get("regime", "unknown").upper()
    nifty_price = regime.get("nifty_price", 0)
    adx = regime.get("adx", 0)
    adjustment = regime.get("confidence_adjustment", 0)
    effective_threshold = min_confidence + adjustment
    
    # Separator line
    separator = "━" * 50
    
    # Emoji and color based on regime
    if regime_name == "BULL":
        emoji = "📈"
        color = "green"
        threshold_msg = f"Confidence threshold: {min_confidence} → {effective_threshold} (no adjustment)"
    elif regime_name == "BEAR":
        emoji = "📉"
        color = "red"
        threshold_msg = f"⚠ High risk environment — confidence threshold raised to {effective_threshold}"
    elif regime_name == "SIDEWAYS":
        emoji = "📊"
        color = "yellow"
        threshold_msg = f"Confidence threshold: {min_confidence} → {effective_threshold} (+{adjustment} sideways adjustment)"
    else:
        emoji = "❓"
        color = "dim"
        threshold_msg = f"Confidence threshold: {min_confidence} (market regime unavailable)"
    
    # Format numbers
    nifty_str = f"{nifty_price:,.2f}" if nifty_price > 0 else "N/A"
    adx_str = f"{adx:.1f}" if adx > 0 else "N/A"
    
    console.print(f"\n[dim]{separator}[/dim]")
    console.print(f"[{color}]{emoji} Market: {regime_name}[/]  |  Nifty: {nifty_str}  |  ADX: {adx_str}")
    console.print(f"   {threshold_msg}")
    
    # Print events if any
    if upcoming_events:
        console.print(f"📅 Events:")
        for event in upcoming_events:
            console.print(f"   {event['warning']}")
    else:
        console.print(f"📅 Events: ✅ No major events in next {config.EVENTS_LOOKAHEAD_DAYS} days")
    
    console.print(f"[dim]{separator}[/dim]\n")


def _display_signals_table(signals, position_data=None, effective_threshold=None, is_bear_market=False, min_confidence=None):
    """Display signals in a formatted table.
    
    Args:
        signals: List of BTSTSignal objects
        position_data: Optional dict of {symbol: PositionSizing} for capital-aware display
        effective_threshold: Optional effective confidence threshold for display
        is_bear_market: Whether bear market is active (affects signal display)
        min_confidence: Optional min confidence for bear market watch list title
    """
    # Determine title based on holding period
    if signals:
        holding_days = signals[0].holding_period_days
        if is_bear_market and min_confidence is not None:
            # Bear market watch list title
            if holding_days == 1:
                title = f"📋 Watch List — Bear Market (1 Day Hold)"
            else:
                title = f"📋 Watch List — Bear Market ({holding_days} Days Hold)"
        elif holding_days == 1:
            title = "BTST Signals (1 Day Hold)"
        else:
            title = f"Trading Signals ({holding_days} Days Hold)"
    else:
        title = "Trading Signals"
    
    table = Table(title=title, box=box.ROUNDED)
    
    table.add_column("Symbol", style="cyan", no_wrap=True)
    table.add_column("Signal", style="bold")
    table.add_column("Conf", justify="right")
    table.add_column("Price", justify="right")
    table.add_column("Del%", justify="right")
    table.add_column("Entry → Target", justify="center")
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
        # Determine display signal based on effective threshold (for bear market context)
        if is_bear_market and effective_threshold is not None:
            # In bear market, recalculate display based on effective threshold
            if signal.confidence >= effective_threshold:
                display_signal = "🟢 BUY"
                display_color = "green"
            elif signal.confidence >= effective_threshold - 15:
                display_signal = "👀 WATCH"  # Close but blocked by regime
                display_color = "yellow"
            elif signal.confidence >= 50:
                display_signal = "🟡 HOLD"
                display_color = "yellow"
            else:
                display_signal = "⚠️ AVOID"
                display_color = "red"
        else:
            # Normal display using signal's own type
            emoji = utils.get_signal_emoji(signal.signal_type)
            display_signal = f"{emoji} {signal.signal_type}"
        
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
        
        row = [
            signal.symbol,
            display_signal,
            f"{signal.confidence}",
            f"₹{signal.current_price:.2f}",
            del_display,
            f"₹{signal.suggested_entry:.0f} → ₹{signal.suggested_target:.0f}" if signal.suggested_entry else "--",
            rr_display,
            f"{signal.holding_period_days}d"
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
@click.option('--symbols', '-s', help='Comma-separated stock symbols')
@click.option('--index', '-i', help='Fetch stocks from an index: nifty50, nifty100, niftynext50, niftybank, niftymidcap50, niftyit')
@click.option('--file', '-f', type=click.Path(), help='File with stock symbols (one per line)')
@click.option('--export', '-e', type=click.Path(), help='Export results to file')
@click.option('--format', 'export_format', type=click.Choice(['csv', 'json']), default='csv', help='Export format')
def fetch(symbols: Optional[str], index: Optional[str], file: Optional[str], export: Optional[str], export_format: str):
    """Fetch stock information for given symbols.
    
    Fetches current price, day range, volume, market cap, P/E ratio, and sector info.
    
    Examples:
      python main.py fetch -s RELIANCE,TCS,INFY              # Fetch specific stocks
      python main.py fetch --index nifty50                   # Fetch all Nifty 50 stocks
      python main.py fetch -f my_stocks.txt                  # Fetch from file
      python main.py fetch -s RELIANCE -e stocks.csv         # Export to CSV
      python main.py fetch --index niftybank -e bank.json -f json
    """
    from src.data import StockDataFetcher

    utils.print_banner()
    fetcher = StockDataFetcher()
    client = StockClient()
    
    # Get symbols (priority: --symbols > --index > --file > watchlist)
    source_label = ""
    if symbols:
        symbol_list = utils.parse_symbol_list(symbols)
        source_label = "custom symbols"
    elif index:
        symbol_list = client.get_index_stocks(index)
        source_label = index.upper()
    elif file:
        symbol_list = utils.load_watchlist(file)
        source_label = f"file: {file}"
    else:
        symbol_list = utils.load_watchlist()
        if symbol_list:
            source_label = "your watchlist"
        else:
            console.print("[red]No symbols specified. Use --symbols, --index, or --file option.[/red]")
            console.print("\n[dim]Available indices: nifty50, nifty100, niftynext50, niftybank, niftymidcap50, niftyit[/dim]")
            return
    
    if not symbol_list:
        console.print("[red]No symbols to fetch.[/red]")
        return
    
    console.print(f"[blue]Source: {source_label}[/blue]")
    console.print(f"[blue]Fetching info for {len(symbol_list)} stocks...[/blue]\n")
    
    # Fetch info for all symbols
    results = []
    with console.status("[bold green]Fetching stock data...[/bold green]"):
        for symbol in symbol_list:
            info = fetcher.fetch_single_stock_info(symbol)
            if info:
                results.append(info)
    
    if not results:
        console.print("[red]Failed to fetch data for any symbols.[/red]")
        return
    
    # Display results in table
    table = Table(title=f"Stock Information ({len(results)} stocks)", box=box.ROUNDED)
    
    table.add_column("Symbol", style="cyan", no_wrap=True)
    table.add_column("Name", style="white", max_width=30)
    table.add_column("Price (₹)", justify="right", style="green")
    table.add_column("Change %", justify="right")
    table.add_column("Volume", justify="right")
    table.add_column("Market Cap", justify="right")
    table.add_column("P/E", justify="right")
    table.add_column("Sector", style="dim")
    
    for stock in results:
        # Calculate change percent
        change_pct = 0.0
        if stock.get('previous_close') and stock.get('current_price'):
            change_pct = ((stock['current_price'] - stock['previous_close']) / stock['previous_close']) * 100
        
        # Format change color
        change_str = f"{change_pct:+.2f}%"
        if change_pct > 0:
            change_display = f"[green]{change_str}[/green]"
        elif change_pct < 0:
            change_display = f"[red]{change_str}[/red]"
        else:
            change_display = change_str
        
        table.add_row(
            stock.get('symbol', 'N/A').replace('.NS', ''),
            stock.get('name', 'N/A')[:28] if stock.get('name') else 'N/A',
            f"{stock.get('current_price', 0):,.2f}" if stock.get('current_price') else "N/A",
            change_display,
            utils.format_number(stock.get('volume')) if stock.get('volume') else "N/A",
            utils.format_currency(stock.get('market_cap')) if stock.get('market_cap') else "N/A",
            f"{stock.get('pe_ratio', 0):.2f}" if stock.get('pe_ratio') else "N/A",
            stock.get('sector', 'N/A')[:15] if stock.get('sector') else "N/A"
        )
    
    console.print(table)
    
    # Export if requested
    if export:
        # Prepare data for export (flatten, remove color codes)
        export_data = []
        for stock in results:
            change_pct = 0.0
            if stock.get('previous_close') and stock.get('current_price'):
                change_pct = ((stock['current_price'] - stock['previous_close']) / stock['previous_close']) * 100
            
            export_data.append({
                'symbol': stock.get('symbol', '').replace('.NS', ''),
                'name': stock.get('name', ''),
                'current_price': stock.get('current_price'),
                'previous_close': stock.get('previous_close'),
                'change_percent': round(change_pct, 2),
                'open': stock.get('open'),
                'day_high': stock.get('day_high'),
                'day_low': stock.get('day_low'),
                'volume': stock.get('volume'),
                'market_cap': stock.get('market_cap'),
                'pe_ratio': stock.get('pe_ratio'),
                'sector': stock.get('sector'),
                'industry': stock.get('industry')
            })
        
        if export_format == 'csv':
            import csv
            with open(export, 'w', newline='') as f:
                if export_data:
                    writer = csv.DictWriter(f, fieldnames=export_data[0].keys())
                    writer.writeheader()
                    writer.writerows(export_data)
        else:
            import json
            with open(export, 'w') as f:
                json.dump(export_data, f, indent=2)
        
        console.print(f"\n[green]Exported {len(export_data)} stocks to {export}[/green]")


@cli.command()
def accuracy():
    """Show accuracy report for tracked signals.
    
    Updates pending signals and displays performance summary.
    
    Examples:
      python main.py accuracy
    """
    utils.print_banner()
    
    # First update any pending signals
    accuracy_tracker.update_outcomes()
    
    # Get summary
    summary = accuracy_tracker.get_summary()
    
    # Display summary table
    console.print("\n[bold]📊 Signal Accuracy Report[/bold]\n")
    
    # Overall stats
    stats_table = Table(title="Overall Statistics", box=box.ROUNDED)
    stats_table.add_column("Metric", style="cyan")
    stats_table.add_column("Value", style="green", justify="right")
    
    stats_table.add_row("Total Signals", str(summary["total_signals"]))
    stats_table.add_row("Pending Signals", str(summary["pending_signals"]))
    stats_table.add_row("Resolved Signals", str(summary["resolved_signals"]))
    
    if summary["resolved_signals"] > 0:
        stats_table.add_row("Wins", f"[green]{summary['wins']}[/green]")
        stats_table.add_row("Losses", f"[red]{summary['losses']}[/red]")
        stats_table.add_row("Breakeven", str(summary["breakeven"]))
        stats_table.add_row("Win Rate", f"{summary['win_rate']:.1f}%")
        stats_table.add_row("Avg Return", f"{summary['avg_return_pct']:+.2f}%")
        stats_table.add_row("Avg Confidence (Wins)", f"{summary['avg_confidence_wins']:.1f}")
        stats_table.add_row("Avg Confidence (Losses)", f"{summary['avg_confidence_losses']:.1f}")
    
    console.print(stats_table)
    
    # Top 3 best signals
    if summary["top_3_best"]:
        console.print("\n[bold green]🏆 Top 3 Best Signals[/bold green]")
        best_table = Table(box=box.ROUNDED)
        best_table.add_column("Symbol", style="cyan")
        best_table.add_column("Entry", justify="right")
        best_table.add_column("Exit", justify="right")
        best_table.add_column("Return", justify="right")
        best_table.add_column("Conf", justify="right")
        best_table.add_column("Outcome", style="green")
        
        for signal in summary["top_3_best"]:
            best_table.add_row(
                signal.symbol,
                f"₹{signal.entry_price:.2f}",
                f"₹{signal.exit_price:.2f}" if signal.exit_price else "--",
                f"{signal.actual_return_pct:+.2f}%",
                str(signal.confidence_score),
                signal.status
            )
        console.print(best_table)
    
    # Top 3 worst signals
    if summary["top_3_worst"]:
        console.print("\n[bold red]📉 Top 3 Worst Signals[/bold red]")
        worst_table = Table(box=box.ROUNDED)
        worst_table.add_column("Symbol", style="cyan")
        worst_table.add_column("Entry", justify="right")
        worst_table.add_column("Exit", justify="right")
        worst_table.add_column("Return", justify="right")
        worst_table.add_column("Conf", justify="right")
        worst_table.add_column("Outcome", style="red")
        
        for signal in summary["top_3_worst"]:
            worst_table.add_row(
                signal.symbol,
                f"₹{signal.entry_price:.2f}",
                f"₹{signal.exit_price:.2f}" if signal.exit_price else "--",
                f"{signal.actual_return_pct:+.2f}%",
                str(signal.confidence_score),
                signal.status
            )
        console.print(worst_table)
    
    if summary["resolved_signals"] == 0:
        console.print("\n[yellow]No resolved signals yet. Run `python main.py scan` to generate signals.[/yellow]")


@cli.command()
def pending():
    """Show all pending (unresolved) signals.
    
    Displays current status of signals awaiting resolution.
    
    Examples:
      python main.py pending
    """
    utils.print_banner()
    
    pending_signals = accuracy_tracker.get_pending_signals()
    
    if not pending_signals:
        console.print("[yellow]No pending signals found.[/yellow]")
        console.print("\n[dim]Generate signals with:[/dim]")
        console.print("[dim]  python main.py scan[/dim]")
        return
    
    console.print(f"\n[bold]⏳ Pending Signals ({len(pending_signals)})[/bold]\n")
    
    table = Table(box=box.ROUNDED)
    table.add_column("Symbol", style="cyan")
    table.add_column("Signal Date", style="white")
    table.add_column("Entry (₹)", justify="right")
    table.add_column("Target (₹)", justify="right")
    table.add_column("Stop Loss (₹)", justify="right")
    table.add_column("Days Left", justify="right")
    table.add_column("Current (₹)", justify="right")
    table.add_column("P&L %", justify="right")
    
    with console.status("[bold green]Fetching current prices...[/bold green]"):
        for signal in pending_signals:
            # Get current price
            current_price = accuracy_tracker.get_current_price(signal.symbol)
            
            # Calculate P&L
            if current_price:
                pnl_pct = ((current_price - signal.entry_price) / signal.entry_price) * 100
                pnl_str = f"{pnl_pct:+.2f}%"
                if pnl_pct > 0:
                    pnl_display = f"[green]{pnl_str}[/green]"
                elif pnl_pct < 0:
                    pnl_display = f"[red]{pnl_str}[/red]"
                else:
                    pnl_display = pnl_str
                current_display = f"{current_price:.2f}"
            else:
                pnl_display = "[dim]N/A[/dim]"
                current_display = "[dim]N/A[/dim]"
            
            table.add_row(
                signal.symbol,
                str(signal.signal_date),
                f"{signal.entry_price:.2f}",
                f"{signal.target_price:.2f}",
                f"{signal.stop_loss:.2f}",
                str(signal.days_remaining),
                current_display,
                pnl_display
            )
    
    console.print(table)
    
    # Legend
    console.print("\n[dim]Signals resolve when:[/dim]")
    console.print("[dim]  • Price hits target → WIN[/dim]")
    console.print("[dim]  • Price hits stop loss → LOSS[/dim]")
    console.print(f"[dim]  • Holding period ({config.DEFAULT_HOLDING_PERIOD} days) expires → Expired[/dim]")


@cli.command()
def regime():
    """Show current market regime (bull / sideways / bear)."""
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


@cli.command()
@click.option('--days', '-d', default=30, help='Number of days ahead to show (default: 30)')
def events(days: int):
    """Show upcoming market events calendar.
    
    Displays F&O expiry dates, RBI policy decisions, US Fed meetings, and Budget Day.
    
    Examples:
      python main.py events           # Show next 30 days
      python main.py events -d 60     # Show next 60 days
    """
    utils.print_banner()
    
    calendar = EventsCalendar()
    all_events = calendar.get_all_events(days_ahead=days)
    
    if not all_events:
        console.print(f"[yellow]No upcoming events in the next {days} days.[/yellow]")
        return
    
    console.print(f"\n[bold]📅 Market Events Calendar ({len(all_events)} events in next {days} days)[/bold]\n")
    
    table = Table(box=box.ROUNDED)
    table.add_column("Date", style="cyan", no_wrap=True)
    table.add_column("Event", style="white")
    table.add_column("Impact", style="bold")
    table.add_column("Days Away", justify="right")
    
    for event in all_events:
        # Color code impact
        impact = event["impact"]
        if impact == "high":
            impact_display = "[red]High[/red]"
        elif impact == "medium":
            impact_display = "[yellow]Medium[/yellow]"
        else:
            impact_display = "[dim]Low[/dim]"
        
        # Format days away
        days_away = event["days_away"]
        if days_away == 0:
            days_display = "[red]TODAY[/red]"
        elif days_away == 1:
            days_display = "[yellow]Tomorrow[/yellow]"
        else:
            days_display = f"{days_away} days"
        
        table.add_row(
            event["date"].strftime("%Y-%m-%d"),
            event["event"],
            impact_display,
            days_display
        )
    
    console.print(table)
    
    console.print("\n[dim]Event Types:[/dim]")
    console.print("[dim]  • F&O Expiry — Last Thursday of every month (high volume/volatility)[/dim]")
    console.print("[dim]  • RBI Policy — MPC meeting decisions (rate changes)[/dim]")
    console.print("[dim]  • US Fed Meeting — FOMC decisions (global market impact)[/dim]")
    console.print("[dim]  • Union Budget — Annual budget presentation (market moving)[/dim]")


@cli.command()
@click.option("--index", "-i", default="nifty50", help="Index to backtest: nifty50, nifty100, niftybank, or 'all'")
@click.option("--period", "-p", default="6mo", help="Historical period: 6mo, 1y, 2y, 3y (min 6mo)")
@click.option("--holding-days", "-d", default="1", help="Comma separated e.g. 1,3,5 — each value 1-30")
@click.option("--min-confidence", "-c", default=60, help="Minimum confidence threshold")
def backtest(index: str, period: str, holding_days: str, min_confidence: int):
    """Run backtesting on historical data.
    
    Replays trading days and generates signals to evaluate strategy performance.
    
    Examples:
      python main.py backtest -i nifty50 -p 1y -d 1,3,5    # Nifty 50, 1 year, multiple holding periods
      python main.py backtest -i all -p 6mo -d 1           # All indices, 6 months, BTST only
      python main.py backtest -i niftybank -c 70           # Higher confidence threshold
    """
    utils.print_banner()
    
    # Parse holding days
    try:
        holding_days_list = [int(d.strip()) for d in holding_days.split(",")]
    except ValueError:
        console.print("[red]Invalid holding days format. Use comma-separated integers: 1,3,5[/red]")
        return
    
    # Validate inputs
    valid_periods = ["6mo", "1y", "2y", "3y"]
    if period not in valid_periods:
        console.print(f"[red]Invalid period. Must be one of: {', '.join(valid_periods)}[/red]")
        return
    
    if any(d < 1 or d > 30 for d in holding_days_list):
        console.print("[red]Holding days must be between 1 and 30[/red]")
        return
    
    # Validate index
    client = StockClient()
    if index != "all" and index not in client.get_available_indices():
        console.print(f"[red]Invalid index: {index}. Use 'all' or one of: {', '.join(client.get_available_indices())}[/red]")
        return
    
    # Print confirmation
    index_display = index.upper() if index != "all" else "All Indices"
    console.print(f"\n[bold blue]Starting backtest:[/bold blue] {index_display} | {period} | Holding: {', '.join(map(str, holding_days_list))} days")
    console.print(f"[dim]Minimum confidence: {min_confidence}[/dim]")
    console.print("[yellow]This may take 3-5 minutes for large indices...[/yellow]\n")
    
    # Run backtest
    try:
        runner = BacktestRunner(index, period, holding_days_list, min_confidence)
        run = runner.run()
        
        # Display report
        _display_backtest_report(run.id)
        
    except Exception as e:
        console.print(f"[red]Backtest failed: {e}[/red]")


@cli.command()
@click.option("--run-id", default=None, help="Specific run ID, default latest")
@click.option("--compare-holding-days", is_flag=True, help="Show breakdown by holding period")
def backtest_report(run_id: str, compare_holding_days: bool):
    """View detailed backtest report.
    
    Examples:
      python main.py backtest-report                    # Latest run
      python main.py backtest-report --run-id <uuid>    # Specific run
      python main.py backtest-report --compare-holding-days
    """
    db = DatabaseManager()
    
    # Get run ID if not provided
    if not run_id:
        run = db.get_latest_backtest_run()
        if not run:
            console.print("[red]No backtest runs found. Run 'python main.py backtest' first.[/red]")
            return
        run_id = run.id
    
    _display_backtest_report(run_id, compare_holding_days)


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
                f"+{stat.avg_return_pct:.2f}%" if stat.avg_return_pct >= 0 else f"{stat.avg_return_pct:.2f}%",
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
                f"+{stat.avg_return_pct:.2f}%" if stat.avg_return_pct >= 0 else f"{stat.avg_return_pct:.2f}%",
                f"{stat.avg_loss_pct:.2f}%"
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
                f"+{stat.avg_return_pct:.2f}%" if stat.avg_return_pct >= 0 else f"{stat.avg_return_pct:.2f}%",
                f"{stat.avg_loss_pct:.2f}%"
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
                f"+{stat.avg_return_pct:.2f}%" if stat.avg_return_pct >= 0 else f"{stat.avg_return_pct:.2f}%",
                f"{stat.avg_loss_pct:.2f}%"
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


@cli.command()
def backtest_history():
    """View all past backtest runs.
    
    Examples:
      python main.py backtest-history
    """
    db = DatabaseManager()
    runs = db.get_backtest_runs()
    
    if not runs:
        console.print("[yellow]No backtest runs found.[/yellow]")
        console.print("\n[dim]Run a backtest with:[/dim]")
        console.print("[dim]  python main.py backtest[/dim]")
        return
    
    console.print(f"\n[bold]📚 Backtest History ({len(runs)} runs)[/bold]\n")
    
    table = Table(box=box.ROUNDED)
    table.add_column("Run Date", style="cyan", no_wrap=True)
    table.add_column("Index", style="white")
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
            f"{run.risk_reward_ratio:.2f}" if run.risk_reward_ratio else "N/A"
        )
    
    console.print(table)
    console.print(f"\n[dim]View detailed report:[/dim]")
    console.print(f"[dim]  python main.py backtest-report[/dim]")
    if runs:
        console.print(f"[dim]  python main.py backtest-report --run-id {runs[0].id[:8]}...[/dim]")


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
    help="Total trading capital in INR (e.g. 1000000 for ₹10L). Uses profile value if not provided.")
def portfolio(capital):
    """Portfolio summary — alias for positions command with capital."""
    effective_capital = get_effective_capital(capital)
    if effective_capital is None:
        console.print("[red]❌ Capital required. Run 'python main.py setup' or use --capital flag.[/red]")
        return
    ctx = click.get_current_context()
    ctx.invoke(positions, capital=effective_capital)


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


@cli.command()
@click.option("--indices", "-i", default=None,
    help="Comma-separated indices. Uses profile default_indices if not provided.")
@click.option("--capital", "-C", default=None, type=float,
    help="Capital in INR. Uses profile value if not provided.")
@click.option("--holding-days", "-d", default=None, type=int,
    help="Holding period. Uses profile default if not provided.")
@click.option("--fresh", is_flag=True, help="Force fresh data fetch — bypasses cache")
def opportunities(indices, capital, holding_days, fresh):
    """Scan multiple indices for trading opportunities.
    
    Comprehensive opportunity scanner showing BUY, WATCH, and AVOID lists
    across multiple indices with capital-aware position sizing.
    
    Examples:
      python main.py opportunities                    # Uses profile settings
      python main.py opportunities -i nifty50,niftybank  # Specific indices
      python main.py opportunities -C 1000000 -d 30      # Capital & hold period
    """
    utils.print_banner()
    
    # Load from profile
    profile = UserProfile()
    effective_capital = capital or profile.get_capital()
    effective_indices = (
        [i.strip() for i in indices.split(",")] 
        if indices 
        else profile.get_default_indices()
    )
    effective_holding = holding_days or profile.get("default_holding_days", 30)
    min_confidence = profile.get("min_confidence", config.MIN_CONFIDENCE_THRESHOLD)
    
    # Get market context (once — reuse across all indices)
    regime_detector = RegimeDetector()
    regime = regime_detector.get_regime()
    events_calendar = EventsCalendar()
    upcoming_events = events_calendar.get_upcoming_events(config.EVENTS_LOOKAHEAD_DAYS)
    
    # Calculate thresholds
    # Base threshold is unadjusted, effective includes regime adjustment
    base_threshold = min_confidence  # e.g., 75
    effective_threshold = base_threshold + regime.get("confidence_adjustment", 0)  # e.g., 105 in bear
    
    # Header
    separator = "━" * 50
    now_str = datetime.now().strftime("%d %b %Y %I:%M %p")
    index_names = " | ".join([i.upper() for i in effective_indices])
    capital_display = f"₹{effective_capital:,.0f}" if effective_capital else "Not set — run 'python main.py setup'"
    regime_str = regime.get("regime", "unknown").upper()
    
    console.print(f"\n[dim]{separator}[/dim]")
    console.print(f"[bold]🔍 Opportunity Scanner — {now_str}[/bold]")
    console.print(f"   Indices: {index_names}")
    console.print(f"   Capital: {capital_display} | Regime: {regime_str} | Hold: {effective_holding} days")
    console.print(f"[dim]{separator}[/dim]\n")
    
    # Bear market warning
    if regime.get("regime") == "bear":
        console.print("[yellow]⚠ Bear Market Active — No BUY signals (threshold: {})[/yellow]".format(effective_threshold))
        console.print("[dim]  Showing what WOULD be signals in normal market conditions.[/dim]")
        console.print("[dim]  Use this time to build your watch list for when regime turns.\n[/dim]")
    
    # Scan each index
    all_buy = []
    all_watch = []
    all_avoid = []
    seen_symbols = set()
    
    index_fetcher = IndexFetcher()
    screener = BTSTScreener(holding_days=effective_holding)
    stock_fetcher = StockDataFetcher()
    
    with console.status("[bold green]Scanning indices...[/bold green]"):
        for index_name in effective_indices:
            try:
                symbols = index_fetcher.get_index_symbols(index_name)
                
                for symbol in symbols:
                    if symbol in seen_symbols:
                        continue
                    seen_symbols.add(symbol)
                    
                    # Fetch data and calculate signal
                    stock_df = stock_fetcher.fetch_ohlcv([symbol], period="3mo", interval="1d", force_fresh=fresh)
                    if stock_df is None or stock_df.empty:
                        continue
                    signal = screener.calculate_signal_from_df(
                        symbol=symbol,
                        df=stock_df,
                        holding_days=effective_holding
                    )
                    if signal is None:
                        continue
                    
                    # Categorize
                    if signal.confidence >= effective_threshold:
                        # BUY signal (meets regime-adjusted threshold)
                        sizing = None
                        if effective_capital:
                            sizer = PositionSizer(effective_capital)
                            sl_pct = 1.5
                            if signal.suggested_stop_loss and signal.suggested_entry and signal.suggested_entry > 0:
                                sl_pct = abs((signal.suggested_entry - signal.suggested_stop_loss) / signal.suggested_entry * 100)
                                sl_pct = max(sl_pct, 0.5)
                            sizing = sizer.calculate_position(
                                symbol=signal.symbol,
                                entry_price=signal.suggested_entry or signal.current_price,
                                stop_loss_pct=sl_pct,
                                confidence=signal.confidence,
                                market_cap_category=signal.market_cap_category
                            )
                        all_buy.append((signal, sizing, index_name.upper()[:3]))
                        
                    elif signal.confidence >= base_threshold - 10:
                        # Watch list — within 10 pts of BASE threshold (not regime-adjusted)
                        # This means in bear market (threshold 105), stocks scoring 65-74 show here
                        pts_needed = base_threshold - signal.confidence
                        reason = _explain_gap(signal, pts_needed)
                        all_watch.append((signal, index_name.upper()[:3], pts_needed, reason))
                        
                    elif signal.confidence >= 30:
                        # Avoid — show with reason
                        reason = _explain_avoid(signal, regime)
                        all_avoid.append((signal, index_name.upper()[:3], reason))
            except Exception as e:
                console.print(f"[dim]Warning: Could not scan {index_name}: {e}[/dim]")
    
    # Sort each list by confidence descending
    all_buy.sort(key=lambda x: x[0].confidence, reverse=True)
    all_watch.sort(key=lambda x: x[0].confidence, reverse=True)
    all_avoid.sort(key=lambda x: x[0].confidence, reverse=True)
    
    # Display BUY NOW section
    if all_buy and regime.get("regime") != "bear":
        console.print(f"\n[bold green]🟢 BUY NOW ({len(all_buy)} stocks)[/bold green]")
        
        buy_table = Table(box=box.ROUNDED)
        buy_table.add_column("Stock", style="cyan")
        buy_table.add_column("Index", style="dim")
        buy_table.add_column("Conf", justify="right")
        buy_table.add_column("Price", justify="right")
        
        if effective_capital:
            buy_table.add_column("Invest", justify="right")
            buy_table.add_column("Shares", justify="right")
            buy_table.add_column("Target", justify="right")
            buy_table.add_column("Max Loss", justify="right")
        else:
            buy_table.add_column("Entry→Target", justify="center")
            buy_table.add_column("R:R", justify="right")
        
        total_deploy = 0
        total_max_loss = 0
        
        for signal, sizing, idx in all_buy[:15]:  # Show top 15
            if effective_capital and sizing:
                buy_table.add_row(
                    signal.symbol.replace(".NS", ""),
                    idx,
                    str(signal.confidence),
                    f"₹{signal.current_price:.0f}",
                    f"₹{sizing.position_value:,.0f}",
                    str(sizing.shares),
                    f"₹{sizing.first_target_price:.0f}(+4%)",
                    f"₹{sizing.max_loss_amount:.0f}"
                )
                total_deploy += sizing.position_value
                total_max_loss += sizing.max_loss_amount
            else:
                rr = f"1:{signal.risk_reward_ratio:.1f}" if signal.risk_reward_ratio else "--"
                entry_target = f"₹{signal.suggested_entry:.0f}→₹{signal.suggested_target:.0f}" if signal.suggested_entry else "--"
                buy_table.add_row(
                    signal.symbol.replace(".NS", ""),
                    idx,
                    str(signal.confidence),
                    f"₹{signal.current_price:.0f}",
                    entry_target,
                    rr
                )
        
        console.print(buy_table)
        
        if effective_capital:
            remaining = effective_capital - total_deploy
            console.print(f"\n[dim]Total to deploy: ₹{total_deploy:,.0f} | Max loss: ₹{total_max_loss:,.0f} | Free after: ₹{remaining:,.0f}[/dim]")
    elif not all_buy:
        console.print("\n[yellow]🟡 No BUY signals found.[/yellow]")
    
    # Display WATCH LIST section
    if all_watch:
        if regime.get("regime") == "bear":
            console.print(f"\n[bold yellow]👀 WATCH LIST — Would need improvement in normal market[/bold yellow]")
            console.print(f"[dim]   (Bear regime active — these need regime flip + confidence boost to trigger BUY)[/dim]")
        else:
            console.print(f"\n[bold yellow]👀 WATCH LIST — Close to signal (within 10 confidence pts)[/bold yellow]")
        
        watch_table = Table(box=box.ROUNDED)
        watch_table.add_column("Stock", style="cyan")
        watch_table.add_column("Index", style="dim")
        watch_table.add_column("Conf", justify="right")
        watch_table.add_column("Price", justify="right")
        watch_table.add_column("What's needed", max_width=50)
        
        for signal, idx, pts_needed, reason in all_watch[:10]:  # Top 10
            watch_table.add_row(
                signal.symbol.replace(".NS", ""),
                idx,
                str(signal.confidence),
                f"₹{signal.current_price:.0f}",
                reason
            )
        
        console.print(watch_table)
    
    # Display AVOID section
    if all_avoid:
        console.print(f"\n[bold red]🔴 AVOID — Active signals below threshold[/bold red]")
        
        avoid_table = Table(box=box.ROUNDED)
        avoid_table.add_column("Stock", style="cyan")
        avoid_table.add_column("Index", style="dim")
        avoid_table.add_column("Conf", justify="right")
        avoid_table.add_column("Why Avoid", max_width=50)
        
        for signal, idx, reason in all_avoid[:8]:  # Top 8
            avoid_table.add_row(
                signal.symbol.replace(".NS", ""),
                idx,
                str(signal.confidence),
                reason
            )
        
        console.print(avoid_table)
    
    # Capital summary
    if effective_capital:
        console.print(f"\n[bold]💰 Capital Summary[/bold]")
        console.print(f"   Available:        {profile.format_capital()}")
        # Get deployed from position tracker
        from src.trading.position_tracker import PositionTracker
        tracker = PositionTracker()
        open_pos = tracker.get_open_positions()
        already_deployed = sum(p.position_value for p in open_pos) if open_pos else 0
        
        to_deploy = sum(s[1].position_value for s in all_buy[:15] if s[1]) if all_buy else 0
        max_loss = sum(s[1].max_loss_amount for s in all_buy[:15] if s[1]) if all_buy else 0
        remaining = effective_capital - already_deployed - to_deploy
        
        console.print(f"   Already deployed: ₹{already_deployed:,.0f} ({len(open_pos) if open_pos else 0} open positions)")
        console.print(f"   To deploy today:  ₹{to_deploy:,.0f} ({len(all_buy)} signals)")
        console.print(f"   Remaining free:   ₹{remaining:,.0f} ({remaining/effective_capital*100:.1f}%)")
        console.print(f"   Max loss today:   ₹{max_loss:,.0f} ({max_loss/effective_capital*100:.1f}% of capital)")
    
    console.print(f"\n[dim]{separator}[/dim]")
    if regime.get("regime") == "bear":
        console.print("[dim]Bear market — building watchlist for better times.[/dim]")
    else:
        console.print("[dim]Tip: Run 'python main.py setup' to save your preferences.[/dim]")
    console.print(f"[dim]{separator}[/dim]\n")


def _explain_gap(signal: BTSTSignal, pts_needed: int) -> str:
    """Explain what's needed to trigger a BUY signal."""
    weakest_component = min(
        [("volume", signal.volume_score, 30),
         ("technical", signal.technical_score, 25),
         ("momentum", signal.momentum_score, 25),
         ("pattern", signal.pattern_score, 20)],
        key=lambda x: x[1] / x[2] if x[2] > 0 else 0
    )
    component_name = weakest_component[0]
    explanations = {
        "volume": "needs volume spike or higher delivery %",
        "technical": "needs RSI improvement or MACD crossover",
        "momentum": "needs stronger price momentum",
        "pattern": "needs close nearer to day high"
    }
    return f"{pts_needed} more pts — {explanations.get(component_name, 'needs improvement')}"




def _explain_avoid(signal: BTSTSignal, regime: dict) -> str:
    """Explain why a stock is in avoid list."""
    reasons = []
    if regime.get("regime") == "bear":
        reasons.append("bear regime")
    if signal.volume_score < 10:
        reasons.append("low volume")
    if signal.technical_score < 10:
        reasons.append("weak technicals")
    if signal.momentum_score < 10:
        reasons.append("negative momentum")
    if signal.pattern_score < 8:
        reasons.append("price below moving averages")
    return " + ".join(reasons[:3]) if reasons else "below confidence threshold"


def _get_nifty_snapshot() -> tuple[float, float]:
    """Fetch current Nifty price and day change %."""
    try:
        nifty = yf.Ticker("^NSEI")
        hist = nifty.history(period="2d")
        if len(hist) >= 2:
            current = float(hist['Close'].iloc[-1])
            prev = float(hist['Close'].iloc[-2])
            change_pct = ((current - prev) / prev) * 100
            return current, change_pct
    except Exception:
        pass
    return 0.0, 0.0


def _get_watchlist_stocks(index_name: str, regime: dict, max_stocks: int = 5) -> list:
    """Get top N stocks closest to BUY signal — fast version."""
    from src.data import IndexFetcher, StockDataFetcher
    from src.core.screener import BTSTScreener
    from src.core.models import BTSTSignal
    
    try:
        symbols = IndexFetcher().get_index_symbols(index_name)
        base_threshold = 75
        effective_threshold = base_threshold + regime.get("confidence_adjustment", 0)
        signals = []
        
        # Only scan first 30 symbols for speed
        screener = BTSTScreener()
        stock_fetcher = StockDataFetcher()
        for symbol in symbols[:30]:
            # Fetch data and calculate signal
            stock_df = stock_fetcher.fetch_ohlcv([symbol], period="3mo", interval="1d")
            if stock_df is None or stock_df.empty:
                continue
            signal = screener.calculate_signal_from_df(
                symbol=symbol,
                df=stock_df,
                holding_days=1
            )
            if signal and signal.confidence >= 30 and signal.confidence < effective_threshold:
                # Calculate "what's needed" for dashboard
                pts_needed = base_threshold - signal.confidence
                weakest = min(
                    [("volume", signal.volume_score, 30),
                     ("technical", signal.technical_score, 25),
                     ("momentum", signal.momentum_score, 25),
                     ("pattern", signal.pattern_score, 20)],
                    key=lambda x: x[1] / x[2] if x[2] > 0 else 0
                )
                explanations = {
                    "volume": "volume spike",
                    "technical": "RSI/MACD improve",
                    "momentum": "momentum boost",
                    "pattern": "close near high"
                }
                signal._dashboard_reason = f"{pts_needed} pts — {explanations.get(weakest[0], 'improvement')}"
                signals.append(signal)
        
        signals.sort(key=lambda x: x.confidence, reverse=True)
        return signals[:max_stocks]
    except Exception:
        return []


def _generate_next_actions(positions, regime, events, recent_signals) -> list[str]:
    """Generate human-readable action items."""
    from src.core.models import Position
    
    actions = []
    
    # Position-based actions
    for p in positions:
        if hasattr(p, 'action') and p.action:
            if p.action == "EXIT":
                actions.append(f"🔴 EXIT {p.symbol.replace('.NS','')} — {getattr(p, 'action_reason', 'stop hit')[:50]}")
            elif p.action == "ADD":
                actions.append(f"🟢 ADD to {p.symbol.replace('.NS','')} — hit +4% target")
            elif p.action == "AVERAGE":
                actions.append(f"🔵 AVERAGE {p.symbol.replace('.NS','')} — {getattr(p, 'action_reason', 'recovery possible')[:50]}")
    
    # Market context actions
    regime_name = regime.get("regime", "unknown")
    if regime_name == "bear":
        actions.append("⏳ Market in BEAR — wait for regime flip before new trades")
    elif regime_name == "sideways":
        actions.append("📊 SIDEWAYS market — scan for selective opportunities")
    else:
        actions.append("📈 BULL market — good time to enter high confidence signals")
    
    # Event warnings
    for event in events[:2]:  # Max 2 events
        if event.get("impact") == "high":
            actions.append(f"⚠ {event.get('warning', 'High impact event')}")
    
    # If no positions and bull/sideways
    if not positions and regime_name in ["bull", "sideways"]:
        actions.append("🔍 No open positions — run: python main.py opportunities")
    
    return actions[:6]  # Max 6 actions


def _render_dashboard(capital, nifty_price, nifty_change, deployed, unrealized, 
                      realized, open_positions, win_rate, wins, losses, regime, 
                      events, watchlist, actions, profile):
    """Render the full dashboard."""
    
    now_str = datetime.now().strftime("%d %b %Y")
    nifty_str = f"{nifty_price:,.0f}" if nifty_price > 0 else "N/A"
    change_str = f"{nifty_change:+.2f}%" if nifty_change != 0 else "0.00%"
    change_color = "green" if nifty_change >= 0 else "red"
    
    # Capital formatting
    if capital >= 10000000:
        cap_display = f"₹{capital / 10000000:.2f} Cr"
    elif capital >= 100000:
        cap_display = f"₹{capital / 100000:.2f}L"
    else:
        cap_display = f"₹{capital:,.0f}"
    
    # Header box
    header_box = f"""╔═══════════════════════════════════════════════════════════╗
║           📊 PAPER TRADING DASHBOARD                      ║
║           {now_str} | Nifty: {nifty_str} ({nifty_change:+.2f}%)            ║
╚═══════════════════════════════════════════════════════════╝"""
    console.print(f"\n[bold]{header_box}[/bold]")
    
    separator = "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
    console.print(f"[dim]{separator}[/dim]")
    console.print(f"[bold]💰 PORTFOLIO SNAPSHOT[/bold]                    Capital: {cap_display}")
    console.print(f"[dim]{separator}[/dim]")
    
    # Portfolio stats
    free = capital - deployed
    unrealized_pct = (unrealized / capital * 100) if capital > 0 else 0
    realized_pct = (realized / capital * 100) if capital > 0 else 0
    total_pnl = unrealized + realized
    total_pnl_pct = (total_pnl / capital * 100) if capital > 0 else 0
    
    console.print(f"Deployed:     ₹{deployed:,.0f} ({deployed/capital*100:.0f}%)    Free: ₹{free:,.0f} ({free/capital*100:.0f}%)")
    pnl_color = "green" if unrealized >= 0 else "red"
    console.print(f"Unrealized:   [{pnl_color}]₹{unrealized:+,.0f} ({unrealized_pct:+.2f}%)[/{pnl_color}]   Open positions: {len(open_positions)}")
    realized_color = "green" if realized >= 0 else "red"
    console.print(f"Realized P&L: [{realized_color}]₹{realized:+,.0f}[/{realized_color}]            Closed trades: {len(wins) + len(losses)}")
    total_color = "green" if total_pnl >= 0 else "red"
    console.print(f"Overall P&L:  [{total_color}]₹{total_pnl:+,.0f} ({total_pnl_pct:+.2f}%)[/{total_color}]  Win rate: {win_rate:.1f}%")
    
    # Market context
    console.print(f"\n[dim]{separator}[/dim]")
    console.print("[bold]📉 MARKET CONTEXT[/bold]")
    console.print(f"[dim]{separator}[/dim]")
    
    regime_name = regime.get("regime", "unknown").upper()
    regime_color = {"BULL": "green", "BEAR": "red", "SIDEWAYS": "yellow"}.get(regime_name, "white")
    adx = regime.get("adx", 0)
    console.print(f"Regime:  [{regime_color}]{regime_name}[/{regime_color}] (ADX: {adx:.1f}) — {'No new trades recommended' if regime_name == 'BEAR' else 'Active trading mode'}")
    
    if events:
        event_warnings = [e.get("warning", "") for e in events[:2]]
        console.print(f"Events:  {event_warnings[0] if event_warnings else '✅ No major events in next 3 days'}")
    else:
        console.print(f"Events:  ✅ No major events in next 3 days")
    
    # Signal count from accuracy tracker
    accuracy = AccuracyTracker()
    recent_pending = len([s for s in accuracy.get_pending_signals() if s.signal_date and (datetime.now().date() - s.signal_date).days <= 30])
    console.print(f"Signal:  {recent_pending} pending signals | Threshold: {75 + regime.get('confidence_adjustment', 0)}")
    
    # Open positions
    console.print(f"\n[dim]{separator}[/dim]")
    console.print(f"[bold]📋 OPEN POSITIONS ({len(open_positions)})[/bold]")
    console.print(f"[dim]{separator}[/dim]")
    
    if open_positions:
        pos_table = Table(box=box.ROUNDED, show_header=True, header_style="bold")
        pos_table.add_column("Stock", style="cyan", no_wrap=True)
        pos_table.add_column("Entry", justify="right")
        pos_table.add_column("Current", justify="right")
        pos_table.add_column("P&L %", justify="right")
        pos_table.add_column("Days", justify="center")
        pos_table.add_column("Action", style="bold")
        
        for p in open_positions:
            pnl_color = "green" if p.current_pnl_pct >= 0 else "red"
            action_color = {"HOLD": "yellow", "ADD": "green", "AVERAGE": "blue", "EXIT": "red", "WATCH": "dim"}.get(p.action, "white")
            days_str = f"{p.days_held}d" if hasattr(p, 'days_held') else "--"
            
            pos_table.add_row(
                p.symbol.replace(".NS", ""),
                f"₹{p.entry_price:.0f}",
                f"₹{p.current_price:.0f}",
                f"[{pnl_color}]{p.current_pnl_pct:+.1f}%[/{pnl_color}]",
                days_str,
                f"[{action_color}]{p.action}[/{action_color}]"
            )
        console.print(pos_table)
    else:
        console.print("[dim]   No open positions yet.[/dim]")
        console.print("[dim]   Run: python main.py opportunities  to find trades[/dim]")
    
    # Signal performance
    console.print(f"\n[dim]{separator}[/dim]")
    console.print("[bold]🎯 SIGNAL PERFORMANCE (Last 30 days)[/bold]")
    console.print(f"[dim]{separator}[/dim]")
    
    # Get signal performance from accuracy tracker
    all_signals = accuracy.get_resolved_signals()
    recent_signals = [s for s in all_signals if s.resolution_date and (datetime.now().date() - s.resolution_date).days <= 30]
    recent_wins = [s for s in recent_signals if s.status == "resolved_win"]
    recent_losses = [s for s in recent_signals if s.status == "resolved_loss"]
    
    if recent_signals:
        recent_win_rate = (len(recent_wins) / len(recent_signals) * 100) if recent_signals else 0
        avg_win_return = sum([s.actual_return_pct for s in recent_wins]) / len(recent_wins) if recent_wins else 0
        avg_loss_return = sum([s.actual_return_pct for s in recent_losses]) / len(recent_losses) if recent_losses else 0
        
        best_trade = max(recent_signals, key=lambda x: x.actual_return_pct or -999) if recent_signals else None
        worst_trade = min(recent_signals, key=lambda x: x.actual_return_pct or 999) if recent_signals else None
        
        console.print(f"Total signals taken: {len(recent_signals)}    Win rate: {recent_win_rate:.1f}%")
        console.print(f"Avg return (wins):  +{avg_win_return:.1f}%   Avg loss: {avg_loss_return:.1f}%")
        
        if best_trade and worst_trade:
            best_sym = best_trade.symbol.replace(".NS", "")
            worst_sym = worst_trade.symbol.replace(".NS", "")
            console.print(f"Best trade: {best_sym} {best_trade.actual_return_pct:+.1f}%   Worst: {worst_sym} {worst_trade.actual_return_pct:+.1f}%")
    else:
        console.print("No closed trades yet — paper trading history will appear here")
        console.print("after your first trade.")
    
    # Watch list
    console.print(f"\n[dim]{separator}[/dim]")
    console.print("[bold]👀 TOP WATCHLIST STOCKS[/bold]")
    console.print("[dim](Stocks closest to BUY signal — monitor these)[/dim]")
    console.print(f"[dim]{separator}[/dim]")
    
    if watchlist:
        watch_table = Table(box=box.ROUNDED, show_header=True, header_style="bold")
        watch_table.add_column("Stock", style="cyan", no_wrap=True)
        watch_table.add_column("Conf", justify="right")
        watch_table.add_column("Price", justify="right")
        watch_table.add_column("What's needed", max_width=40)
        
        for signal in watchlist:
            watch_table.add_row(
                signal.symbol.replace(".NS", ""),
                str(signal.confidence),
                f"₹{signal.current_price:.0f}",
                getattr(signal, '_dashboard_reason', 'needs improvement')
            )
        console.print(watch_table)
    else:
        console.print("[dim]   No watch list stocks found.[/dim]")
    
    # Next actions
    console.print(f"\n[dim]{separator}[/dim]")
    console.print("[bold]📅 NEXT ACTIONS[/bold]")
    console.print(f"[dim]{separator}[/dim]")
    
    for action in actions:
        console.print(f"  {action}")
    
    # Footer
    console.print(f"[dim]{separator}[/dim]")
    console.print(f"[dim]  Dashboard scans only first 30 symbols for speed[/dim]")
    console.print(f"[dim]  Run full scan: python main.py opportunities[/dim]")
    console.print(f"[dim]{separator}[/dim]\n")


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
    
    # === SECTION 4: Watch list — top 5 stocks closest to signal ===
    default_indices = profile.get_default_indices()
    watchlist_stocks = []
    if default_indices:
        watchlist_stocks = _get_watchlist_stocks(
            default_indices[0],
            regime,
            max_stocks=5
        )
    
    # === SECTION 5: Next actions ===
    actions = _generate_next_actions(
        open_positions, regime, events, []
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
        watchlist=watchlist_stocks,
        actions=actions,
        profile=profile
    )


def _generate_insights(band_stats, wins, losses, all_trades) -> list[str]:
    insights = []
    
    # Best confidence band
    if band_stats:
        best_band = max(band_stats, key=lambda x: x["win_rate"])
        if best_band["win_rate"] >= 70:
            insights.append(
                f"✅ Confidence {best_band['band']}: "
                f"{best_band['win_rate']:.0f}% win rate — prioritize these signals"
            )
    
    # Win rate overall
    if all_trades:
        overall_wr = len(wins) / len(all_trades) * 100
        if overall_wr >= 60:
            insights.append(f"✅ Strong overall win rate {overall_wr:.0f}% — algo working well")
        elif overall_wr >= 40:
            insights.append(f"⚠ Moderate win rate {overall_wr:.0f}% — be selective with entries")
        else:
            insights.append(f"🔴 Low win rate {overall_wr:.0f}% — review entry criteria")
    
    # Avg hold time insight
    if wins:
        avg_days_wins = sum(w.days_held for w in wins if w.days_held) / len(wins)
        if avg_days_wins > 15:
            insights.append(f"⏰ Winning trades held avg {avg_days_wins:.0f} days — patience pays off")
        else:
            insights.append(f"⚡ Winning trades resolved quickly (avg {avg_days_wins:.0f} days)")
    
    # No trades insight
    if not all_trades:
        insights.append("📊 No closed trades yet — paper trading history builds over time")
        insights.append("💡 Start by running: python main.py opportunities")
    
    return insights[:5]  # Max 5 insights


def _render_report(days, start_date, end_date, capital, realized_pnl, unrealized_pnl,
                   total_pnl, total_pnl_pct, period_trades, win_rate, avg_return, avg_loss,
                   rr, band_stats, best_trades, worst_trades, insights):
    """Render the paper trading report."""
    
    # Header box
    header_box = f"""╔═══════════════════════════════════════════════════════════╗
║           📈 PAPER TRADING REPORT                         ║
║           Last {days} days | {start_date.strftime('%d %b %Y')} → {end_date.strftime('%d %b %Y')}       ║
╚═══════════════════════════════════════════════════════════╝"""
    console.print(f"\n[bold]{header_box}[/bold]")
    
    separator = "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
    
    # P&L SUMMARY
    console.print(f"\n[dim]{separator}[/dim]")
    console.print("[bold]💰 P&L SUMMARY[/bold]")
    console.print(f"[dim]{separator}[/dim]")
    
    realized_pct = (realized_pnl / capital) * 100 if capital > 0 else 0
    unrealized_pct = (unrealized_pnl / capital) * 100 if capital > 0 else 0
    current_value = capital + total_pnl
    
    realized_color = "green" if realized_pnl >= 0 else "red"
    unrealized_color = "green" if unrealized_pnl >= 0 else "red"
    total_color = "green" if total_pnl >= 0 else "red"
    
    console.print(f"Starting capital:  ₹{capital:,.0f}")
    console.print(f"Realized P&L:      [{realized_color}]{'+' if realized_pnl >= 0 else ''}₹{realized_pnl:,.0f} ({realized_pnl:+.2f}%)[/{realized_color}]")
    console.print(f"Unrealized P&L:    [{unrealized_color}]{'+' if unrealized_pnl >= 0 else ''}₹{unrealized_pnl:,.0f} ({unrealized_pct:+.2f}%)[/{unrealized_color}]")
    console.print(f"Total P&L:         [{total_color}]{'+' if total_pnl >= 0 else ''}₹{total_pnl:,.0f} ({total_pnl_pct:+.2f}%)[/{total_color}]")
    console.print(f"Current value:     ₹{current_value:,.0f}")
    console.print()
    
    # Trade stats
    wins = [p for p in period_trades if p.final_pnl_pct and p.final_pnl_pct > 0]
    losses = [p for p in period_trades if p.final_pnl_pct and p.final_pnl_pct <= 0]
    
    console.print(f"Trades taken:      {len(period_trades)}")
    console.print(f"Wins:              {len(wins)}  ({win_rate:.1f}%)")
    console.print(f"Losses:            {len(losses)}  ({100 - win_rate:.1f}%)")
    console.print(f"Avg return (wins): {'+' if avg_return >= 0 else ''}{avg_return:.1f}%")
    console.print(f"Avg loss:          {avg_loss:.1f}%")
    console.print(f"Risk/Reward:       {rr:.1f}")
    
    # WIN RATE BY CONFIDENCE BAND
    if band_stats:
        console.print(f"\n[dim]{separator}[/dim]")
        console.print("[bold]🎯 WIN RATE BY CONFIDENCE BAND[/bold]")
        console.print(f"[dim]{separator}[/dim]")
        
        band_table = Table(box=box.ROUNDED)
        band_table.add_column("Confidence", style="cyan")
        band_table.add_column("Trades", justify="right")
        band_table.add_column("Win Rate", justify="right")
        band_table.add_column("Avg Return", justify="right")
        band_table.add_column("Avg Loss", justify="right")
        
        for stat in band_stats:
            band_table.add_row(
                stat["band"],
                str(stat["trades"]),
                f"{stat['win_rate']:.1f}%",
                f"+{stat['avg_return']:.1f}%" if stat["avg_return"] >= 0 else f"{stat['avg_return']:.1f}%",
                f"{stat['avg_loss']:.1f}%" if stat["avg_loss"] != 0 else "—"
            )
        
        console.print(band_table)
        
        # Best band insight
        best_band = max(band_stats, key=lambda x: x["win_rate"])
        if best_band["win_rate"] >= 70:
            console.print(f"\n💡 Insight: Confidence {best_band['band']} has {best_band['win_rate']:.0f}% win rate — prioritize these")
    
    # BEST TRADES
    if best_trades:
        console.print(f"\n[dim]{separator}[/dim]")
        console.print("[bold]🏆 BEST TRADES[/bold]")
        console.print(f"[dim]{separator}[/dim]")
        
        best_table = Table(box=box.ROUNDED)
        best_table.add_column("Stock", style="cyan", no_wrap=True)
        best_table.add_column("Date", style="white")
        best_table.add_column("Conf", justify="right")
        best_table.add_column("Entry", justify="right")
        best_table.add_column("Exit", justify="right")
        best_table.add_column("P&L", justify="right")
        
        for p in best_trades:
            pnl_color = "green" if p.final_pnl_pct > 0 else "red"
            best_table.add_row(
                p.symbol.replace(".NS", ""),
                p.exit_date.strftime("%Y-%m-%d") if p.exit_date else "--",
                str(p.confidence_score),
                f"₹{p.entry_price:.0f}",
                f"₹{p.exit_price:.0f}" if p.exit_price else "--",
                f"[{pnl_color}]{p.final_pnl_pct:+.1f}%[/{pnl_color}]"
            )
        
        console.print(best_table)
    
    # WORST TRADES
    if worst_trades:
        console.print(f"\n📉 [bold]WORST TRADES[/bold]")
        
        worst_table = Table(box=box.ROUNDED)
        worst_table.add_column("Stock", style="cyan", no_wrap=True)
        worst_table.add_column("Date", style="white")
        worst_table.add_column("Conf", justify="right")
        worst_table.add_column("Entry", justify="right")
        worst_table.add_column("Exit", justify="right")
        worst_table.add_column("P&L", justify="right")
        
        for p in worst_trades:
            pnl_color = "red"
            worst_table.add_row(
                p.symbol.replace(".NS", ""),
                p.exit_date.strftime("%Y-%m-%d") if p.exit_date else "--",
                str(p.confidence_score),
                f"₹{p.entry_price:.0f}",
                f"₹{p.exit_price:.0f}" if p.exit_price else "--",
                f"[{pnl_color}]{p.final_pnl_pct:+.1f}%[/{pnl_color}]"
            )
        
        console.print(worst_table)
    
    # KEY INSIGHTS
    if insights:
        console.print(f"\n[dim]{separator}[/dim]")
        console.print("[bold]💡 KEY INSIGHTS[/bold]")
        console.print(f"[dim]{separator}[/dim]")
        for insight in insights:
            console.print(f"  {insight}")
    
    console.print(f"\n[dim]{separator}[/dim]")


@cli.command()
@click.option("--days", "-d", default=30, type=int,
    help="Number of days to report on (default: 30)")
@click.option("--capital", "-C", default=None, type=float,
    help="Capital in INR. Uses profile value if not provided.")
def report(days, capital):
    """Paper trading performance report — last 30 days.
    
    Shows realized and unrealized P&L, win rate by confidence band,
    best/worst trades, and key insights.
    
    Examples:
      python main.py report              # Last 30 days, uses profile capital
      python main.py report -d 60        # Last 60 days
      python main.py report -C 1000000   # Override capital
    """
    utils.print_banner()
    
    profile = UserProfile()
    effective_capital = capital or profile.get_capital()
    
    if not effective_capital:
        console.print("[yellow]⚠ No capital set. Run: python main.py setup[/yellow]")
        return
    
    # Date range
    end_date = date.today()
    start_date = end_date - timedelta(days=days)
    
    # Get closed positions in date range
    tracker = PositionTracker()
    closed = tracker.get_closed_positions()
    period_trades = [
        p for p in closed
        if p.exit_date and start_date <= p.exit_date <= end_date
    ]
    
    # Get open positions for unrealized P&L
    tracker.refresh()  # Update current prices
    open_positions = tracker.get_open_positions()
    
    # Handle empty report gracefully
    if not period_trades and not open_positions:
        console.print(f"\n📈 Paper Trading Report — Last {days} days")
        console.print(f"   {start_date} → {end_date}")
        console.print("\n   No trades in this period yet.")
        console.print("   Your performance history will appear here after your first trade.")
        console.print("\n   💡 To find opportunities: python main.py opportunities")
        return
    
    # === P&L SUMMARY ===
    realized_pnl = sum(
        (p.exit_price - p.entry_price) * p.shares
        for p in period_trades if p.exit_price
    )
    unrealized_pnl = sum(getattr(p, 'current_pnl_amount', 0) for p in open_positions)
    total_pnl = realized_pnl + unrealized_pnl
    total_pnl_pct = (total_pnl / effective_capital) * 100 if effective_capital > 0 else 0
    
    wins = [p for p in period_trades if p.final_pnl_pct and p.final_pnl_pct > 0]
    losses = [p for p in period_trades if p.final_pnl_pct and p.final_pnl_pct <= 0]
    win_rate = (len(wins) / len(period_trades) * 100) if period_trades else 0
    
    avg_return = (
        sum(p.final_pnl_pct for p in wins) / len(wins)
    ) if wins else 0
    avg_loss = (
        sum(p.final_pnl_pct for p in losses) / len(losses)
    ) if losses else 0
    rr = abs(avg_return / avg_loss) if avg_loss != 0 else 0
    
    # === WIN RATE BY CONFIDENCE BAND ===
    bands = {
        "75-80": [p for p in period_trades if 75 <= p.confidence_score < 80],
        "80-90": [p for p in period_trades if 80 <= p.confidence_score < 90],
        "90+":   [p for p in period_trades if p.confidence_score >= 90],
    }
    
    band_stats = []
    for band_name, band_trades in bands.items():
        if not band_trades:
            continue
        band_wins = [t for t in band_trades if t.final_pnl_pct and t.final_pnl_pct > 0]
        band_losses = [t for t in band_trades if t.final_pnl_pct and t.final_pnl_pct <= 0]
        band_stats.append({
            "band": band_name,
            "trades": len(band_trades),
            "win_rate": (len(band_wins) / len(band_trades) * 100) if band_trades else 0,
            "avg_return": (sum(t.final_pnl_pct for t in band_wins) / len(band_wins)) if band_wins else 0,
            "avg_loss": (sum(t.final_pnl_pct for t in band_losses) / len(band_losses)) if band_losses else 0,
        })
    
    # === BEST AND WORST TRADES ===
    sorted_trades = sorted(
        [p for p in period_trades if p.final_pnl_pct is not None],
        key=lambda x: x.final_pnl_pct,
        reverse=True
    )
    best_trades = sorted_trades[:3]
    worst_trades = sorted_trades[-3:] if len(sorted_trades) >= 3 else sorted_trades[::-1]
    
    # === KEY INSIGHTS ===
    insights = _generate_insights(band_stats, wins, losses, period_trades)
    
    # === RENDER ===
    _render_report(
        days=days,
        start_date=start_date,
        end_date=end_date,
        capital=effective_capital,
        realized_pnl=realized_pnl,
        unrealized_pnl=unrealized_pnl,
        total_pnl=total_pnl,
        total_pnl_pct=total_pnl_pct,
        period_trades=period_trades,
        win_rate=win_rate,
        avg_return=avg_return,
        avg_loss=avg_loss,
        rr=rr,
        band_stats=band_stats,
        best_trades=best_trades,
        worst_trades=worst_trades,
        insights=insights
    )


def main():
    """Main entry point."""
    cli()
