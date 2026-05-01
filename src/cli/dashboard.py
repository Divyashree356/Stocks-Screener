"""Dashboard command."""

from datetime import datetime

import yfinance as yf
import click
from rich.table import Table
from rich import box

from src.analysis.market_regime import RegimeDetector
from src.market.events_calendar import EventsCalendar
from src.analysis.accuracy_tracker import AccuracyTracker
from src.trading.position_tracker import PositionTracker
from src.storage.profile import UserProfile
from src import helpers as utils
from ._group import cli, console


def _get_nifty_snapshot() -> tuple[float, float]:
    """Fetch current Nifty price and day change %."""
    try:
        nifty = yf.Ticker("^NSEI")
        hist = nifty.history(period="5d")
        if len(hist) >= 2:
            closes = hist['Close'].dropna()
            live = nifty.fast_info.last_price
            current = float(live if live and live > 0 else closes.iloc[-1])
            prev = float(closes.iloc[-2] if len(closes) >= 2 else closes.iloc[-1])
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
    try:
        from src.market.global_cues import fetch_global_cues
        from src.market.gift_nifty import fetch_gift_nifty
        from src.cli._helpers import _print_global_cues, _print_gift_nifty
        _gcues = fetch_global_cues()
        _print_global_cues(_gcues)
        _print_gift_nifty(fetch_gift_nifty())
    except Exception:
        pass
    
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