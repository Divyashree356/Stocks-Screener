"""Hypothesis checker — validates algo weak-spot hypotheses against backtest data.

Two hypotheses:
  H1 — Graduated ADX: are signals at ADX 20-26 (sideways-penalised) actually profitable?
  H2 — SL tightness: do losses cluster on trades where SL was within 1 ATR of entry?

Usage:
  btst hypothesis --run-id <id>
  btst hypothesis --run-id <id> --latest   # use most recent run
"""

from __future__ import annotations

from typing import List, Optional
from src.storage.database import DatabaseManager
from src.core.models.signals import BacktestSignal


def _win_rate(signals: List[BacktestSignal]) -> float:
    completed = [s for s in signals if s.outcome in ("win", "loss")]
    if not completed:
        return 0.0
    return len([s for s in completed if s.outcome == "win"]) / len(completed) * 100


def _avg_return(signals: List[BacktestSignal]) -> Optional[float]:
    vals = [s.actual_return_pct for s in signals if s.actual_return_pct is not None]
    return round(sum(vals) / len(vals), 2) if vals else None


def _fmt(val: Optional[float], suffix: str = "") -> str:
    return f"{val:.1f}{suffix}" if val is not None else "—"


def check_adx_hypothesis(signals: List[BacktestSignal]) -> None:
    """H1: Win rate by ADX band — are sideways-range stocks (ADX 20-26) profitable?"""
    from rich.console import Console
    from rich.table import Table
    from rich import box

    console = Console()

    bands = [
        ("<20",   lambda a: a < 20),
        ("20-25", lambda a: 20 <= a < 25),
        ("25-30", lambda a: 25 <= a < 30),
        ("≥30",   lambda a: a >= 30),
    ]

    has_data = [s for s in signals if s.adx_at_signal is not None]
    if not has_data:
        console.print("[yellow]No ADX data in this backtest run. Re-run btst backtest to populate.[/yellow]")
        return

    console.print("\n[bold]H1 — ADX Band Win Rates[/bold]")
    console.print("[dim]Sideways regime penalty fires at ADX < 25. Are ADX 20-25 signals actually losing?[/dim]\n")

    table = Table(box=box.SIMPLE_HEAVY)
    table.add_column("ADX Band", style="bold")
    table.add_column("Signals", justify="right")
    table.add_column("Win Rate", justify="right")
    table.add_column("Avg Return", justify="right")
    table.add_column("Verdict", justify="left")

    overall_wr = _win_rate([s for s in signals if s.outcome in ("win", "loss")])

    for label, pred in bands:
        bucket = [s for s in has_data if pred(s.adx_at_signal)]
        completed = [s for s in bucket if s.outcome in ("win", "loss")]
        wr = _win_rate(bucket)
        avg_r = _avg_return(completed)

        if not completed:
            verdict = "[dim]no data[/dim]"
        elif label == "20-25":
            diff = wr - overall_wr
            if diff > 5:
                verdict = f"[green]outperforms overall by +{diff:.1f}% → graduated scoring worth it[/green]"
            elif diff < -5:
                verdict = f"[red]underperforms by {diff:.1f}% → penalty is correct[/red]"
            else:
                verdict = f"[yellow]inline with overall (Δ{diff:+.1f}%) → inconclusive[/yellow]"
        else:
            verdict = ""

        wr_color = "green" if wr >= overall_wr else "red"
        table.add_row(
            label,
            str(len(completed)),
            f"[{wr_color}]{wr:.1f}%[/{wr_color}]" if completed else "—",
            _fmt(avg_r, "%"),
            verdict,
        )

    table.add_section()
    table.add_row("Overall", str(len([s for s in signals if s.outcome in ("win","loss")])), f"{overall_wr:.1f}%", "", "")
    console.print(table)


