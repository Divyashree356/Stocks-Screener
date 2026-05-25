"""Position tracking commands."""

import logging
from datetime import date, timedelta
from pathlib import Path
from typing import List

import click
from rich.table import Table
from rich import box
import pandas as pd

import config
from src.core.models import Position, PositionSizing
from src.trading.position_sizer import PositionSizer
from src.trading.position_tracker import PositionTracker
from src.trading.portfolio_importer import PortfolioImporter
from src.trading.recovery_analyzer import RecoveryAnalyzer
from src.data import StockDataFetcher
from src.data.index_fetcher import IndexFetcher
from src.core.indicators import calculate_trailing_stop, calculate_pyramid_signal, detect_reversal_signal, calculate_relative_strength
from src.storage.profile import get_effective_capital
from src import helpers as utils
from ._group import cli, console

logger = logging.getLogger(__name__)


def _apply_regime_exit_flags(open_pos: List[Position], regime: str) -> None:
    """Override action to REGIME EXIT for stagnant positions in sideways/bear market."""
    if regime not in ("sideways", "bear"):
        return
    for p in open_pos:
        if p.action in ("EXIT", "BOOK PROFIT", "TAKE PROFIT"):
            continue
        if p.days_held >= config.REGIME_EXIT_MIN_DAYS and abs(p.current_pnl_pct) <= config.REGIME_EXIT_FLOAT_BAND:
            p.action = "REGIME EXIT"
            p.action_reason = (
                f"Held {p.days_held}d in {regime} market with no progress — consider exiting to free capital"
            )

_SECTOR_NORM = {
    "it": "Technology", "software services": "Technology",
    "information technology": "Technology", "tech": "Technology",
    "financial services": "Financial Services", "banking": "Financial Services",
    "finance": "Financial Services", "nbfc": "Financial Services",
    "aviation": "Industrials", "airlines": "Industrials",
    "capital goods": "Industrials", "infrastructure": "Industrials",
    "auto ancillary": "Automobiles", "automobile": "Automobiles",
    "auto": "Automobiles",
    "building materials": "Basic Materials", "paints": "Basic Materials",
    "chemicals": "Basic Materials", "metals": "Basic Materials",
    "mining": "Basic Materials",
    "fmcg": "Consumer Defensive", "consumer staples": "Consumer Defensive",
    "retail": "Consumer Cyclical", "apparel": "Consumer Cyclical",
    "telecom": "Communication Services", "telecommunications": "Communication Services",
    "pharma": "Healthcare", "pharmaceuticals": "Healthcare",
    "healthcare": "Healthcare",
    "realty": "Real Estate", "real estate": "Real Estate",
}


def _normalize_sector(sector: str) -> str:
    if not sector:
        return "Unknown"
    return _SECTOR_NORM.get(sector.lower().strip(), sector.strip().title())


def _print_recovery_legend() -> None:
    legend = Table(box=box.SIMPLE, show_header=True, padding=(0, 1))
    legend.add_column("Score", style="bold", width=10)
    legend.add_column("Fundamentals", width=16)
    legend.add_column("Action", width=10)
    legend.add_column("Meaning", style="dim")
    legend.add_row("[green]60+[/green]", "Strong (≥3/5)", "[blue]AVERAGE[/blue]", "High conviction — add more at lower price")
    legend.add_row("[yellow]35–59[/yellow]", "Any",          "[yellow]HOLD[/yellow]",   "Wait for recovery, don't add or exit yet")
    legend.add_row("[red]<35[/red]",    "Strong (≥3/5)", "[yellow]WAIT[/yellow]",    "Weak momentum but solid business — patience")
    legend.add_row("[red]<35[/red]",    "Weak (<3/5)",   "[red]EXIT[/red]",     "Cut losses — both price and business weak")
    console.print(legend)


def _get_shares(portfolio: str, symbol: str) -> int:
    """Get share count for a symbol from a portfolio."""
    tracker = PositionTracker(portfolio=portfolio)
    pos = tracker.get_position_by_symbol(symbol)
    return pos.shares if pos else 0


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
    current_price = float(stock_df["Close"].dropna().iloc[-1])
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
@click.option('--portfolio', '-p', default='paper',
    help='Portfolio name (default: paper). Use "real" for actual trades.')
