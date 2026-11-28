"""Shared helper functions for CLI."""

from typing import Optional

from rich.table import Table
from rich import box

import config
from src.storage.profile import UserProfile
from ._group import console


def check_setup() -> bool:
    """Check if user has completed setup."""
    profile = UserProfile()
    if not profile.is_setup():
        console.print("\n[yellow]💡 First time? Run setup to configure your capital:[/yellow]")
        console.print("   python main.py setup\n")
        return False
    return True


def _print_regime_header(regime: dict, min_confidence: int, upcoming_events: list = None, bull_bar: Optional[str] = None):
    """Print market regime context header before signals table."""
    regime_name = regime.get("regime", "unknown").upper()
    nifty_price = regime.get("nifty_price", 0)
    adx = regime.get("adx", 0)
    adjustment = regime.get("confidence_adjustment", 0)
    effective_threshold = min_confidence + adjustment

    color = {"BULL": "green", "BEAR": "red", "SIDEWAYS": "yellow"}.get(regime_name, "dim")
    nifty_str = f"{nifty_price:,.2f}" if nifty_price > 0 else "N/A"
    adx_str = f"{adx:.1f}" if adx > 0 else "N/A"

    if regime_name in ("SIDEWAYS", "BEAR", "UNKNOWN"):
        buy_conf   = config.RS_BUY_CONFIDENCE_SIDEWAYS  if regime_name != "BEAR" else config.RS_BUY_CONFIDENCE_BEAR
        watch_conf = config.RS_WATCH_CONFIDENCE_SIDEWAYS if regime_name != "BEAR" else config.RS_WATCH_CONFIDENCE_BEAR
        threshold_part = (
            f"  RS gate active (>+2%→BUY, >0%→WATCH)"
            f" | base confidence: {buy_conf} (BUY) · {watch_conf} (WATCH)"
        )
    elif bull_bar is not None:
        # Caller passes the screener's real BUY bar (per mode) — not min_confidence + adj
        threshold_part = f"  BUY bar: {bull_bar}"
    else:
        adj_str = f" (+{adjustment} {regime_name.lower()})" if adjustment != 0 else ""
        threshold_part = f"  threshold: {effective_threshold}{adj_str}"

    pcr = regime.get("pcr")
    pcr_adj = regime.get("pcr_adjustment", 0)
    pcr_part = ""
    if pcr is not None:
        pcr_color = "green" if pcr_adj < 0 else "red" if pcr_adj > 0 else "dim"
        pcr_part = f"  |  PCR: [{pcr_color}]{pcr:.2f}[/{pcr_color}]"

    console.print(f"\n[{color}]Market: {regime_name}[/]  |  Nifty: {nifty_str}  |  ADX: {adx_str}{threshold_part}{pcr_part}")

    if upcoming_events:
        for event in upcoming_events:
            console.print(f"[yellow]  {event['warning']}[/yellow]")

    console.print()


def _print_market_context(mctx, mode: str) -> None:
    """Print VIX + PCR market context banner for BTST/Swing modes."""
    from src.market.vix_pcr import MarketContext

    vix_str = f"{mctx.vix:.1f}" if mctx.vix is not None else "N/A"
    pcr_str = f"{mctx.pcr:.2f}" if mctx.pcr is not None else "N/A"

    vix_color = {"low": "green", "moderate": "yellow", "elevated": "red", "high": "red"}.get(mctx.vix_regime, "dim")
    pcr_color = {"favorable": "green", "neutral": "dim", "cautious": "yellow"}.get(mctx.pcr_sentiment, "dim")
    risk_color = {"LOW": "green", "MODERATE": "yellow", "HIGH": "red"}.get(mctx.overnight_risk, "dim")

    size_note = "  [red](size ×0.5)[/red]" if mctx.vix_size_multiplier < 1.0 else ""

    console.print(
        f"[bold]VIX:[/bold] [{vix_color}]{vix_str} ({mctx.vix_regime})[/{vix_color}]{size_note}"
        f"  |  [bold]PCR:[/bold] [{pcr_color}]{pcr_str} ({mctx.pcr_sentiment})[/{pcr_color}]"
        f"  |  Overnight risk: [{risk_color}]{mctx.overnight_risk}[/{risk_color}]"
    )
    if mctx.vix is not None and mctx.vix >= 25:
        console.print("[red]⚠ VIX > 25 — high overnight risk. Consider skipping BTST tonight.[/red]")
    console.print()


