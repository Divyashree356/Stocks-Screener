"""Market commands: regime, announcements, sector-rotation."""

import click
from rich.table import Table
from rich import box

from src.market.events_calendar import EventsCalendar
from src.analysis.market_regime import RegimeDetector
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