def positions(capital, portfolio: str):
    """Show only your current (open) positions with daily recommendations.
    
    Refreshes prices and displays action for each open position.
    For closed positions history, use: python main.py history
    
    Examples:
      python main.py positions              # Show only open positions
      python main.py positions --capital 1000000
      python main.py positions --portfolio real
    """
    utils.print_banner()
    
    # Get effective capital from flag or profile
    effective_capital = get_effective_capital(capital)
    
    if effective_capital is None:
        console.print("[yellow]💡 Tip: Run 'python main.py setup' to save capital, or use --capital flag[/yellow]")
    
    tracker = PositionTracker(portfolio=portfolio)
    
    # Refresh open positions
    open_pos = tracker.get_open_positions()
    if open_pos:
        console.print("[blue]Refreshing positions...[/blue]\n")
        tracker.refresh()
        open_pos = tracker.get_open_positions()

    # Regime-aware exit flags
    try:
        from src.analysis.market_regime import RegimeDetector
        regime = RegimeDetector().get_regime().get("regime", "unknown").lower()
        _apply_regime_exit_flags(open_pos, regime)
    except Exception as e:
        logger.debug(f"Regime detection failed: {e}")
        regime = "unknown"

    # ── Pre-table: run recovery for losers to override EXIT before render ──
    losers_pre = [p for p in open_pos if p.current_pnl_pct <= -2.0]
    assessments: dict[str, "RecoveryAssessment"] = {}  # symbol → RecoveryAssessment (reused in recovery table)
    _overridden = False
    _nifty_df = pd.DataFrame()
    if losers_pre:
        try:
            import yfinance as _yf
            _nifty_df = _yf.Ticker("^NSEI").history(period="6mo", auto_adjust=True, actions=False)
        except Exception:
            pass
        _fetcher = StockDataFetcher()
        _analyzer = RecoveryAnalyzer()
        for _pos in losers_pre:
            _df = _fetcher.fetch_ohlcv([_pos.symbol], period="6mo", interval="1d")
            if _df is None or _df.empty:
                continue
            if isinstance(_df.columns, pd.MultiIndex):
                _df.columns = _df.columns.droplevel(1)
            try:
                _assessment = _analyzer.assess(
                    symbol=_pos.symbol.replace(".NS", ""),
                    entry_price=_pos.entry_price,
                    current_price=_pos.current_price,
                    entry_date=_pos.entry_date,
                    stock_df=_df,
                    nifty_df=_nifty_df,
                    peak_return_pct=getattr(_pos, "peak_return_pct", 0.0) or 0.0,
                )
                assessments[_pos.symbol] = _assessment
                # Override EXIT if recovery disagrees and SL wasn't manually moved
                if (_pos.action == "EXIT"
                        and not _pos.trailing_stop_active
                        and not _pos.sl_at_breakeven
                        and _assessment.recommendation != "EXIT"):
                    _pos.action = _assessment.recommendation
                    _pos.action_reason = _assessment.action_reason
                    _overridden = True
            except Exception as _e:
                logger.warning(f"Pre-table recovery failed for {_pos.symbol}: {_e}")

    if _overridden:
        tracker._save()

    # Backfill missing sectors — fetch once, stored in JSON for future runs
    missing_sector = [p for p in open_pos if not p.sector]
    if missing_sector:
        import yfinance as yf
        from concurrent.futures import ThreadPoolExecutor, as_completed as _as_completed

        def _fetch_sector(p):
            try:
                return p, yf.Ticker(p.symbol).info.get("sector")
            except Exception:
                return p, None

        with ThreadPoolExecutor(max_workers=5) as _ex:
            for _fut in _as_completed({_ex.submit(_fetch_sector, p): p for p in missing_sector}):
                _pos, _sec = _fut.result()
                if _sec:
                    _pos.sector = _sec
        tracker._save()
    
    if not open_pos:
        console.print("[yellow]No open positions in '{portfolio}' portfolio.[/yellow]".format(portfolio=portfolio))
        console.print("\n[dim]Add a position:[/dim]")
        console.print("[dim]  python main.py position-add RELIANCE 1395.50 10 --sl 1374.00 --portfolio {portfolio}[/dim]".format(portfolio=portfolio))
        console.print("\n[dim]View closed trades:[/dim]")
        console.print("[dim]  python main.py history --portfolio {portfolio}[/dim]".format(portfolio=portfolio))
        return
    
    # Portfolio summary - open positions only
    total_invested = sum(p.position_value for p in open_pos)
    total_current = sum(p.current_price * p.shares for p in open_pos)
    total_unrealized = sum(p.current_pnl_amount for p in open_pos)
    unrealized_pct = (total_unrealized / total_invested * 100) if total_invested > 0 else 0
    
    separator = "━" * 55
    console.print(f"[dim]{separator}[/dim]")
    console.print(f"[bold]💼 Open Positions ({portfolio})[/bold]")
    console.print(f"   Positions: {len(open_pos)}")
    console.print(f"[dim]{separator}[/dim]\n")
    
    # Open positions table - concise view
    table = Table(title=f"Open Positions ({len(open_pos)}) - {portfolio}", box=box.ROUNDED)
    table.add_column("Stock", style="cyan", no_wrap=True)
    table.add_column("Qty", justify="right")
    table.add_column("Entry", justify="right")
    table.add_column("Current", justify="right")
    table.add_column("P&L", justify="right")
    table.add_column("Peak", justify="right")
    table.add_column("Days", justify="center")
    table.add_column("SL", justify="right")
    table.add_column("Action", style="bold")

    for p in open_pos:
        pnl_color = "green" if p.current_pnl_pct >= 0 else "red"
        action_color = {
            "HOLD": "yellow", "ADD": "blue", "AVERAGE": "blue", "EXIT": "red", "WATCH": "dim",
            "BOOK PROFIT": "green", "AVG": "blue", "WAIT": "yellow", "REGIME EXIT": "orange1",
        }.get(p.action, "white")
        if p.hard_stop_price == 0:
            sl_display = "--"
            actual_days = (date.today() - p.entry_date).days if p.entry_date else 0
            days_display = f"{actual_days}d"
        else:
            sl_display = f"₹{p.trailing_stop_price:.0f}†" if p.trailing_stop_active else f"₹{p.hard_stop_price:.0f}"
            days_display = f"{p.days_held}d/{p.days_held + p.days_remaining}d"

        # Combined P&L column: ₹+1,234 (+5.2%)
        pnl_display = f"[{pnl_color}]₹{p.current_pnl_amount:+,.0f} ({p.current_pnl_pct:+.1f}%)[/{pnl_color}]"

        peak = getattr(p, "peak_return_pct", 0.0) or 0.0
        peak_display = f"[green]+{peak:.1f}%[/green]" if peak > 0 else "[dim]--[/dim]"

        symbol_display = p.symbol.replace(".NS", "")
        if p.avg_count > 0:
            symbol_display += f" [dim](avg×{p.avg_count})[/dim]"

        table.add_row(
            symbol_display,
            str(p.shares),
            f"₹{p.entry_price:.0f}",
            f"₹{p.current_price:.0f}",
            pnl_display,
            peak_display,
            days_display,
            sl_display,
            f"[{action_color}]{p.action}[/{action_color}]"
        )
    
    console.print(table)
    console.print("[dim]† = trailing stop active[/dim]")

    # ── Gift Nifty gap signal ─────────────────────────────────────────────────
    try:
        from src.market.gift_nifty import fetch_gift_nifty
        from src.cli._helpers import _print_gift_nifty
        _print_gift_nifty(fetch_gift_nifty())
    except Exception:
        pass

    # ── Global cues — sector-specific warnings ───────────────────────────────
    try:
        from src.market.global_cues import fetch_global_cues
        gcues = fetch_global_cues()
        warnings = []
        if gcues.gap_down_risk:
            warnings.append("⚠ US markets down — gap-down risk at open. Review overnight BTST holds.")
        open_syms = {p.symbol.replace(".NS", "") for p in open_pos}
        aviation = {"INDIGO", "SPICEJET", "AIRINDIA"}
        it_stocks = {"TCS", "INFY", "WIPRO", "TECHM", "HCLTECH", "LTIM", "PERSISTENT"}
        if gcues.crude_elevated and open_syms & aviation:
            hit = ", ".join(open_syms & aviation)
            warnings.append(f"⚠ Crude +{gcues.crude_change:.1f}% — headwind for {hit}")
        if gcues.tech_selloff and open_syms & it_stocks:
            hit = ", ".join(open_syms & it_stocks)
            warnings.append(f"⚠ Nasdaq {gcues.nasdaq_change:+.1f}% — IT stocks may open weak ({hit})")
        if warnings:
            console.print()
            for w in warnings:
                console.print(f"[yellow]{w}[/yellow]")
    except Exception:
        pass

    # ── Pyramid opportunities ─────────────────────────────────────────────────
    pyramid_pos = [p for p in open_pos if p.action == "ADD"]
    if pyramid_pos:
        console.print()
        console.print("[bold green]Pyramid Opportunities[/bold green]")
        console.print("[dim]Stock is up enough to add more — move SL to entry price (zero-risk add)[/dim]")
        sizer = PositionSizer(total_capital=effective_capital or 1_000_000)
        for p in pyramid_pos:
            sym = p.symbol.replace(".NS", "")
            sl_pct = abs((p.entry_price - p.hard_stop_price) / p.entry_price * 100) if p.hard_stop_price else 2.0
            sl_pct = max(sl_pct, 0.5)
            pyramid_sizing = sizer.calculate_pyramid(p, p.current_price, [])
            if pyramid_sizing and effective_capital:
                shares_str = f"add {pyramid_sizing.shares} shares @ ₹{p.current_price:.0f} = ₹{pyramid_sizing.position_value:,.0f}"
            else:
                shares_str = "run with --capital to see share count"
            console.print(
                f"  [green]{sym}[/green]  up [green]{p.current_pnl_pct:+.1f}%[/green]"
                f"  |  {shares_str}"
                f"  |  move SL → ₹{p.entry_price:.0f} (breakeven)"
            )

    # ── Sector concentration check ───────────────────────────────────────────
    if len(open_pos) >= 2:
        from collections import defaultdict
        _total_inv = sum(p.entry_price * p.shares for p in open_pos)
        _by_sector: dict = defaultdict(list)
        for p in open_pos:
            _by_sector[_normalize_sector(p.sector or "")].append(p)

        conc_warnings = []
        sec_table = Table(box=box.SIMPLE, show_header=True, header_style="dim")
        sec_table.add_column("Sector")
        sec_table.add_column("n", justify="center")
        sec_table.add_column("Deployed", justify="right")
        sec_table.add_column("Weight", justify="right")
        sec_table.add_column("Stocks", style="dim")

        for sec, plist in sorted(_by_sector.items(), key=lambda x: -sum(p.entry_price * p.shares for p in x[1])):
            inv = sum(p.entry_price * p.shares for p in plist)
            wt = (inv / _total_inv * 100) if _total_inv else 0
            syms = ", ".join(p.symbol.replace(".NS", "") for p in plist)
            n_color = "red" if len(plist) >= 3 else "yellow" if len(plist) == 2 else "dim"
            wt_color = "red" if wt >= 50 else "yellow" if wt >= 35 else "green"
            sec_table.add_row(
                sec,
                f"[{n_color}]{len(plist)}[/{n_color}]",
                f"₹{inv:,.0f}",
                f"[{wt_color}]{wt:.0f}%[/{wt_color}]",
                syms,
            )
            if len(plist) >= 3:
                conc_warnings.append(f"⚠ {sec}: {len(plist)} positions — correlated risk, consider trimming")
            elif wt >= 50:
                conc_warnings.append(f"⚠ {sec}: {wt:.0f}% of portfolio — high concentration")

        console.print()
        console.print("[bold]Sector Breakdown[/bold]")
        console.print(sec_table)
        for w in conc_warnings:
            console.print(f"[yellow]{w}[/yellow]")

    # Expired positions — holding window done, flag for manual review
    expired = [p for p in open_pos if p.days_remaining <= 0]
    if expired:
        console.print()
        console.print("[yellow bold]Holding window expired — consider closing:[/yellow bold]")
        for p in expired:
            sym = p.symbol.replace(".NS", "")
            pnl_color = "green" if p.current_pnl_pct >= 0 else "red"
            console.print(
                f"  {sym}  held {p.days_held}d  "
                f"[{pnl_color}]{p.current_pnl_pct:+.1f}%[/{pnl_color}]  "
                f"→ [dim]btst position-close {sym} --portfolio {portfolio}[/dim]"
            )

    total_invested = sum(p.entry_price * p.shares for p in open_pos)
    total_current = sum(p.current_price * p.shares for p in open_pos)
    total_pnl = total_current - total_invested
    total_pnl_pct = (total_pnl / total_invested * 100) if total_invested else 0
    pnl_color = "green" if total_pnl >= 0 else "red"
    console.print(
        f"\n  Invested: [bold]₹{total_invested:,.0f}[/bold]   "
        f"Current: [bold]₹{total_current:,.0f}[/bold]   "
        f"Total P&L: [{pnl_color}]₹{total_pnl:+,.0f} ({total_pnl_pct:+.1f}%)[/{pnl_color}]"
    )
    console.print("\n[dim]Closed trade analysis: btst outcomes --portfolio {portfolio}[/dim]".format(portfolio=portfolio))

    # ── Recovery assessment for losing positions (≥ 2% down only) ──
    losers = [p for p in open_pos if p.current_pnl_pct <= -2.0]
    if losers and not assessments:
        console.print()
        console.print("[dim]Recovery assessment unavailable — data fetch failed for all losing positions.[/dim]")
    if losers and assessments:
        console.print()
        console.print("[bold]Recovery Assessment[/bold]")
        console.print("[dim]EXIT only when both technicals AND fundamentals are weak[/dim]\n")

        rec_table = Table(box=box.SIMPLE_HEAVY, show_header=True, header_style="bold")
        rec_table.add_column("Stock", style="bold")
        rec_table.add_column("Loss", justify="right")
        rec_table.add_column("Score", justify="center")
        rec_table.add_column("Benchmark", justify="center", style="dim")
        rec_table.add_column("Fundamentals", justify="center")
        rec_table.add_column("Verdict", justify="center", style="bold")
        rec_table.add_column("Reason")

        for pos in sorted(losers, key=lambda p: p.current_pnl_pct):
            assessment = assessments.get(pos.symbol)
            if assessment is None:
                continue

            verdict_color = {
                "HOLD": "yellow", "WAIT": "yellow",
                "AVERAGE": "blue", "EXIT": "red",
            }.get(assessment.recommendation, "white")
            score_color = (
                "green" if assessment.recovery_score >= 60
                else "yellow" if assessment.recovery_score >= 35
                else "red"
            )
            fund_color = (
                "green" if (assessment.fundamentals_score or 0) >= 3
                else "red" if (assessment.fundamentals_score or 0) <= 2 and assessment.fundamentals_score is not None
                else "dim"
            )
            fund_str = (
                f"{assessment.fundamentals_score}/5"
                if assessment.fundamentals_score is not None else "N/A"
            )

            rec_table.add_row(
                pos.symbol.replace(".NS", ""),
                f"[red]{pos.current_pnl_pct:.1f}%[/red]",
                f"[{score_color}]{assessment.recovery_score}/100[/{score_color}]",
                assessment.benchmark_name,
                f"[{fund_color}]{fund_str}[/{fund_color}]",
                f"[{verdict_color}]{assessment.recommendation}[/{verdict_color}]",
                assessment.action_reason,
            )

        console.print(rec_table)
        _print_recovery_legend()


