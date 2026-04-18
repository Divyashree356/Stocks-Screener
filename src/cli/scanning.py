"""Scanning commands: scan, analyze, stocks."""

from typing import Optional

import click
import pandas as pd

import config
from src.core.screener import BTSTScreener
from src.data.client import StockClient
from src.data import StockDataFetcher
from src.market.events_calendar import EventsCalendar
from src.analysis.market_regime import RegimeDetector
from src.trading.position_sizer import PositionSizer
from src.storage.profile import get_effective_capital, get_lookback_days
from src import helpers as utils
from src.trading.position_tracker import PositionTracker
from ._group import cli, console, accuracy_tracker
from ._helpers import _print_regime_header, _display_signals_table, _display_capital_summary, _display_add_more_table


@cli.command()
@click.option('--symbols', '-s', help='Comma-separated stock symbols')
@click.option('--index', '-i', default=None, help='Single index (e.g. nifty50). If not provided, uses profile default_indices.')
@click.option('--indices', default=None, help='Comma-separated indices (e.g. nifty50,niftybank). Overrides profile default_indices.')
@click.option('--file', '-f', type=click.Path(), help='File with stock symbols')
@click.option('--watchlist', '-w', 'use_watchlist', is_flag=True, help='Scan from watchlist (uses per-symbol holding days)')
@click.option('--list', 'list_name', default=None, help='Watchlist list name to scan (use with --watchlist)')
@click.option('--min-confidence', '-c', default=None, type=int, help='Minimum confidence threshold (default: 70 for swing, 75 for btst/long)')
@click.option('--holding-days', '-d', default=None, type=int, help='Override holding period for all stocks (1-30)')
@click.option('--export', '-e', type=click.Path(), help='Export results to file')
@click.option('--format', 'export_format', type=click.Choice(['csv', 'json']), default='csv', help='Export format')
@click.option('--capital', '-C', default=None, type=float, help='Total trading capital in INR (e.g. 1000000 for ₹10L). Uses profile value if not provided.')
@click.option('--fresh', is_flag=True, help='Force fresh data fetch — bypasses cache')
@click.option('--exact-days', 'exact_days', is_flag=True, help='Use exactly the specified holding days (disables smart-days)')
@click.option('--top', 'top_n', default=5, type=int, help='Max results to show (default: 5)')
@click.option('--portfolio', '-p', default=None, help='Scan all open positions in a portfolio (e.g. divyashree-zerodha)')
@click.option('--mode', '-m', default='btst', type=click.Choice(['btst', 'swing', 'long']), help='Scan mode: btst (1-5d), swing (7-15d), long (20-30d)')
def scan(symbols: Optional[str], index: Optional[str], indices: Optional[str], file: Optional[str], use_watchlist: bool, list_name: Optional[str], min_confidence: Optional[int], holding_days: Optional[int], export: Optional[str], export_format: str, capital: Optional[float], fresh: bool, exact_days: bool, top_n: int, portfolio: Optional[str], mode: str):
    utils.print_banner()

    # Get effective capital from flag or profile
    effective_capital = get_effective_capital(capital)

    # Apply mode-appropriate default threshold when user didn't explicitly set one
    if min_confidence is None:
        if mode == "swing":
            min_confidence = config.MIN_CONFIDENCE_SWING
        elif mode == "long":
            min_confidence = config.MIN_CONFIDENCE_LONG
        else:
            min_confidence = config.MIN_CONFIDENCE_THRESHOLD

    # holding_days default
    if holding_days is None:
        holding_days = config.DEFAULT_HOLDING_PERIOD
    holding_days = max(1, min(holding_days, 30))

    # per-symbol holding days map (populated for watchlist mode)
    symbol_days: dict = {}

    client = StockClient()

    # Resolve which indices to scan
    portfolio_map: dict = {}  # symbol -> Position, populated when --portfolio used
    if portfolio:
        tracker = PositionTracker(portfolio=portfolio)
        open_pos = tracker.get_open_positions()
        if not open_pos:
            console.print(f"[yellow]No open positions in '{portfolio}' portfolio.[/yellow]")
            return
        from datetime import date, timedelta
        from src.storage.profile import UserProfile
        lookback_days = get_lookback_days()
        default_holding_days = UserProfile().get("default_holding_days", config.DEFAULT_HOLDING_PERIOD)
        cutoff = date.today() - timedelta(days=lookback_days)
        recent_pos = [p for p in open_pos if p.entry_date >= cutoff]
        skipped = len(open_pos) - len(recent_pos)
        symbol_list = [p.symbol for p in recent_pos]
        portfolio_map = {p.symbol: p for p in recent_pos}
        # Per-symbol remaining holding days
        today = date.today()
        for p in recent_pos:
            days_held = (today - p.entry_date).days if p.entry_date else 0
            symbol_days[p.symbol] = max(1, default_holding_days - days_held)
        source_label = f"portfolio:{portfolio}"
        if skipped:
            console.print(f"[dim]Skipping {skipped} positions held > {lookback_days} days[/dim]")
        if not symbol_list:
            console.print(f"[yellow]All positions in '{portfolio}' are held > {lookback_days} days — nothing to scan.[/yellow]")
            return
    elif use_watchlist:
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
        from src.storage.profile import UserProfile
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
    elif mode == "swing":
        strategy = "Swing (7-15d)"
    elif mode == "long":
        strategy = "Long (20-30d)"
    else:
        strategy = "BTST (1-5d)"
    
    # Determine if we're using multiple indices for display
    index_count = 0
    if indices:
        index_count = len([i.strip() for i in indices.split(",")])
    elif not index and not symbols and not file:
        # Using profile default_indices
        from src.storage.profile import UserProfile
        profile = UserProfile()
        default_indices = profile.get("default_indices", ["nifty50", "niftybank"])
        index_count = len(default_indices)
    
    if index_count > 1:
        console.print(f"[blue]{source_label} | {strategy} | {len(symbol_list)} stocks (deduplicated)[/blue]\n")
    else:
        console.print(f"[blue]{source_label} | {strategy} | {len(symbol_list)} stocks[/blue]\n")
    
    screener = BTSTScreener(holding_days=holding_days or config.DEFAULT_HOLDING_PERIOD, mode=mode)

    # Get market regime for display
    regime = screener.get_market_regime()

    # Get upcoming events
    events_calendar = EventsCalendar()
    upcoming_events = events_calendar.get_upcoming_events(config.EVENTS_LOOKAHEAD_DAYS)

    # Display market regime header with events
    _print_regime_header(regime, min_confidence, upcoming_events)

    # ── Sideways block — momentum signals fail in range-bound markets ─────────
    if regime.get("regime") == "sideways":
        console.print(
            "\n[yellow]Market is sideways — no signals generated.[/yellow]\n"
            "[dim]Nifty is range-bound (price between EMA50 & EMA200 or ADX < 25).\n"
            "Momentum signals in sideways markets have 27-33% win rate — worse than random.\n"
            "Wait for a confirmed trend before scanning.[/dim]\n"
        )
        return

    # ── Fetch all data in parallel, then score sequentially ──────────────────
    from concurrent.futures import ThreadPoolExecutor, as_completed

    fetcher = StockDataFetcher()

    # Normalise symbols to .NS suffix for bulk fetch
    ns_map = {
        s: (s if s.endswith((".NS", ".BO")) or s.startswith("^") else f"{s}.NS")
        for s in symbol_list
    }
    ns_symbols = list(ns_map.values())

    # 1. Bulk OHLCV — one HTTP call for all symbols
    if fresh:
        fetcher.cache = {}
    # Long mode needs 1y data for SMA200 (200+ candles)
    bulk_period = "1y" if mode == "long" else "3mo"
    bulk_history = fetcher.fetch_ohlcv_bulk(ns_symbols, period=bulk_period)

    # 2. Parallel: stock info + earnings + delivery per symbol
    client = screener.client
    delivery_fetcher = screener.delivery_fetcher

    def _fetch_meta(sym):
        stock = client.fetch_stock(sym)
        earnings = client.fetch_earnings_date(sym)
        delivery = delivery_fetcher.get_delivery_percent(sym)
        fundamentals = None
        if mode == "long":
            from src.analysis.fundamentals_fetcher import fetch_fundamentals
            fundamentals = fetch_fundamentals(sym)
        return sym, stock, earnings, delivery, fundamentals

    metadata = {}
    with ThreadPoolExecutor(max_workers=10) as executor:
        futures = {executor.submit(_fetch_meta, sym): sym for sym in ns_symbols}
        for future in as_completed(futures):
            try:
                sym, stock, earnings, delivery, fundamentals = future.result()
                metadata[sym] = (stock, earnings, delivery, fundamentals)
            except Exception:
                pass

    # 3. Score each symbol sequentially (CPU-bound, no IO)
    signals = []
    for orig_sym, ns_sym in ns_map.items():
        history = bulk_history.get(ns_sym)
        meta = metadata.get(ns_sym)
        if not meta or history is None or history.empty:
            continue
        stock, earnings_date, delivery_pct, fundamentals_result = meta
        if not stock:
            continue
        sym_days = symbol_days.get(orig_sym, holding_days or config.DEFAULT_HOLDING_PERIOD)
        signal = screener.calculate_signal_from_df(
            symbol=ns_sym,
            df=history,
            holding_days=sym_days,
            stock=stock,
            exact_days=exact_days,
            delivery_pct=delivery_pct,
            earnings_date=earnings_date,
            fundamentals_result=fundamentals_result,
            _delivery_prefetched=True,
            _earnings_prefetched=True,
            _fundamentals_prefetched=True,
        )
        if signal:
            signals.append(signal)

    # Rank by percentile within scanned universe, use as sort key.
    # A 1-pt raw score change rarely shifts percentile rank in a 60+ stock universe,
    # making repeated scan runs produce stable ordering.
    if signals:
        scores = pd.Series([s.confidence for s in signals])
        pct_ranks = scores.rank(pct=True, method="average")
        for sig, rank in zip(signals, pct_ranks):
            sig._pct_rank = rank
    signals.sort(key=lambda x: getattr(x, "_pct_rank", x.confidence), reverse=True)

    # Calculate effective threshold
    effective_threshold = min_confidence + regime.get("confidence_adjustment", 0)

    # Filter by effective confidence threshold (raw score, not percentile)
    buy_signals = [s for s in signals if s.signal_type == "BUY" and s.confidence >= effective_threshold]

    # Signal persistence — only surface stocks confirmed across consecutive scans
    if not portfolio:
        from src.helpers.scan_persistence import load_last_scan, save_scan_results

        def _clean(sym: str) -> str:
            return sym.replace(".NS", "").replace(".BO", "")

        current_buy_symbols = [_clean(s.symbol) for s in buy_signals]
        prior_symbols, prior_ts = load_last_scan(source_label)

        # Save current results as new baseline BEFORE filtering
        save_scan_results(source_label, current_buy_symbols)

        if prior_symbols:
            confirmed = [s for s in buy_signals if _clean(s.symbol) in prior_symbols]
            new_signals = [s for s in buy_signals if _clean(s.symbol) not in prior_symbols]
            buy_signals = confirmed
            if new_signals:
                new_syms = ", ".join(_clean(s.symbol) for s in new_signals)
                console.print(f"[dim]New (unconfirmed — not in prior scan): {new_syms}[/dim]")
        else:
            if buy_signals:
                console.print(f"[dim]No prior scan baseline — showing all signals. Run again to confirm.[/dim]")

    if buy_signals:
        buy_signals = buy_signals[:top_n]

        if portfolio:
            # Split signals into ADD MORE (winners) vs averaging (losers)
            add_more_signals = []
            avg_signals = []
            for sig in buy_signals:
                pos = portfolio_map.get(sig.symbol)
                if pos and sig.current_price > pos.entry_price:
                    add_more_signals.append((sig, pos))
                else:
                    avg_signals.append(sig)

            if add_more_signals:
                console.print(f"\n[green bold]ADD MORE opportunities ({len(add_more_signals)})[/green bold]")
                console.print("[dim]These holdings are already UP from your entry and showing fresh momentum[/dim]\n")
                _display_add_more_table(add_more_signals)
            else:
                console.print("\n[dim]No ADD MORE signals — none of your winning positions are showing fresh momentum right now.[/dim]")

            losing_count = len([p for p in portfolio_map.values() if p.current_price < p.entry_price])
            if losing_count:
                console.print(f"\n[dim]{losing_count} position(s) in loss — run [bold]btst avg-candidates --portfolio {portfolio}[/bold] for averaging advice.[/dim]")

        else:
            console.print(f"\n[green]Found {len(buy_signals)} BUY signal(s) (showing top {min(top_n, len(buy_signals))})[/green]")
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
        if portfolio:
            console.print("\n[dim]No ADD MORE signals — none of your holdings are showing fresh buy momentum right now.[/dim]")
            losing_count = len([p for p in portfolio_map.values() if p.current_price < p.entry_price])
            if losing_count:
                console.print(f"[dim]{losing_count} position(s) in loss — run [bold]btst avg-candidates --portfolio {portfolio}[/bold] for averaging advice.[/dim]")
        else:
            is_bear_market = regime.get("regime") == "bear"
            top_signals = sorted(signals, key=lambda x: getattr(x, "_pct_rank", x.confidence), reverse=True)[:top_n]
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
@click.option('--mode', '-m', default='btst', type=click.Choice(['btst', 'swing', 'long']), help='Mode: btst (1-5d), swing (7-15d), long (20-30d)')
@click.option('--debug-rsi', is_flag=True, help='Show RSI calculation debug info')
@click.option('--fresh', is_flag=True, help='Force fresh data fetch — bypasses cache')
@click.option('--exact-days', 'exact_days', is_flag=True, help='Use exactly the specified holding days (disables smart-days)')
@click.option('--portfolio', '-p', default=None, help='Show portfolio context for this symbol (bought date, days held)')
def analyze(symbol: str, holding_days: int, mode: str, debug_rsi: bool, fresh: bool, exact_days: bool, portfolio: str):
    """Deep analysis of a single stock.

    Examples:
      python main.py analyze RELIANCE
      python main.py analyze TCS.NS -d 10
      python main.py analyze TMCV --debug-rsi
      python main.py analyze ASIANPAINT --portfolio divyashree-zerodha
    """
    from src.data import StockDataFetcher, check_data_freshness

    utils.print_banner()

    symbol = utils.validate_symbol(symbol)
    days_explicitly_set = holding_days is not None
    holding_days = max(1, min(holding_days or config.DEFAULT_HOLDING_PERIOD, 30))

    # Show portfolio context if --portfolio provided
    if portfolio:
        from datetime import date as date_type
        from src.trading.position_tracker import PositionTracker
        from src.storage.profile import UserProfile
        tracker = PositionTracker(portfolio=portfolio)
        pos = tracker.get_position_by_symbol(symbol)
        if pos:
            days_held = (date_type.today() - pos.entry_date).days if pos.entry_date else 0
            avg_label = f"  · averaged {pos.avg_count}×" if pos.avg_count > 0 else ""
            console.print(f"[dim]Portfolio '{portfolio}': bought {pos.entry_date} ({days_held}d ago) @ ₹{pos.entry_price:.2f} · {pos.shares} shares{avg_label}[/dim]")
            if not days_explicitly_set and pos.entry_date:
                default_hd = UserProfile().get("default_holding_days", config.DEFAULT_HOLDING_PERIOD)
                holding_days = max(1, min(default_hd - days_held, 30))
                console.print(f"[dim]Holding days auto-derived: {holding_days}d remaining of {default_hd}d window[/dim]")
            console.print()
        else:
            console.print(f"[dim]{symbol.replace('.NS','')} not found in '{portfolio}' portfolio[/dim]\n")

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
    
    screener = BTSTScreener(holding_days=holding_days, mode=mode)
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
    from rich.table import Table
    from rich import box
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
        
        if mode == "swing":
            v_max, m_max, t_max, p_max = config.SWING_VOLUME_WEIGHT, config.SWING_MOMENTUM_WEIGHT, config.SWING_TECHNICAL_WEIGHT, config.SWING_PATTERN_WEIGHT
        elif mode == "long":
            v_max, m_max, t_max, p_max = config.LONG_VOLUME_WEIGHT, config.LONG_MOMENTUM_WEIGHT, config.LONG_TECHNICAL_WEIGHT, config.LONG_FUNDAMENTALS_WEIGHT
        else:
            v_max, m_max, t_max, p_max = config.VOLUME_WEIGHT, config.MOMENTUM_WEIGHT, config.TECHNICAL_WEIGHT, config.PATTERN_WEIGHT
        score_table.add_row("Volume Score", f"{signal.volume_score}/{v_max}")
        score_table.add_row("Momentum Score", f"{signal.momentum_score}/{m_max}")
        score_table.add_row("Technical Score", f"{signal.technical_score}/{t_max}")
        if mode == "long":
            fund_score = signal.fundamentals_score if signal.fundamentals_score is not None else 0
            score_table.add_row("Fundamentals Score", f"{fund_score}/{p_max}")
        else:
            score_table.add_row("Pattern Score", f"{signal.pattern_score}/{p_max}")
        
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

    # ── Fundamentals ──────────────────────────────────────────────
    from src.analysis.fundamentals_fetcher import fetch_fundamentals
    fund = fetch_fundamentals(symbol)
    console.print(f"\n[bold]Fundamentals[/bold] [dim](source: {fund.source})[/dim]")
    if fund.score is None:
        console.print("  [dim]Unavailable[/dim]")
    else:
        fund_table = Table(box=box.SIMPLE, show_header=True, header_style="dim")
        fund_table.add_column("Metric")
        fund_table.add_column("Value", justify="right")
        fund_table.add_column("", justify="center")  # ✓/✗

        labels = ["PE", "D/E", "Rev Growth", "Profit Margin", "ROE"]
        raw = fund.metrics
        values = [
            f"{raw.get('pe'):.1f}" if raw.get("pe") is not None else "—",
            f"{raw.get('de'):.2f}" if raw.get("de") is not None else "—",
            f"{raw.get('rev_growth'):+.1f}%" if raw.get("rev_growth") is not None else "—",
            f"{raw.get('profit_margin'):.1f}%" if raw.get("profit_margin") is not None else "—",
            f"{raw.get('roe'):.1f}%" if raw.get("roe") is not None else "—",
        ]
        detail_tokens = fund.detail.split()
        for i, label in enumerate(labels):
            tok = detail_tokens[i] if i < len(detail_tokens) else ""
            passed = tok.endswith("✓")
            check_str = "[green]✓[/green]" if passed else "[red]✗[/red]"
            fund_table.add_row(label, values[i], check_str)

        console.print(fund_table)
        score_color = "green" if fund.score >= 4 else "yellow" if fund.score >= 2 else "red"
        console.print(f"  Score: [{score_color}]{fund.score}/5[/{score_color}]")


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
        
        from rich.table import Table
        from rich import box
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
    
    from rich.table import Table
    from rich import box
    table = Table(title=f"{index_name.upper()} Stocks ({len(symbols)} total)", box=box.ROUNDED)
    table.add_column("#", style="cyan", justify="right")
    table.add_column("Symbol", style="green")
    
    for i, symbol in enumerate(symbols, 1):
        table.add_row(str(i), symbol)
    
    console.print(table)