def check_sl_hypothesis(signals: List[BacktestSignal]) -> None:
    """H2: Of stopped-out losses, how many had SL within 1 ATR of entry (noise-zone stop)?

    Split by tier: short (1-5d) uses day's-low SL (tight by design, not a bug);
    medium/long (6+d) uses ATR×1.5 — tight here means the cap fired (the bug we fixed).
    """
    from rich.console import Console
    from rich.table import Table
    from rich import box

    console = Console()

    losses = [s for s in signals if s.outcome == "loss"]
    if not losses:
        console.print("[yellow]No losses found in this backtest run.[/yellow]")
        return

    has_atr = [s for s in losses if s.atr_pct_at_signal is not None]
    if not has_atr:
        console.print("[yellow]No ATR data in this backtest run. Re-run btst backtest to populate.[/yellow]")
        return

    console.print("\n[bold]H2 — Stop Loss Tightness (by tier)[/bold]")
    console.print("[dim]Tight = SL dist < 1× ATR. Short tier: day's-low SL — tight is expected. Medium/long: ATR×1.5 — tight means cap fired.[/dim]\n")

    def _avg_sl_dist(bucket):
        vals = [(s.entry_price - s.stop_loss) / s.entry_price * 100 for s in bucket]
        return round(sum(vals) / len(vals), 2) if vals else None

    def _avg_atr(bucket):
        vals = [s.atr_pct_at_signal for s in bucket if s.atr_pct_at_signal]
        return round(sum(vals) / len(vals), 2) if vals else None

    def _render_tier(label: str, bucket: List[BacktestSignal], expected_tight: bool) -> None:
        if not bucket:
            console.print(f"[dim]{label}: no data[/dim]")
            return

        tight, normal = [], []
        for s in bucket:
            sl_dist_pct = (s.entry_price - s.stop_loss) / s.entry_price * 100
            # 0.05% tolerance: SL rounded to 2dp, ATR to 3dp — exact floor = tiny false positive
            if sl_dist_pct < s.atr_pct_at_signal - 0.05:
                tight.append(s)
            else:
                normal.append(s)

        tight_pct = len(tight) / len(bucket) * 100

        table = Table(title=label, box=box.SIMPLE_HEAVY, title_style="bold")
        table.add_column("SL Type", style="bold")
        table.add_column("Losses", justify="right")
        table.add_column("% of losses", justify="right")
        table.add_column("Avg SL dist", justify="right")
        table.add_column("Avg ATR", justify="right")

        tight_color = "dim" if expected_tight else ("red" if tight_pct > 40 else "yellow" if tight_pct > 20 else "green")
        table.add_row(
            f"[{tight_color}]Tight (< 1× ATR)[/{tight_color}]",
            str(len(tight)),
            f"[{tight_color}]{tight_pct:.1f}%[/{tight_color}]",
            _fmt(_avg_sl_dist(tight), "%"),
            _fmt(_avg_atr(tight), "%"),
        )
        table.add_row(
            "Normal (≥ 1× ATR)",
            str(len(normal)),
            f"{100 - tight_pct:.1f}%",
            _fmt(_avg_sl_dist(normal), "%"),
            _fmt(_avg_atr(normal), "%"),
        )
        console.print(table)

        if expected_tight:
            console.print(f"[dim]Short tier: day's-low SL — tight stops expected when intraday range < ATR[/dim]")
        elif tight_pct > 40:
            console.print(f"[red]⚠ {tight_pct:.0f}% of medium/long losses had tight stops — ATR cap still firing[/red]")
        elif tight_pct > 20:
            console.print(f"[yellow]⚠ {tight_pct:.0f}% of medium/long losses had tight stops — borderline, monitor[/yellow]")
        else:
            console.print(f"[green]✓ Only {tight_pct:.0f}% of medium/long losses had tight stops — ATR floor fix working[/green]")
        console.print()

    short_losses  = [s for s in has_atr if s.holding_days is not None and s.holding_days <= 5]
    medlong_losses = [s for s in has_atr if s.holding_days is None or s.holding_days > 5]

    _render_tier("Short tier (1-5d) — day's-low SL", short_losses, expected_tight=True)
    _render_tier("Medium/Long tier (6+d) — ATR×1.5 SL", medlong_losses, expected_tight=False)


def run(run_id: Optional[str] = None, run_ids: Optional[str] = None, latest: Optional[int] = None) -> None:
    from rich.console import Console
    console = Console()

    db = DatabaseManager()
    db.initialize()
    conn = db.get_connection()

    if run_ids:
        id_list = [r.strip() for r in run_ids.split(",")]
    elif run_id:
        id_list = [run_id]
    elif latest:
        rows = conn.execute(
            "SELECT id FROM backtest_runs ORDER BY run_date DESC LIMIT ?",
            (latest,),
        ).fetchall()
        if not rows:
            console.print("[red]No backtest runs found. Run: btst backtest --indices nifty50,niftybank --period 6mo[/red]")
            conn.close()
            return
        id_list = [row["id"] for row in rows]
    else:
        rows = conn.execute(
            "SELECT id FROM backtest_runs ORDER BY run_date DESC LIMIT 1"
        ).fetchall()
        if not rows:
            console.print("[red]No backtest runs found. Run: btst backtest --indices nifty50,niftybank --period 6mo[/red]")
            conn.close()
            return
        id_list = [row["id"] for row in rows]

    conn.close()

    signals = []
    for rid in id_list:
        batch = db.get_backtest_signals(rid)
        signals.extend(batch)

    console.print(f"\n[bold blue]Hypothesis Checker — {len(id_list)} run(s)[/bold blue]")
    console.print(f"[dim]{len(signals)} total signals[/dim]")

    check_adx_hypothesis(signals)
    check_sl_hypothesis(signals)