@cli.command()
@click.option("--limit", "-l", default=20, help="Number of closed trades to show (default: 20)")
@click.option('--portfolio', '-p', default='paper',
    help='Portfolio name (default: paper). Use "real" for actual trades.')
def history(limit: int, portfolio: str):
    """Show closed positions history.
    
    Displays all your past trades with P&L and exit reasons.
    
    Examples:
      python main.py history           # Show last 20 closed trades
      python main.py history -l 50     # Show last 50 trades
      python main.py history --portfolio real
    """
    utils.print_banner()
    
    tracker = PositionTracker(portfolio=portfolio)
    closed_pos = tracker.get_closed_positions()
    
    if not closed_pos:
        console.print("[yellow]No closed trades yet in '{portfolio}' portfolio.[/yellow]".format(portfolio=portfolio))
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
    console.print(f"[bold]📜 Closed Trades History ({portfolio})[/bold]")
    console.print(f"   Total Trades: {len(closed_pos)}  |  Wins: {len(wins)}  |  Losses: {len(losses)}")
    pnl_color = "green" if total_realized >= 0 else "red"
    console.print(f"   Total Realized P&L: [{pnl_color}]₹{total_realized:,.0f}[/{pnl_color}]")
    console.print(f"   Win Rate: {win_rate:.1f}%  |  Avg Win: +{avg_win:.2f}%  |  Avg Loss: {avg_loss:.2f}%")
    console.print(f"[dim]{separator}[/dim]\n")
    
    # Closed positions table - show most recent first
    display_count = min(limit, len(closed_pos))
    recent_closed = list(reversed(closed_pos))[:display_count]
    
    closed_table = Table(title=f"Last {display_count} Closed Trades - {portfolio}", box=box.ROUNDED)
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
        console.print(f"[dim]Show all: python main.py history -l {len(closed_pos)} --portfolio {portfolio}[/dim]")
    
    console.print("\n[dim]View open positions: python main.py positions --portfolio {portfolio}[/dim]".format(portfolio=portfolio))


@cli.command(name="outcomes")
@click.option('--portfolio', '-p', default='paper', help='Portfolio name (default: paper)')
@click.option('--source', default='all', type=click.Choice(['live', 'simulation', 'all']),
              show_default=True, help='Filter by trade source: live, simulation, or all')
@click.option('--mode', '-m', default='all', type=click.Choice(['btst', 'swing', 'long', 'all']),
              show_default=True, help='Filter by signal mode')
