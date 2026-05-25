"""Outcome logging commands."""

import click

from ._group import cli, console, accuracy_tracker


@cli.group()
def outcomes():
    """Log actual trade outcomes against tracked signals."""
    pass


@outcomes.command()
@click.argument("symbol")
@click.argument("entry", type=float)
@click.argument("exit_price", type=float, metavar="EXIT")
@click.argument("exit_date", type=click.DateTime(formats=["%Y-%m-%d"]))
@click.option(
    "--signal-date",
    type=click.DateTime(formats=["%Y-%m-%d"]),
    default=None,
    help="Signal date to disambiguate if multiple pending signals exist for symbol.",
)
def log(symbol, entry, exit_price, exit_date, signal_date):
    """Log actual trade outcome for a tracked signal.

    Finds the pending signal for SYMBOL, overrides entry with actual fill,
    records EXIT price at EXIT_DATE.

    Examples:\n
      btst outcomes log RELIANCE 1450 1490 2026-05-24\n
      btst outcomes log RELIANCE 1450 1490 2026-05-24 --signal-date 2026-05-20
    """
    sig_date = signal_date.date() if signal_date else None
    result = accuracy_tracker.log_outcome(
        symbol=symbol,
        entry_price=entry,
        exit_price=exit_price,
        exit_date=exit_date.date(),
        signal_date=sig_date,
    )

    if isinstance(result, str):
        console.print(f"[red]{result}[/red]")
        return

    color = "green" if result.outcome == "win" else "red" if result.outcome == "loss" else "dim"
    display = result.symbol.replace(".NS", "")
    console.print(
        f"[{color}]{display}: {result.outcome} ({result.actual_return_pct:+.2f}%) — {result.status}[/{color}]"
    )
    console.print(
        f"[dim]Entry {result.entry_price:.2f} → Exit {result.exit_price:.2f} on {result.exit_date}[/dim]"
    )
