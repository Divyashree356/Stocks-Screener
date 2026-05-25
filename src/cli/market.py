"""Market commands: regime, backtest."""

import click
from rich.table import Table
from rich import box

from src.market.events_calendar import EventsCalendar
from src.analysis.market_regime import RegimeDetector
from src.analysis.backtester import BacktestRunner
from src.analysis.backtest_report import BacktestReportGenerator
from src.storage.database import DatabaseManager
from src.data.client import StockClient
from src import helpers as utils
from ._group import cli, console


@cli.command()
@click.option('--days', '-d', default=30, help='Days ahead to show events (default: 30)')
def regime(days: int):
    """Show current market regime and upcoming events."""
    detector = RegimeDetector()
    r = detector.get_regime()

    regime_name = r.get("regime", "unknown").upper()
    color = {"BULL": "green", "SIDEWAYS": "yellow", "BEAR": "red"}.get(regime_name, "dim")

    console.print(f"\n[bold {color}]Market Regime: {regime_name}[/bold {color}]")
    if r.get("is_stale"):
        stale_min = r.get("stale_seconds", 0) // 60
        console.print(f"  [bold yellow]⚠ Stale data — yfinance unavailable, last fetch {stale_min}m ago[/bold yellow]")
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
@click.option("--indices", default=None, help="Comma-separated indices, e.g. nifty50,niftybank — runs each sequentially")
@click.option("--period", "-p", default="6mo", help="Historical period: 6mo, 1y, 2y, 3y (min 6mo)")
@click.option("--holding-days", "-d", default="1", help="Comma separated e.g. 1,3,5 — each value 1-30")
@click.option("--min-confidence", "-c", default=60, help="Minimum confidence threshold")
@click.option("--report", "show_report", is_flag=True, help="Show report for latest (or --run-id) run instead of running")
@click.option("--history", "show_history", is_flag=True, help="Show all past backtest runs")
@click.option("--run-id", default=None, help="Run ID for --report (default: latest)")
@click.option("--compare-weights", "compare_weights", is_flag=True,
              help="Run twice — current weights (35/28/25/12) vs old (25/25/25/25) — and show side-by-side comparison.")
@click.option("--mode", "-m", default="btst", type=click.Choice(["btst", "swing", "long", "auto"]),
              help="Scoring mode: btst (1-5d), swing (7-15d), long (20-30d), auto (all tiers). Default: btst")