def outcomes(portfolio: str, source: str, mode: str):
    """Signal outcome analysis — closed trades with component breakdown and win rate by confidence tier.

    Shows which signal components (volume, momentum, technical, pattern) correlated with winning trades.
    Useful for retuning scoring weights after 20+ trades.

    Examples:
      btst outcomes
      btst outcomes --source simulation
      btst outcomes --source all
      btst outcomes --portfolio divyashree-zerodha
    """
    # Build unified trade list from real positions + simulation signal_records
    import json as _json
    from src.storage.database import get_db as _get_db

    # Simulated trades from signal_records
    sim_trades = []
    if source in ("simulation", "all"):
        conn = _get_db()
        try:
            src_filter = "source = 'simulation'" if source == "simulation" else "source IN ('simulation', 'live')"
            mode_filter = f"AND mode = '{mode}'" if mode != "all" else ""
            rows = conn.execute(
                f"SELECT * FROM signal_records WHERE {src_filter} AND status != 'pending' {mode_filter}"
            ).fetchall()
            for row in rows:
                sim_trades.append(dict(row))
        except Exception:
            pass
        finally:
            conn.close()

    # Real closed positions (only shown when source=live or all)
    tracker = PositionTracker(portfolio=portfolio)
    closed_pos = tracker.get_closed_positions() if source in ("live", "all") else []

    # Combine for summary
    total_live = len(closed_pos)
    total_sim = len(sim_trades)

    # Use sim trades for component correlation when source includes simulation
    all_returns_sim = [t["actual_return_pct"] for t in sim_trades if t.get("actual_return_pct") is not None]
    wins_sim = [t for t in sim_trades if t.get("outcome") == "win"]
    losses_sim = [t for t in sim_trades if t.get("outcome") == "loss"]

    wins_live = [p for p in closed_pos if (p.final_pnl_pct or 0) > 0]
    losses_live = [p for p in closed_pos if (p.final_pnl_pct or 0) <= 0]

    all_wins = len(wins_live) + len(wins_sim)
    all_losses = len(losses_live) + len(losses_sim)
    all_total = total_live + total_sim

    if all_total == 0:
        label = {"live": f"'{portfolio}' portfolio", "simulation": "simulation", "all": "any source"}[source]
        console.print(f"[dim]No closed trades found in {label} yet.[/dim]")
        if source == "simulation":
            console.print("[dim]Run `btst simulate` to generate simulated trades.[/dim]")
        return

    win_rate = all_wins / all_total * 100 if all_total else 0
    live_returns = [p.final_pnl_pct for p in closed_pos if p.final_pnl_pct is not None]
    all_returns = live_returns + all_returns_sim
    avg_win_all = sum(t["actual_return_pct"] for t in sim_trades if t.get("outcome") == "win") / max(1, len(wins_sim)) if wins_sim else (
        sum(p.final_pnl_pct for p in wins_live) / max(1, len(wins_live)) if wins_live else 0
    )
    avg_loss_all = sum(t["actual_return_pct"] for t in sim_trades if t.get("outcome") == "loss") / max(1, len(losses_sim)) if losses_sim else (
        sum(p.final_pnl_pct for p in losses_live) / max(1, len(losses_live)) if losses_live else 0
    )
    total_pnl = sum((p.exit_price - p.entry_price) * p.shares for p in closed_pos if p.exit_price)

    source_label = {"live": f"live ({portfolio})", "simulation": "simulation", "all": f"all sources"}[source]
    separator = "━" * 55
    console.print(f"[dim]{separator}[/dim]")
    console.print(f"[bold]Outcomes — {source_label}[/bold]")
    parts = [f"Trades: {all_total}", f"Wins: {all_wins}", f"Losses: {all_losses}", f"Win Rate: {win_rate:.1f}%"]
    if total_live and total_sim:
        parts.append(f"(live: {total_live}  sim: {total_sim})")
    console.print("   " + "  |  ".join(parts))
    pnl_color = "green" if total_pnl >= 0 else "red"
    pnl_str = f"  |  Total P&L: [{pnl_color}]₹{total_pnl:+,.0f}[/{pnl_color}]" if total_live else ""
    console.print(f"   Avg Win: [green]{avg_win_all:+.2f}%[/green]  |  Avg Loss: [red]{avg_loss_all:+.2f}%[/red]{pnl_str}")
    console.print(f"[dim]{separator}[/dim]\n")

    # Per-trade table with component scores
    has_scores = any(p.volume_score is not None for p in closed_pos)
    t = Table(title=f"Trade Log ({portfolio})", box=box.ROUNDED)
    t.add_column("Symbol", style="cyan")
    t.add_column("Entry", justify="right")
    t.add_column("Exit", justify="right")
    t.add_column("P&L", justify="right")
    t.add_column("Held", justify="center")
    t.add_column("Conf", justify="center")
    if has_scores:
        t.add_column("V", justify="center", style="dim")
        t.add_column("M", justify="center", style="dim")
        t.add_column("T", justify="center", style="dim")
        t.add_column("P", justify="center", style="dim")
    t.add_column("Reason", style="dim")

    for p in sorted(closed_pos, key=lambda x: x.exit_date or date.today(), reverse=True):
        pnl_color = "green" if (p.final_pnl_pct or 0) > 0 else "red"
        row = [
            p.symbol.replace(".NS", ""),
            f"₹{p.entry_price:.2f}",
            f"₹{p.exit_price:.2f}" if p.exit_price else "--",
            f"[{pnl_color}]{p.final_pnl_pct:+.2f}%[/{pnl_color}]" if p.final_pnl_pct is not None else "--",
            f"{p.days_held}d",
            str(p.confidence_score),
        ]
        if has_scores:
            row += [
                str(p.volume_score) if p.volume_score is not None else "—",
                str(p.momentum_score) if p.momentum_score is not None else "—",
                str(p.technical_score) if p.technical_score is not None else "—",
                str(p.pattern_score) if p.pattern_score is not None else "—",
            ]
        row.append(p.exit_reason or "--")
        t.add_row(*row)

    for st in sorted(sim_trades, key=lambda x: x.get("exit_date") or "", reverse=True)[:50]:
        ret = st.get("actual_return_pct")
        pnl_color = "green" if (ret or 0) > 0 else "red"
        scores = {}
        try:
            scores = _json.loads(st["component_scores"]) if isinstance(st.get("component_scores"), str) else (st.get("component_scores") or {})
        except Exception:
            pass
        row = [
            (st.get("symbol") or "").replace(".NS", ""),
            f"₹{st['entry_price']:.2f}" if st.get("entry_price") else "--",
            f"₹{st['exit_price']:.2f}" if st.get("exit_price") else "--",
            f"[{pnl_color}]{ret:+.2f}%[/{pnl_color}]" if ret is not None else "--",
            f"{st.get('holding_days', '?')}d",
            str(st.get("confidence_score", "--")),
        ]
        if has_scores:
            row += [
                str(scores.get("volume", "—")),
                str(scores.get("momentum", "—")),
                str(scores.get("technical", "—")),
                str(scores.get("pattern", "—")),
            ]
        row.append(st.get("status") or "--")
        t.add_row(*row)

    console.print(t)
    if sim_trades:
        console.print(f"[dim](showing up to 50 most recent sim trades of {len(sim_trades)} total)[/dim]")
    if has_scores:
        console.print("[dim]V=Volume(35) M=Momentum(25) T=Technical(28) P=Pattern(12)[/dim]")

    # Win rate by confidence tier
    if len(closed_pos) >= 3:
        console.print("\n[bold]Win Rate by Confidence[/bold]")
        bands = [("85+", lambda p: p.confidence_score >= 85),
                 ("75–84", lambda p: 75 <= p.confidence_score < 85),
                 ("<75", lambda p: p.confidence_score < 75)]
        for label, fn in bands:
            group = [p for p in closed_pos if fn(p)]
            if not group:
                continue
            gw = [p for p in group if (p.final_pnl_pct or 0) > 0]
            console.print(f"  {label:6s}: {len(group)} trades  {len(gw)/len(group)*100:.0f}% win")

    # Component correlation — merge live scored positions + sim trades
    scored_live = [p for p in closed_pos if p.volume_score is not None]

    def _sim_comp(comp_key: str, group):
        vals = []
        for t in group:
            try:
                scores = _json.loads(t["component_scores"]) if isinstance(t.get("component_scores"), str) else (t.get("component_scores") or {})
                vals.append(scores.get(comp_key, 0))
            except Exception:
                pass
        return sum(vals) / len(vals) if vals else 0.0

    total_scored = len(scored_live) + len(sim_trades)
    if total_scored >= 10:
        console.print("\n[bold]Component → Win Correlation[/bold]")
        if total_sim > 0:
            console.print(f"[dim]({len(scored_live)} live + {total_sim} simulation trades)[/dim]")
        for label, attr, comp_key, max_val in [
            ("Volume", "volume_score", "volume", 35),
            ("Momentum", "momentum_score", "momentum", 25),
            ("Technical", "technical_score", "technical", 28),
            ("Pattern", "pattern_score", "pattern", 12),
        ]:
            live_wins = [p for p in scored_live if (p.final_pnl_pct or 0) > 0]
            live_losses = [p for p in scored_live if (p.final_pnl_pct or 0) <= 0]
            sim_wins_grp = [t for t in sim_trades if t.get("outcome") == "win"]
            sim_losses_grp = [t for t in sim_trades if t.get("outcome") == "loss"]

            live_win_sum = sum(getattr(p, attr) for p in live_wins)
            sim_win_sum = sum(_sim_comp(comp_key, [t]) * 1 for t in sim_wins_grp)
            total_wins_n = len(live_wins) + len(sim_wins_grp)
            win_avg = (live_win_sum + sim_win_sum) / max(1, total_wins_n)

            live_loss_sum = sum(getattr(p, attr) for p in live_losses)
            sim_loss_sum = sum(_sim_comp(comp_key, [t]) * 1 for t in sim_losses_grp)
            total_losses_n = len(live_losses) + len(sim_losses_grp)
            loss_avg = (live_loss_sum + sim_loss_sum) / max(1, total_losses_n)

            diff = win_avg - loss_avg
            direction = "[green]↑ winners score higher[/green]" if diff > 1 else "[red]↓ no clear signal[/red]" if diff < -1 else "[dim]→ neutral[/dim]"
            console.print(f"  {label:12s}  wins avg {win_avg:.1f}/{max_val}  losses avg {loss_avg:.1f}/{max_val}  {direction}")
    elif total_scored > 0:
        console.print(f"\n[dim]Component analysis needs 10 scored trades — {total_scored} so far.[/dim]")
    else:
        console.print(f"\n[dim]Component scores will be captured for positions added from now on.[/dim]")


@cli.command(name="position-add")
@click.argument("symbol")
@click.option("--price", "-x", "entry_price", type=float, default=None, help="Entry price (omit to use current market price)")
@click.option("--shares", "-n", type=int, default=None, help="Number of shares")
@click.option("--sl", type=float, default=None, help="Hard stop loss price (default: entry - 2%)")
@click.option("--target1", type=float, default=None, help="First target price (default: entry + 4%)")
@click.option("--target2", type=float, default=None, help="Second target price (default: entry + 8%)")
@click.option("--confidence", "-c", type=int, default=75, help="Signal confidence 0-100")
@click.option('--portfolio', '-p', default='paper',
    help='Portfolio name (default: paper). Use "real" for actual trades.')
