"""Accuracy tracking commands."""

import click
from rich.table import Table
from rich import box

from src import helpers as utils
from ._group import cli, console, accuracy_tracker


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