def _print_global_cues(gcues) -> None:
    """Print global market cues banner."""
    def _chg(val, label):
        if val is None:
            return f"{label}: [dim]N/A[/dim]"
        color = "green" if val >= 0.5 else "red" if val <= -0.5 else "dim"
        return f"{label}: [{color}]{val:+.1f}%[/{color}]"

    sent_color = {"bullish": "green", "mixed": "yellow", "bearish": "red"}.get(gcues.sentiment, "dim")

    parts = [
        _chg(gcues.sp500_change, "S&P"),
        _chg(gcues.nasdaq_change, "Nasdaq"),
        _chg(gcues.dow_change, "Dow"),
        _chg(gcues.nikkei_change, "Nikkei"),
        _chg(gcues.crude_change, "Crude"),
    ]
    if gcues.usdinr:
        parts.append(f"USD/INR: [dim]{gcues.usdinr:.1f}[/dim]")

    console.print("  ".join(parts) + f"  |  Global: [{sent_color}]{gcues.sentiment.upper()}[/{sent_color}]")

    warnings = []
    if gcues.gap_down_risk:
        warnings.append("⚠ US markets down — gap-down risk at open")
    if gcues.crude_elevated:
        warnings.append("⚠ Crude +2%+ — headwind for aviation/FMCG")
    if gcues.tech_selloff:
        warnings.append("⚠ Nasdaq -1%+ — IT stocks may open weak")
    for w in warnings:
        console.print(f"[yellow]{w}[/yellow]")
    if warnings:
        console.print()


def _print_gift_nifty(gnifty) -> None:
    """Print Nifty futures gap banner (BTST pre-market context)."""
    if gnifty.gap_pct is None:
        return

    gap_color = "green" if gnifty.gap_pct >= 0.2 else "red" if gnifty.gap_pct <= -0.2 else "dim"
    verdict_color = {"FAVORABLE": "green", "CAUTION": "red", "NEUTRAL": "dim"}.get(gnifty.verdict, "dim")

    fut_str = f"₹{gnifty.futures_price:,.0f}" if gnifty.futures_price else "N/A"
    prev_str = f"₹{gnifty.nifty_prev_close:,.0f}" if gnifty.nifty_prev_close else "N/A"

    console.print(
        f"Nifty Fut ({gnifty.contract}): {fut_str}  |  Prev close: {prev_str}"
        f"  |  Expected gap: [{gap_color}]{gnifty.gap_pct:+.2f}% ({gnifty.gap_direction})[/{gap_color}]"
        f"  |  [{verdict_color}]{gnifty.verdict}[/{verdict_color}]"
    )
    if gnifty.gap_pct <= -0.5:
        console.print("[red]⚠ Large gap-down expected — consider selling at open rather than holding.[/red]")
    console.print()


def _display_signals_table(signals, position_data=None, effective_threshold=None, is_bear_market=False, min_confidence=None, allocation_data=None, bulk_buy_symbols=None):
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
    if allocation_data:
        table.add_column("Alloc%", justify="right")
    table.add_column("RS", justify="right")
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
        elif signal.signal_type == "WATCH":
            display_signal = "[yellow]WATCH[/yellow]"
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

        # RS display
        rs = getattr(signal, "rs_value", None)
        if rs is not None:
            rs_color = "green" if rs >= 2.0 else "yellow" if rs >= 0 else "red"
            rs_display = f"[{rs_color}]{rs:+.1f}%[/{rs_color}]"
        else:
            rs_display = "[dim]--[/dim]"

        display_symbol = signal.symbol.replace(".NS", "").replace(".BO", "")
        if bulk_buy_symbols and display_symbol in bulk_buy_symbols:
            display_symbol = f"[bold]{display_symbol}[/bold] [cyan]★[/cyan]"

        # Allocation % display
        alloc_cell = None
        if allocation_data:
            alloc_pct = allocation_data.get(signal.symbol) or allocation_data.get(display_symbol)
            if alloc_pct is not None:
                alloc_color = "green" if alloc_pct >= 25 else "yellow" if alloc_pct >= 15 else "dim"
                alloc_cell = f"[{alloc_color}]{alloc_pct:.0f}%[/{alloc_color}]"
            else:
                alloc_cell = "--"

        row = [
            display_symbol,
            display_signal,
            f"{signal.confidence}",
        ]
        if allocation_data:
            row.append(alloc_cell or "--")
        row += [
            rs_display,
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


def _display_add_more_table(add_more: list):
    """Display ADD MORE table for portfolio scan — (signal, position) pairs."""
    table = Table(box=box.SIMPLE_HEAVY, show_header=True, header_style="bold")
    table.add_column("Stock", style="bold")
    table.add_column("Entry", justify="right")
    table.add_column("Current", justify="right")
    table.add_column("P&L", justify="right")
    table.add_column("Confidence", justify="center")
    table.add_column("Target", justify="right")
    table.add_column("Stop", justify="right")
    table.add_column("Holding", justify="center")

    for signal, pos in add_more:
        pnl_pct = ((signal.current_price - pos.entry_price) / pos.entry_price) * 100
        pnl_display = f"[green]+{pnl_pct:.1f}%[/green]"

        target = f"₹{signal.suggested_target:.0f}" if signal.suggested_target else "--"
        stop = f"₹{signal.suggested_stop_loss:.0f}" if signal.suggested_stop_loss else "--"

        conf_color = "green" if signal.confidence >= 80 else "yellow"
        conf_display = f"[{conf_color}]{signal.confidence}[/{conf_color}]"

        symbol = signal.symbol.replace(".NS", "").replace(".BO", "")
        holding = f"{signal.holding_period_days}d"

        table.add_row(
            symbol,
            f"₹{pos.entry_price:.0f}",
            f"₹{signal.current_price:.0f}",
            pnl_display,
            conf_display,
            target,
            stop,
            holding,
        )

    console.print(table)