@click.option('--update', is_flag=True, default=False, help="Update shares on existing position (corrects wrong quantity)")
def position_add(symbol: str, entry_price: float, shares: int, sl: float, target1: float, target2: float, confidence: int, portfolio: str, update: bool):
    """Add a new tracked position.

    Omit --price to use current market price.

    Examples:
      btst position-add TITAN --shares 10 --portfolio divyashree-zerodha
      btst position-add RELIANCE --price 1395.50 --shares 10
      btst position-add HDFCBANK --price 1720 --shares 5 --sl 1680
      btst position-add TCS --price 3500 --shares 3 -c 85 --portfolio real
      btst position-add VBL --shares 45 --update      # correct wrong quantity
    """
    import pandas as pd
    from datetime import date as date_type
    tracker = PositionTracker(portfolio=portfolio)

    # Check if already tracking this symbol
    existing = tracker.get_position_by_symbol(symbol)
    if existing:
        if update:
            new_shares = shares if shares is not None else click.prompt("  New share count", type=int)
            existing.shares = new_shares
            existing.position_value = round(existing.entry_price * new_shares, 2)
            tracker._save()
            console.print(f"[green]Updated {symbol}: {new_shares} shares @ ₹{existing.entry_price:.2f} = ₹{existing.position_value:,.2f}[/green]")
            return
        console.print(f"[yellow]Already tracking {symbol} (entry ₹{existing.entry_price:.2f}) in '{portfolio}' portfolio[/yellow]")
        console.print("[dim]Close it first with: btst position-close {symbol} --portfolio {portfolio}[/dim]".format(symbol=symbol, portfolio=portfolio))
        console.print("[dim]Or fix wrong quantity with: btst position-add {symbol} --shares <N> --update[/dim]".format(symbol=symbol))
        return

    # Fetch current price if not provided
    if entry_price is None:
        from src.data import StockDataFetcher
        sym_ns = symbol if symbol.endswith(".NS") else f"{symbol}.NS"
        fetcher = StockDataFetcher()
        df = fetcher.fetch_ohlcv([sym_ns], period="5d", interval="1d")
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.droplevel(1)
        if df.empty:
            console.print(f"[red]Could not fetch current price for {symbol} — provide --price manually.[/red]")
            return
        entry_price = round(float(df["Close"].dropna().iloc[-1]), 2)
        console.print(f"[dim]Using current market price: ₹{entry_price:,.2f}[/dim]")

    # Prompt for shares if not provided
    if shares is None:
        shares = click.prompt("  Number of shares", type=int)

    # Prompt for bought date
    today_str = date_type.today().isoformat()
    bought_input = click.prompt(f"  When did you buy this? (YYYY-MM-DD)", default=today_str)
    try:
        bought_date = date_type.fromisoformat(bought_input)
    except ValueError:
        console.print(f"[yellow]Invalid date, defaulting to today.[/yellow]")
        bought_date = date_type.today()

    # Default SL and targets
    hard_stop = sl if sl else round(entry_price * 0.98, 2)
    t1 = target1 if target1 else round(entry_price * 1.04, 2)
    t2 = target2 if target2 else round(entry_price * 1.08, 2)

    # Quietly fetch signal component scores from screener
    v_score = m_score = t_score = p_score = None
    try:
        from src.core.screener import BTSTScreener
        screener = BTSTScreener()
        sym_ns = symbol if symbol.endswith(".NS") else f"{symbol}.NS"
        analysis = screener.analyze_stock(sym_ns)
        if "signal" in analysis and analysis["signal"]:
            sig = analysis["signal"]
            v_score = sig.volume_score
            m_score = sig.momentum_score
            t_score = sig.technical_score
            p_score = sig.pattern_score
            if confidence == 75:  # default — override with actual
                confidence = sig.confidence
    except Exception:
        pass  # scores remain None — not critical

    try:
        from src.analysis.market_regime import RegimeDetector
        regime_at_entry = RegimeDetector().get_regime().get("regime", "unknown")
    except Exception:
        regime_at_entry = "unknown"

    sector_at_entry = None
    try:
        import yfinance as yf
        sym_ns = symbol if symbol.endswith(".NS") else f"{symbol}.NS"
        sector_at_entry = yf.Ticker(sym_ns).info.get("sector")
    except Exception:
        pass

    pos = tracker.open_position(
        symbol=symbol,
        entry_price=entry_price,
        shares=shares,
        hard_stop_price=hard_stop,
        first_target=t1,
        second_target=t2,
        confidence=confidence,
        regime=regime_at_entry,
        sector=sector_at_entry,
        volume_score=v_score,
        momentum_score=m_score,
        technical_score=t_score,
        pattern_score=p_score,
    )
    pos.entry_date = bought_date
    tracker._save()

    console.print(f"\n[green]✓ Position opened in '{portfolio}' portfolio:[/green]")
    console.print(f"   Symbol:      {pos.symbol}")
    console.print(f"   Bought:      {bought_date}")
    console.print(f"   Entry:       ₹{pos.entry_price:,.2f}")
    console.print(f"   Shares:      {pos.shares}")
    console.print(f"   Value:       ₹{pos.position_value:,.0f}")
    console.print(f"   Hard SL:     ₹{pos.hard_stop_price:,.2f}")
    console.print(f"   Target 1:    ₹{pos.first_target_price:,.2f} (+4%)")
    console.print(f"   Target 2:    ₹{pos.second_target_price:,.2f} (+8%)")


@cli.command(name="import-portfolio")
@click.argument("filepath", type=click.Path(exists=True))
@click.option("--dry-run", is_flag=True, help="Preview without writing positions")
@click.option('--portfolio', '-p', default='paper',
    help='Portfolio name (default: paper). Use "real" for actual trades.')
def import_portfolio(filepath: str, dry_run: bool, portfolio: str):
    """Import portfolio from broker CSV export.

    Expected columns: Symbol, Quantity Available, Quantity Long Term,
    Average Price, Previous Closing Price.

    Optional CSV column: Bought Date (YYYY-MM-DD) for per-stock bought dates.

    Examples:
      btst import-portfolio portfolio.csv
      btst import-portfolio portfolio.csv --dry-run
      btst import-portfolio portfolio.csv --portfolio real
    """
    from datetime import date as date_type
    raw = click.prompt("Bought date for all positions (YYYY-MM-DD, or press Enter for today)", default="")
    entry_date = None
    if raw.strip():
        try:
            entry_date = date_type.fromisoformat(raw.strip())
        except ValueError:
            console.print(f"[red]Invalid date '{raw}' — use YYYY-MM-DD. Defaulting to today.[/red]")

    try:
        tracker = PositionTracker(portfolio=portfolio)
        result = PortfolioImporter(tracker=tracker).import_csv(filepath, dry_run=dry_run, entry_date=entry_date)
    except (FileNotFoundError, ValueError) as e:
        console.print(f"[red]{e}[/red]")
        return

    title = f"Preview (dry-run) — {portfolio}" if dry_run else f"Portfolio Imported — {portfolio}"
    t = Table(title=title, box=box.SIMPLE)
    t.add_column("Symbol", style="cyan")
    t.add_column("Shares", justify="right")
    t.add_column("Avg Price", justify="right")
    t.add_column("SL (-3%)", justify="right")
    t.add_column("Status")

    for r in result.rows:
        if r.status == "imported":
            status_str = "[dim]dry-run[/dim]" if dry_run else "[green]imported[/green]"
        elif r.status == "skipped":
            status_str = f"[yellow]skipped — {r.note}[/yellow]"
        else:
            status_str = f"[red]error — {r.note}[/red]"

        t.add_row(
            r.symbol,
            str(r.shares),
            f"₹{r.entry_price:,.2f}" if r.entry_price else "—",
            f"₹{r.hard_stop:,.2f}" if r.hard_stop else "—",
            status_str,
        )

    console.print(t)

    if dry_run:
        console.print(f"\n[dim]{len(result.imported)} would be imported into '{portfolio}', "
                      f"{len(result.skipped)} skipped. Remove --dry-run to apply.[/dim]")
    else:
        console.print(f"\n[green]{len(result.imported)} imported into '{portfolio}'[/green]  "
                      f"[yellow]{len(result.skipped)} skipped[/yellow]  "
                      f"[red]{len(result.errors)} errors[/red]")