def backtest(index: str, indices: str, period: str, holding_days: str, min_confidence: int,
             show_report: bool, show_history: bool, run_id: str, compare_weights: bool, mode: str):
    """Run backtesting on historical data.

    Examples:
      btst backtest -i nifty50 -p 1y -d 1,3,5
      btst backtest --indices nifty50,niftybank --period 6mo
      btst backtest --compare-weights -i nifty50 -p 6mo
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
    # Apply mode-aware defaults when user didn't explicitly set holding days
    if holding_days == "1":
        if mode == "swing":
            holding_days = "7,10,15"
        elif mode == "long":
            holding_days = "20,25,30"
        elif mode == "auto":
            holding_days = "1,3,5,7,10,15,20,25,30"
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
    available = client.get_available_indices()

    # Resolve index list — --indices takes priority over --index
    if indices:
        index_list = [i.strip() for i in indices.split(",")]
        invalid = [i for i in index_list if i not in available]
        if invalid:
            console.print(f"[red]Invalid indices: {', '.join(invalid)}. Available: {', '.join(available)}[/red]")
            return
    else:
        if index != "all" and index not in available:
            console.print(f"[red]Invalid index: {index}. Use 'all' or one of: {', '.join(available)}[/red]")
            return
        index_list = available if index == "all" else [index]

    # ── Compare weights mode ──────────────────────────────────────────────────
    if compare_weights:
        console.print("[yellow]--compare-weights is not supported with the current scoring model.[/yellow]")
        console.print("[dim]Scoring now uses live scoring.py functions (config weights only). Per-run weight overrides were removed.[/dim]")
        return

    # ── Run backtest for each index ───────────────────────────────────────────
    run_ids = []
    for idx in index_list:
        console.print(f"\n[bold]Starting backtest:[/bold] {idx.upper()} | {period} | Mode: {mode} | Holding: {', '.join(map(str, holding_days_list))} days")
        console.print(f"[dim]Minimum confidence: {min_confidence}[/dim]")
        if len(index_list) > 1:
            console.print(f"[dim]({index_list.index(idx) + 1}/{len(index_list)})[/dim]")
        console.print("[yellow]This may take 3-5 minutes...[/yellow]\n")
        try:
            runner = BacktestRunner(idx, period, holding_days_list, min_confidence, mode=mode)
            run = runner.run()
            run_ids.append(run.id)
            if len(index_list) == 1:
                _display_backtest_report(run.id)
        except Exception as e:
            console.print(f"[red]Backtest failed for {idx}: {e}[/red]")

    if len(run_ids) > 1:
        console.print(f"\n[green]✓ Completed {len(run_ids)}/{len(index_list)} indices.[/green]")
        console.print(f"[dim]Run IDs: {', '.join(r[:8] for r in run_ids)}[/dim]")
        console.print(f"[dim]To analyze: btst hypothesis --run-ids {','.join(run_ids)}[/dim]")
        _display_backtest_report(run_ids[-1])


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
    avg_ret = summary['avg_return']
    avg_loss = summary['avg_loss']
    rr = summary['risk_reward']
    stats_table.add_row("Avg return (wins)", f"+{avg_ret:.2f}%" if avg_ret is not None else "—")
    stats_table.add_row("Avg loss (losses)", f"{avg_loss:.2f}%" if avg_loss is not None else "—")
    stats_table.add_row("Risk/Reward", f"{rr:.2f}" if rr is not None else "—")
    if run.best_holding_days:
        stats_table.add_row("Best holding period", f"{run.best_holding_days} days")
    if run.nifty_return_pct is not None:
        stats_table.add_row("─" * 22, "─" * 10)
        stats_table.add_row("Nifty (period)", f"{run.nifty_return_pct:+.2f}%")
    if run.alpha_pct is not None:
        alpha_color = "green" if run.alpha_pct > 0 else "red"
        stats_table.add_row("Alpha (per trade)", f"[{alpha_color}]{run.alpha_pct:+.2f}%[/{alpha_color}]")
    if run.sharpe_ratio is not None:
        sharpe_color = "green" if run.sharpe_ratio > 1.0 else "yellow" if run.sharpe_ratio > 0 else "red"
        stats_table.add_row("Sharpe (annualized)", f"[{sharpe_color}]{run.sharpe_ratio:.2f}[/{sharpe_color}]")
    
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


def _display_weight_comparison(new_run, old_run):
    """Show side-by-side comparison of two backtest runs (new vs old weights)."""
    from src.storage.database import DatabaseManager
    from src.analysis.backtest_report import BacktestReportGenerator

    db = DatabaseManager()
    gen = BacktestReportGenerator(db)

    def _summary(run):
        r = gen.generate_report(run.id)["summary"]
        return r

    ns = _summary(new_run)
    os_ = _summary(old_run)

    separator = "━" * 55
    console.print(f"\n[dim]{separator}[/dim]")
    console.print("[bold]Weight Comparison — New (35/28/25/12) vs Old (25/25/25/25)[/bold]")
    console.print(f"[dim]{new_run.index_name.upper()} | {new_run.period} | Hold: {new_run.holding_days}d | Min conf: {new_run.min_confidence}[/dim]")
    console.print(f"[dim]{separator}[/dim]\n")

    t = Table(box=box.ROUNDED)
    t.add_column("Metric", style="cyan")
    t.add_column("New (35/28/25/12)", justify="right")
    t.add_column("Old (25/25/25/25)", justify="right")
    t.add_column("Delta", justify="right")

    def _delta(new_val, old_val, higher_is_better=True, fmt="{:+.1f}"):
        diff = new_val - old_val
        better = (diff > 0) == higher_is_better
        color = "green" if better else "red"
        return f"[{color}]{fmt.format(diff)}[/{color}]"

    t.add_row("Total signals",
              str(ns["total"]), str(os_["total"]),
              _delta(ns["total"], os_["total"], fmt="{:+d}"))
    t.add_row("Win rate",
              f"{ns['win_rate']:.1f}%", f"{os_['win_rate']:.1f}%",
              _delta(ns["win_rate"], os_["win_rate"]))
    t.add_row("Avg return (wins)",
              f"+{ns['avg_return']:.2f}%", f"+{os_['avg_return']:.2f}%",
              _delta(ns["avg_return"], os_["avg_return"]))
    t.add_row("Avg loss (losses)",
              f"{ns['avg_loss']:.2f}%", f"{os_['avg_loss']:.2f}%",
              _delta(ns["avg_loss"], os_["avg_loss"], higher_is_better=False))
    t.add_row("Risk/Reward",
              f"{ns['risk_reward']:.2f}", f"{os_['risk_reward']:.2f}",
              _delta(ns["risk_reward"], os_["risk_reward"]))

    console.print(t)
    console.print("[dim]Delta: green = new weights better, red = old weights better[/dim]")
    console.print(f"\n[dim]Full reports: btst backtest --report --run-id {new_run.id} (new)[/dim]")
    console.print(f"[dim]              btst backtest --report --run-id {old_run.id} (old)[/dim]\n")


@cli.command(name="announcements")
def announcements():
    """Show today's NSE bulk and block deals — institutional activity.

    Bulk deals: ≥0.5% of equity traded by a single client in one day.
    Block deals: large negotiated trades (off-market window, 8:45–9:00am).

    BUY signals with institutional activity are flagged ★ in btst scan.

    Examples:
      btst announcements
    """
    from src.market.bulk_deals import fetch_deals

    utils.print_banner()
    console.print("[dim]Fetching bulk/block deals...[/dim]\n")

    deals = fetch_deals()
    today = deals.as_of or "today"

    if not deals.bulk and not deals.block:
        console.print(f"[dim]No bulk or block deals found for {today}. Market may be closed or data not yet published.[/dim]")
        return

    def _render(items, title):
        if not items:
            console.print(f"[dim]No {title} today.[/dim]")
            return
        t = Table(title=f"{title} — {today}", box=box.ROUNDED)
        t.add_column("Symbol", style="cyan", no_wrap=True)
        t.add_column("Client", no_wrap=True)
        t.add_column("Side", justify="center", style="bold")
        t.add_column("Qty", justify="right")
        t.add_column("Price", justify="right")
        t.add_column("Value ₹Cr", justify="right")
        for d in items:
            side_color = "green" if d.buy_sell == "BUY" else "red"
            value_cr = round(d.qty * d.price / 1e7, 2)
            t.add_row(
                d.symbol,
                d.client_name[:35],
                f"[{side_color}]{d.buy_sell}[/{side_color}]",
                f"{d.qty:,}",
                f"₹{d.price:.2f}",
                f"₹{value_cr:.1f}Cr",
            )
        console.print(t)

    _render(deals.bulk, "Bulk Deals")
    console.print()
    _render(deals.block, "Block Deals")

    buys = deals.all_buy_symbols()
    if buys:
        console.print(f"\n[dim]Institutional BUY activity: {', '.join(sorted(buys))}[/dim]")
        console.print(f"[dim]These stocks flagged ★ in btst scan if they appear as BUY signals.[/dim]")
    console.print()


@cli.command(name="sector-rotation")
def sector_rotation():
    """Show NSE sector momentum — which sectors are gaining/losing institutional money.

    Fetches fresh data once per day (daily cache). Run anytime to see where
    institutional money is rotating. Helps pick stocks in tailwind sectors.

    Examples:
      btst sector-rotation
    """
    from datetime import date as date_type
    from src.market.sector_strength import fetch_sector_rotation

    utils.print_banner()
    console.print("[dim]Loading sector rotation data...[/dim]\n")

    sectors = fetch_sector_rotation()
    if not sectors:
        console.print("[yellow]Could not fetch sector data.[/yellow]")
        return

    today = date_type.today().strftime("%d %b %Y")
    table = Table(title=f"Sector Rotation — NSE Indices  ({today})", box=box.ROUNDED)
    table.add_column("Sector", style="cyan", no_wrap=True)
    table.add_column("Trend", justify="center", style="bold")
    table.add_column("1W%", justify="right")
    table.add_column("1M%", justify="right")
    table.add_column("vs Nifty", justify="right")

    for s in sectors:
        trend = s["trend"]
        trend_color = {"strong": "green", "neutral": "yellow", "weak": "red"}.get(trend, "dim")
        trend_display = f"[{trend_color}]{trend.upper()}[/{trend_color}]"

        def _fmt(val):
            if val is None:
                return "[dim]N/A[/dim]"
            color = "green" if val >= 0.5 else "red" if val <= -0.5 else "dim"
            return f"[{color}]{val:+.1f}%[/{color}]"

        table.add_row(
            s["label"],
            trend_display,
            _fmt(s.get("week_pct")),
            _fmt(s.get("month_pct")),
            _fmt(s.get("vs_nifty_1w")),
        )

    console.print(table)

    strong = [s["label"] for s in sectors if s["trend"] == "strong"]
    weak   = [s["label"] for s in sectors if s["trend"] == "weak"]

    if strong:
        console.print(f"[green]Strong:[/green] {', '.join(strong)} — favour stocks in these sectors")
    if weak:
        console.print(f"[red]Weak:[/red]   {', '.join(weak)} — avoid new entries")
    console.print()