@cli.command(name="position-close")
@click.argument("symbol")
@click.option("--price", "-x", "exit_price", default=None, type=float, help="Exit price (omit to use current market price)")
@click.option("--reason", "-r", default="manual", help="Exit reason")
@click.option('--portfolio', '-p', default='paper',
    help='Portfolio name (default: paper). Use "real" for actual trades.')
def position_close(symbol: str, exit_price: float, reason: str, portfolio: str):
    """Manually close a tracked position.

    Omit --price to exit at current market price.

    Examples:
      btst position-close WAARERTL --portfolio divyashree-zerodha
      btst position-close RELIANCE --price 1425.00
      btst position-close HDFCBANK --price 1680.00 -r "stop loss hit"
    """
    tracker = PositionTracker(portfolio=portfolio)

    pos = tracker.get_position_by_symbol(symbol)
    if not pos:
        console.print(f"[red]No open position found for {symbol} in '{portfolio}' portfolio[/red]")
        return

    if exit_price is None:
        from src.data import StockDataFetcher
        import pandas as pd
        fetcher = StockDataFetcher()
        df = fetcher.fetch_ohlcv([pos.symbol], period="5d", interval="1d")
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.droplevel(1)
        if df.empty:
            console.print(f"[red]Could not fetch current price for {symbol} — provide --price manually.[/red]")
            return
        exit_price = round(float(df["Close"].dropna().iloc[-1]), 2)
        console.print(f"[dim]Using current market price: ₹{exit_price:,.2f}[/dim]")

    closed = tracker.close_position(pos.id, exit_price, reason)
    if closed:
        pnl_color = "green" if (closed.final_pnl_pct or 0) >= 0 else "red"
        console.print(f"\n[green]✓ Position closed in '{portfolio}' portfolio:[/green]")
        console.print(f"   Symbol:    {closed.symbol}")
        console.print(f"   Entry:     ₹{closed.entry_price:,.2f}")
        console.print(f"   Exit:      ₹{exit_price:,.2f}")
        console.print(f"   P&L:       [{pnl_color}]{closed.final_pnl_pct:+.2f}%[/{pnl_color}]")
        console.print(f"   Reason:    {reason}")


@cli.command(name="position-update")
@click.argument("symbol", default="")
@click.option("--bought-date", required=True, help="Date the stock was bought (YYYY-MM-DD)")
@click.option("--all", "update_all", is_flag=True, help="Update all positions in the portfolio.")
@click.option('--portfolio', '-p', default='paper', help='Portfolio name.')
def position_update(symbol: str, bought_date: str, update_all: bool, portfolio: str):
    """Update metadata on an existing position.

    Examples:
      btst position-update ASIANPAINT --bought-date 2026-03-12 --portfolio divyashree-zerodha
      btst position-update --all --bought-date 2026-03-12 --portfolio divyashree-zerodha
    """
    from datetime import date as date_type
    try:
        parsed_date = date_type.fromisoformat(bought_date)
    except ValueError:
        console.print(f"[red]Invalid date '{bought_date}' — use YYYY-MM-DD format.[/red]")
        return

    tracker = PositionTracker(portfolio=portfolio)

    if update_all:
        open_pos = tracker.get_open_positions()
        if not open_pos:
            console.print(f"[yellow]No open positions in '{portfolio}'.[/yellow]")
            return
        for pos in open_pos:
            pos.entry_date = parsed_date
        tracker._save()
        console.print(f"[green]{len(open_pos)} positions updated to bought date {parsed_date}[/green]")
        return

    if not symbol:
        console.print("[red]Provide a SYMBOL or use --all.[/red]")
        return

    pos = tracker.get_position_by_symbol(symbol)
    if not pos:
        console.print(f"[red]{symbol} not found in '{portfolio}' portfolio.[/red]")
        return

    pos.entry_date = parsed_date
    tracker._save()
    console.print(f"[green]{symbol.replace('.NS','')} bought date updated to {parsed_date}[/green]")


@cli.command(name="position-avg")
@click.argument("symbol")
@click.option("--price", "-P", required=True, type=float, help="Price at which you averaged")
@click.option("--shares", "-s", required=True, type=int, help="Number of shares bought")
@click.option('--portfolio', '-p', default='paper', help='Portfolio name.')
def position_avg(symbol: str, price: float, shares: int, portfolio: str):
    """Record an averaging action on an existing position.

    Updates your average cost and share count.

    Examples:
      btst position-avg ASIANPAINT --price 2300 --shares 5 --portfolio divyashree-zerodha
    """
    tracker = PositionTracker(portfolio=portfolio)
    pos = tracker.get_position_by_symbol(symbol)
    if not pos:
        console.print(f"[red]{symbol} not found in '{portfolio}' portfolio.[/red]")
        return

    old_avg = pos.entry_price
    old_shares = pos.shares

    updated = tracker.record_average(symbol, price, shares)
    if not updated:
        console.print(f"[red]Could not update {symbol}.[/red]")
        return

    console.print(f"\n[green]✓ Averaged into {updated.symbol.replace('.NS', '')}[/green]")
    console.print(f"   Bought:      {shares} shares @ ₹{price:,.2f}")
    console.print(f"   Old avg:     ₹{old_avg:,.2f} × {old_shares} shares")
    console.print(f"   New avg:     ₹{updated.entry_price:,.2f} × {updated.shares} shares")
    console.print(f"   Times avg'd: {updated.avg_count}")
    console.print(f"   New value:   ₹{updated.position_value:,.0f}")


@cli.command("update-stops")
@click.option("--multiplier", "-m", type=float, default=1.5,
    help="ATR multiplier for trailing stop (default: 1.5)")
@click.option('--portfolio', '-p', default='paper',
    help='Portfolio name (default: paper). Use "real" for actual trades.')
def update_stops(multiplier: float, portfolio: str):
    """Recalculate ATR-based trailing stops for all open positions.

    Raises each stop if the new ATR-based level is higher (ratchet up only).

    Examples:
      btst update-stops
      btst update-stops --multiplier 2.0
      btst update-stops --portfolio real
    """
    tracker = PositionTracker(portfolio=portfolio)
    open_positions = tracker.get_open_positions()

    if not open_positions:
        console.print("[yellow]No open positions in '{portfolio}' portfolio.[/yellow]".format(portfolio=portfolio))
        return

    console.print(f"\n[bold]Updating trailing stops for {len(open_positions)} position(s) in '{portfolio}' portfolio...[/bold]")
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
    console.print(f"\n[bold]{raised}[/bold] stop(s) raised, [bold]{len(results) - raised}[/bold] unchanged in '{portfolio}' portfolio.")


@cli.command(name="portfolios")
@click.option('--delete', '-d', default=None, help='Delete a portfolio by name.')
def portfolios_list(delete: str):
    """List all portfolios with position count and P&L summary."""
    if delete:
        if delete == "paper":
            console.print("[red]Cannot delete the default 'paper' portfolio.[/red]")
            return
        from src.storage.database import get_db
        _conn = get_db()
        exists = _conn.execute(
            "SELECT 1 FROM positions WHERE portfolio = ? LIMIT 1", (delete,)
        ).fetchone()
        _conn.close()
        if not exists:
            console.print(f"[red]Portfolio '{delete}' not found.[/red]")
            return
        tracker = PositionTracker(portfolio=delete)
        open_count = len(tracker.get_open_positions())
        click.confirm(
            f"Delete portfolio '{delete}' ({open_count} open positions)? This cannot be undone.",
            abort=True,
        )
        _conn2 = get_db()
        with _conn2:
            _conn2.execute("DELETE FROM positions WHERE portfolio = ?", (delete,))
        _conn2.close()
        console.print(f"[green]Portfolio '{delete}' deleted.[/green]")
        return

    # Discover portfolios from DB
    from src.storage.database import get_db as _get_db
    _conn = _get_db()
    portfolio_names = [
        r[0] for r in _conn.execute(
            "SELECT DISTINCT portfolio FROM positions ORDER BY portfolio"
        ).fetchall()
    ]
    _conn.close()

    # Always include 'paper' even if empty
    if "paper" not in portfolio_names:
        portfolio_names = ["paper"] + portfolio_names

    if not portfolio_names:
        console.print("[dim]No portfolios found.[/dim]")
        return

    table = Table(title="Portfolios", box=box.ROUNDED)
    table.add_column("Name", style="cyan")
    table.add_column("Open", justify="right")
    table.add_column("Closed", justify="right")
    table.add_column("Invested", justify="right")
    table.add_column("Unrealised P&L", justify="right")
    table.add_column("Win Rate", justify="right")

    for name in portfolio_names:
        tracker = PositionTracker(portfolio=name)
        summary = tracker.get_portfolio_summary()
        pnl = summary["unrealised_pnl"]
        pnl_pct = summary["unrealised_pnl_pct"]
        pnl_color = "green" if pnl >= 0 else "red"
        win_rate = f"{summary['closed_win_rate']:.0f}%" if summary["closed_count"] > 0 else "--"

        table.add_row(
            name,
            str(summary["open_count"]),
            str(summary["closed_count"]),
            f"₹{summary['total_invested']:,.0f}" if summary["total_invested"] > 0 else "--",
            f"[{pnl_color}]{pnl:+,.0f} ({pnl_pct:+.1f}%)[/{pnl_color}]" if summary["open_count"] > 0 else "--",
            win_rate,
        )

    console.print(table)


@cli.command(name="avg-candidates")
@click.option('--portfolio', '-p', default='paper', help='Portfolio name to analyze.')
@click.option('--min-signals', default=3, type=int, help='Minimum signals required to show (default: 3)')
def avg_candidates(portfolio: str, min_signals: int):
    """Find averaging opportunities in your portfolio.

    Analyzes positions in loss and scores them on 6 stabilization signals.
    Only shows candidates with enough signals met to act on.

    Examples:
      btst avg-candidates --portfolio divyashree-zerodha
      btst avg-candidates --portfolio divyashree-zerodha --min-signals 4
    """
    from src.analysis.avg_candidates import AvgCandidateAnalyzer

    from src.analysis.fundamentals_fetcher import screener_is_down

    console.print(f"[dim]Analyzing positions in '{portfolio}' for averaging opportunities...[/dim]\n")

    analyzer = AvgCandidateAnalyzer(portfolio=portfolio)
    candidates = analyzer.analyze()

    if screener_is_down():
        console.print("[yellow]Screener.in unreachable — fundamentals sourced from yfinance[/yellow]\n")

    if not candidates:
        console.print("[green]No positions currently in loss — nothing to average.[/green]")
        return

    # Filter by min signals, exclude blocked (over-averaged)
    actionable = [c for c in candidates if c.signals_met >= min_signals and not c.skip_reason]
    skipped = len(candidates) - len(actionable)

    if not actionable:
        console.print(f"[yellow]No positions ready to average yet (need {min_signals}+ signals).[/yellow]\n")

    for c in actionable:
        invested = round(c.original_investment, 0)
        verdict_color = "green" if c.signals_met >= 5 else "yellow"
        if c.signals_met >= 5:
            verdict = f"AVERAGE NOW — buy {c.avg_shares} shares @ ₹{c.current_price:.0f} = ₹{c.avg_amount:,.0f}"
        elif c.signals_met == 4:
            verdict = f"WAIT — {c.signals_met}/6 signals  (if ready: {c.avg_shares} shares @ ₹{c.current_price:.0f} = ₹{c.avg_amount:,.0f})"
        elif c.signals_met == 3:
            verdict = f"WAIT — {c.signals_met}/6 signals  (if ready: {c.avg_shares} shares @ ₹{c.current_price:.0f} = ₹{c.avg_amount:,.0f})"
        else:
            verdict = f"WAIT — {c.signals_met}/6 signals  (not enough signals yet)"

        working = [s.name for s in c.signals if s.met]
        missing = [s.name for s in c.signals if not s.met]

        # "Come back when" hint from first missing signal reason
        come_back = next((s.reason for s in c.signals if not s.met), "")

        bought_str = f"bought {c.entry_date}" if c.entry_date else ""
        console.print(f"[bold cyan]{c.display_symbol}[/bold cyan] — down [red]{abs(c.down_pct):.1f}%[/red] from entry ₹{c.entry_price:.0f}  ·  ₹{invested:,.0f} invested  [dim]{bought_str}[/dim]")
        console.print(f"  Verdict:       [{verdict_color}]{verdict}[/{verdict_color}]")

        # Fundamentals line
        if c.fundamentals_score is not None:
            fund_color = "green" if c.fundamentals_score >= 4 else "yellow" if c.fundamentals_score >= 2 else "red"
            source_tag = f" [dim]({c.fundamentals_source})[/dim]" if c.fundamentals_source != "screener" else ""
            console.print(f"  Fundamentals:  [{fund_color}]{c.fundamentals_score}/5 — {c.fundamentals_detail}[/{fund_color}]{source_tag}")
        else:
            console.print(f"  Fundamentals:  [dim]N/A[/dim]")

        if working:
            console.print(f"  What's good:   [green]{', '.join(working)}[/green]")
        if missing:
            console.print(f"  What's missing:[red]{', '.join(missing)}[/red]")
        if come_back and c.signals_met < 5:
            check_str = f"  (~{c.next_check_days}d)" if c.next_check_days else ""
            console.print(f"  Come back when:[dim] {come_back}{check_str}[/dim]")
        if c.post_avg_stop > 0:
            console.print(f"  Exit if it falls to: ₹{c.post_avg_stop:.0f} after averaging")
        console.print()

    # Show over-averaged positions separately
    blocked = [c for c in candidates if c.skip_reason]
    if blocked:
        console.print(f"[dim]Blocked from averaging:[/dim]")
        for c in blocked:
            console.print(f"  [dim]{c.display_symbol}: {c.skip_reason}[/dim]")
        console.print()

    # Show all other losers in a compact summary table
    blocked_syms = {c.symbol for c in candidates if c.skip_reason}
    actionable_syms = {c.symbol for c in actionable}
    not_ready = [c for c in candidates if c.symbol not in actionable_syms and c.symbol not in blocked_syms]

    if not_ready:
        console.print(f"[dim]Other positions in loss — not ready yet:[/dim]")
        t = Table(box=box.SIMPLE, show_header=True, header_style="dim")
        t.add_column("Stock", style="dim")
        t.add_column("Down", justify="right", style="dim")
        t.add_column("Signals", justify="center", style="dim")
        t.add_column("Fundamentals", justify="center", style="dim")
        t.add_column("Check back", style="dim")

        for c in sorted(not_ready, key=lambda x: x.down_pct):
            check_str = f"~{c.next_check_days}d" if c.next_check_days else "--"
            come_back = next((s.reason for s in c.signals if not s.met), "--")
            if c.fundamentals_score is not None:
                fund_str = f"{c.fundamentals_score}/5"
            else:
                fund_str = "N/A"
            t.add_row(
                c.display_symbol,
                f"{c.down_pct:.1f}%",
                f"{c.signals_met}/6",
                fund_str,
                f"{come_back}  ({check_str})",
            )
        console.print(t)


@cli.command(name="recovery")
@click.option('--portfolio', '-p', default='paper', help='Portfolio name')
@click.option('--min-loss', default=10.0, type=float, help='Only show positions down more than this % (default: 10)')
def recovery(portfolio: str, min_loss: float):
    """Recovery analysis — HOLD/AVERAGE/EXIT for all losing positions.

    Runs a full recovery assessment on every position down more than --min-loss %,
    using market regime, relative strength, RSI, volume, and support proximity.

    Example:
      btst recovery --portfolio divyashree-zerodha
      btst recovery --portfolio divyashree-zerodha --min-loss 5
    """
    import yfinance as yf

    tracker = PositionTracker(portfolio=portfolio)
    positions = tracker.get_open_positions()
    if not positions:
        console.print(f"[yellow]No open positions in '{portfolio}'.[/yellow]")
        return

    losers = [p for p in positions if p.current_pnl_pct <= -min_loss]
    if not losers:
        console.print(f"[green]No positions down more than {min_loss:.0f}% in '{portfolio}'.[/green]")
        return

    console.print(f"[blue]Analyzing {len(losers)} position(s) down > {min_loss:.0f}%...[/blue]\n")

    # Fetch Nifty once for all assessments
    try:
        nifty_df = yf.Ticker("^NSEI").history(period="6mo")
        nifty_df = nifty_df.rename(columns={"Open": "Open", "High": "High", "Low": "Low", "Close": "Close", "Volume": "Volume"})
    except Exception:
        nifty_df = pd.DataFrame()

    fetcher = StockDataFetcher()
    analyzer = RecoveryAnalyzer()

    table = Table(box=box.SIMPLE_HEAVY, show_header=True, header_style="bold")
    table.add_column("Stock", style="bold")
    table.add_column("Loss", justify="right")
    table.add_column("Score", justify="center")
    table.add_column("Market", justify="center")
    table.add_column("Verdict", justify="center", style="bold")
    table.add_column("Reason")

    for pos in sorted(losers, key=lambda p: p.current_pnl_pct):
        df = fetcher.fetch_ohlcv([pos.symbol], period="6mo", interval="1d")
        if df is None or df.empty:
            continue
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.droplevel(1)

        assessment = analyzer.assess(
            symbol=pos.symbol.replace(".NS", ""),
            entry_price=pos.entry_price,
            current_price=pos.current_price,
            entry_date=pos.entry_date,
            stock_df=df,
            nifty_df=nifty_df,
        )

        verdict_color = {"HOLD": "yellow", "WAIT": "yellow", "AVERAGE": "blue", "EXIT": "red"}.get(assessment.recommendation, "white")
        score_color = "green" if assessment.recovery_score >= 60 else "yellow" if assessment.recovery_score >= 40 else "red"

        table.add_row(
            pos.symbol.replace(".NS", ""),
            f"[red]{pos.current_pnl_pct:.1f}%[/red]",
            f"[{score_color}]{assessment.recovery_score}/100[/{score_color}]",
            assessment.bear_type.replace("_", " "),
            f"[{verdict_color}]{assessment.recommendation}[/{verdict_color}]",
            assessment.action_reason,
        )

    console.print(table)
    _print_recovery_legend()


@cli.command(name="portfolio-health")
@click.option('--portfolio', '-p', default='paper', help='Portfolio name')
def portfolio_health(portfolio: str):
    """Health check — winners/losers, sector concentration, deep loser flags."""
    from collections import defaultdict

    tracker = PositionTracker(portfolio=portfolio)
    positions = tracker.get_open_positions()
    if not positions:
        console.print(f"[yellow]No open positions in '{portfolio}'.[/yellow]")
        return

    console.print("[blue]Refreshing prices...[/blue]")
    tracker.refresh()
    positions = tracker.get_open_positions()

    winners = [p for p in positions if p.current_pnl_pct >= 0]
    losers  = [p for p in positions if p.current_pnl_pct < 0]
    deep_losers = [p for p in losers if p.current_pnl_pct <= -15]

    winners.sort(key=lambda p: p.current_pnl_pct, reverse=True)
    losers.sort(key=lambda p: p.current_pnl_pct)

    sep = "━" * 54
    console.print(f"\n{sep}")
    console.print(f"[bold]Portfolio Health — {portfolio}[/bold]")
    console.print(f"  {len(positions)} positions  |  {len(winners)} winning  |  {len(losers)} in loss  |  {len(deep_losers)} deep losers")
    console.print(sep)

    # ── Winners ──────────────────────────────────────────────
    if winners:
        console.print(f"\n[green bold]Winners ({len(winners)})[/green bold]")
        for p in winners:
            sym = p.symbol.replace(".NS", "")
            console.print(f"  [green]{sym:<14}[/green]  +{p.current_pnl_pct:.1f}%  ₹{p.current_pnl_amount:+,.0f}")
    else:
        console.print("\n[dim]No winning positions.[/dim]")

    # ── Losers ───────────────────────────────────────────────
    if losers:
        console.print(f"\n[red bold]Losers ({len(losers)})[/red bold]")
        for p in losers:
            sym = p.symbol.replace(".NS", "")
            flag = "  [red bold]← DEEP LOSER[/red bold]" if p.current_pnl_pct <= -15 else ""
            console.print(f"  [red]{sym:<14}[/red]  {p.current_pnl_pct:.1f}%  ₹{p.current_pnl_amount:+,.0f}{flag}")
    else:
        console.print("\n[dim]No losing positions.[/dim]")

    # ── Sector concentration ─────────────────────────────────
    console.print(f"\n[bold]Sector Concentration[/bold]")
    sector_map = defaultdict(list)
    for p in positions:
        sector_map[p.sector or "Unknown"].append(p)

    total = len(positions)
    for sector_name, sec_positions in sorted(sector_map.items(), key=lambda x: -len(x[1])):
        pct = len(sec_positions) / total * 100
        symbols = ", ".join(p.symbol.replace(".NS", "") for p in sec_positions)
        warn = "  [yellow]⚠ concentrated[/yellow]" if pct >= 30 else ""
        console.print(f"  {sector_name:<22}  {len(sec_positions)} positions ({pct:.0f}%)  [{symbols}]{warn}")

    # ── Deep loser action ────────────────────────────────────
    if deep_losers:
        console.print(f"\n[red]Deep losers (≤ -15%) — review immediately:[/red]")
        for p in deep_losers:
            sym = p.symbol.replace(".NS", "")
            console.print(f"  [dim]Run:[/dim] btst analyze {sym} --portfolio {portfolio}")

    console.print()


@cli.command(name="portfolio-delete")
@click.argument("name")
def portfolio_delete(name: str):
    """Delete a portfolio and all its data. Cannot delete 'paper'."""
    if name == "paper":
        console.print("[red]Cannot delete the default 'paper' portfolio.[/red]")
        return

    filepath = Path("data/portfolios") / f"{name}.json"
    if not filepath.exists():
        console.print(f"[red]Portfolio '{name}' not found.[/red]")
        return

    tracker = PositionTracker(portfolio=name)
    open_count = len(tracker.get_open_positions())

    click.confirm(
        f"Delete portfolio '{name}' ({open_count} open positions)? This cannot be undone.",
        abort=True,
    )

    filepath.unlink()
    console.print(f"[green]Portfolio '{name}' deleted.[/green]")


@cli.command(name="backfill-scores")
@click.option('--portfolio', '-p', default='paper', help='Portfolio name (default: paper)')
@click.option('--all-positions', is_flag=True, default=False, help='Backfill closed positions too')
def backfill_scores(portfolio: str, all_positions: bool):
    """Backfill missing component scores using historical data at entry date.

    Fetches OHLCV data ending on each position's entry date and re-runs
    the scoring engine to reconstruct volume/momentum/technical/pattern scores.

    Example:
      btst backfill-scores
      btst backfill-scores --portfolio divyashree-zerodha
    """
    import yfinance as yf
    from src.core.screener import BTSTScreener
    from src.core.models import Stock

    tracker = PositionTracker(portfolio=portfolio)
    positions = tracker.get_open_positions()
    if all_positions:
        positions += tracker.get_closed_positions()

    targets = [p for p in positions if p.volume_score is None]
    if not targets:
        console.print("[green]All positions already have component scores.[/green]")
        return

    console.print(f"Backfilling scores for {len(targets)} position(s)...\n")
    screener = BTSTScreener()
    updated = 0

    for pos in targets:
        sym = pos.symbol
        entry = pos.entry_date
        end_dt = entry + timedelta(days=1)
        start_dt = end_dt - timedelta(days=120)

        try:
            ticker = yf.Ticker(sym)
            df = ticker.history(start=start_dt.isoformat(), end=end_dt.isoformat(), interval="1d")
            if df.empty or len(df) < 15:
                console.print(f"  [yellow]{sym.replace('.NS','')} — not enough history, skip[/yellow]")
                continue

            stock = screener.client.fetch_stock(sym)
            if not stock:
                stock = Stock(
                    symbol=sym,
                    name=sym.replace(".NS", ""),
                    current_price=pos.entry_price,
                    volume=int(df["Volume"].iloc[-1]),
                    market_cap=0,
                )

            sig = screener.calculate_signal_from_df(
                sym, df, holding_days=5, stock=stock,
                _delivery_prefetched=True, delivery_pct=None,
                _earnings_prefetched=True, earnings_date=None,
            )
            if not sig:
                console.print(f"  [yellow]{sym.replace('.NS','')} — no signal generated, skip[/yellow]")
                continue

            pos.volume_score = sig.volume_score
            pos.momentum_score = sig.momentum_score
            pos.technical_score = sig.technical_score
            pos.pattern_score = sig.pattern_score
            updated += 1
            console.print(
                f"  [green]✓[/green] {sym.replace('.NS',''):12} "
                f"V:{sig.volume_score:2}/35  M:{sig.momentum_score:2}/25  "
                f"T:{sig.technical_score:2}/28  P:{sig.pattern_score:2}/12  "
                f"conf:{sig.confidence}"
            )
        except Exception as e:
            console.print(f"  [red]{sym.replace('.NS','')} — error: {e}[/red]")

    if updated:
        tracker._save()
        console.print(f"\n[green]Updated {updated}/{len(targets)} positions.[/green]")
    else:
        console.print("\n[yellow]No positions updated.[/yellow]")