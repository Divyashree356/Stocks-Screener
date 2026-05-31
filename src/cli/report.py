"""Performance report command — unified live + sim trade analysis."""

import json

import click
from rich import box
from rich.table import Table

from src import helpers as utils
from src.storage.database import get_db
from ._group import cli, console, accuracy_tracker


def _parse_scores(row: dict) -> dict:
    cs = row.get("component_scores") or {}
    if isinstance(cs, str):
        try:
            cs = json.loads(cs)
        except Exception:
            cs = {}
    return cs


def _infer_mode(row: dict) -> str:
    if row.get("mode"):
        return row["mode"]
    days = row.get("holding_days") or 0
    if days <= 5:
        return "btst"
    elif days <= 15:
        return "swing"
    return "long"


def _signal_record_to_dict(sig) -> dict:
    cs = sig.component_scores or {}
    return {
        "symbol": sig.symbol,
        "signal_date": str(sig.signal_date) if sig.signal_date else None,
        "entry_price": sig.entry_price,
        "exit_price": getattr(sig, "exit_price", None),
        "exit_date": str(sig.exit_date) if getattr(sig, "exit_date", None) else None,
        "actual_return_pct": sig.actual_return_pct,
        "outcome": sig.outcome,
        "holding_days": sig.holding_days,
        "confidence_score": sig.confidence_score,
        "component_scores": cs,
        "market_regime": sig.market_regime,
        "mode": sig.mode,
        "status": sig.status,
        "source": "live",
    }


def _compute_breakdown(rows: list) -> dict:
    def _stats(group):
        if not group:
            return None
        wins = [r for r in group if r.get("outcome") == "win"]
        losses = [r for r in group if r.get("outcome") == "loss"]
        avg_ret = sum(r.get("actual_return_pct") or 0 for r in group) / len(group)
        return {
            "count": len(group),
            "wins": len(wins),
            "losses": len(losses),
            "win_rate": len(wins) / len(group) * 100,
            "avg_return": avg_ret,
        }

    def _tier(days):
        if not days:
            return "unknown"
        if days <= 5:
            return "short (1-5d)"
        elif days <= 15:
            return "medium (6-15d)"
        return "long (16-30d)"

    def _band(conf):
        if not conf:
            return "unknown"
        if conf >= 95:
            return "95+"
        elif conf >= 85:
            return "85-94"
        elif conf >= 75:
            return "75-84"
        return "<75"

    by_tier: dict = {}
    by_regime: dict = {}
    by_band: dict = {}
    by_mode: dict = {}

    for r in rows:
        by_tier.setdefault(_tier(r.get("holding_days")), []).append(r)
        by_regime.setdefault(r.get("market_regime") or "unknown", []).append(r)
        by_band.setdefault(_band(r.get("confidence_score")), []).append(r)
        by_mode.setdefault(_infer_mode(r), []).append(r)

    return {
        "by_tier": {k: _stats(v) for k, v in sorted(by_tier.items())},
        "by_regime": {k: _stats(v) for k, v in sorted(by_regime.items())},
        "by_band": {k: _stats(v) for k, v in sorted(by_band.items(), reverse=True)},
        "by_mode": {k: _stats(v) for k, v in sorted(by_mode.items())},
    }


def _compute_correlation(rows: list) -> dict:
    wins = [r for r in rows if r.get("outcome") == "win"]
    losses = [r for r in rows if r.get("outcome") == "loss"]

    def _avg(group, key):
        vals = [_parse_scores(r).get(key) for r in group]
        vals = [v for v in vals if v is not None]
        return round(sum(vals) / len(vals), 2) if vals else 0.0

    def _avg_vol(group):
        result = []
        for r in group:
            cs = _parse_scores(r)
            if cs.get("volume") is not None:
                result.append(cs["volume"])
            else:
                result.append(cs.get("volume_spike", 0) + cs.get("volume_accum", 0) + cs.get("delivery", 0))
        return round(sum(result) / len(result), 2) if result else 0.0

    def _signal_str(w, l):
        diff = w - l
        if diff > 1:
            return "↑ winners score higher"
        elif diff < -1:
            return "↓ losses score higher"
        return "→ neutral"

    vol_w, vol_l = _avg_vol(wins), _avg_vol(losses)
    out: dict = {
        "volume": {
            "wins_avg": vol_w,
            "losses_avg": vol_l,
            "signal": _signal_str(vol_w, vol_l),
            "detail": {
                "spike_w": _avg(wins, "volume_spike"),
                "spike_l": _avg(losses, "volume_spike"),
                "accum_w": _avg(wins, "volume_accum"),
                "accum_l": _avg(losses, "volume_accum"),
                "delivery_w": _avg(wins, "delivery"),
                "delivery_l": _avg(losses, "delivery"),
            },
        }
    }
    for comp in ("momentum", "technical", "pattern"):
        w_avg, l_avg = _avg(wins, comp), _avg(losses, comp)
        out[comp] = {"wins_avg": w_avg, "losses_avg": l_avg, "signal": _signal_str(w_avg, l_avg)}
    return out


@cli.command(name="report")
@click.option(
    "--source",
    default="all",
    type=click.Choice(["live", "sim", "all"]),
    show_default=True,
    help="Trade source: live signals, simulation, or both",
)
@click.option(
    "--mode", "-m",
    default="all",
    type=click.Choice(["btst", "swing", "long", "all"]),
    show_default=True,
    help="Filter by signal mode",
)
@click.option(
    "--scoring-version", "-v",
    default=None,
    type=int,
    help="Filter sim trades by scoring version (e.g. --scoring-version 32)",
)
def report(source: str, mode: str, scoring_version: int) -> None:
    """Performance report — summary, breakdowns, trade log, component correlation.

    Examples:
      btst report
      btst report --source sim --mode swing
      btst report --source sim --scoring-version 32
      btst report --source live
    """
    utils.print_banner()

    # --- load live signals ---
    live_rows: list = []
    if source in ("live", "all"):
        accuracy_tracker.update_outcomes()
        resolved = accuracy_tracker.get_resolved_signals()
        if mode != "all":
            resolved = [
                s for s in resolved
                if (s.mode or _infer_mode({"holding_days": s.holding_days})) == mode
            ]
        live_rows = [_signal_record_to_dict(s) for s in resolved]

    # --- load sim signals ---
    sim_rows: list = []
    if source in ("sim", "all"):
        conn = get_db()
        try:
            mode_clause = "AND mode = ?" if mode != "all" else ""
            ver_clause = "AND scoring_version = ?" if scoring_version is not None else ""
            params: list = ["simulation"]
            if mode != "all":
                params.append(mode)
            if scoring_version is not None:
                params.append(scoring_version)
            rows = conn.execute(
                f"SELECT * FROM signal_records "
                f"WHERE source = ? AND status != 'pending' {mode_clause} {ver_clause}",
                params,
            ).fetchall()
            for row in rows:
                d = dict(row)
                if isinstance(d.get("component_scores"), str):
                    try:
                        d["component_scores"] = json.loads(d["component_scores"])
                    except Exception:
                        d["component_scores"] = {}
                sim_rows.append(d)
        except Exception as e:
            console.print(f"[yellow]Warning: could not load sim trades from DB: {e}[/yellow]")
        finally:
            conn.close()

    all_rows = live_rows + sim_rows
    if not all_rows:
        label = {"live": "live", "sim": "simulation", "all": "any source"}[source]
        console.print(f"[dim]No resolved trades found for {label}. Run `btst scan` or `btst simulate`.[/dim]")
        return

    wins = [r for r in all_rows if r.get("outcome") == "win"]
    losses = [r for r in all_rows if r.get("outcome") == "loss"]
    total = len(all_rows)
    win_rate = len(wins) / total * 100
    avg_win = sum(r.get("actual_return_pct") or 0 for r in wins) / len(wins) if wins else 0.0
    avg_loss = sum(r.get("actual_return_pct") or 0 for r in losses) / len(losses) if losses else 0.0
    avg_ret = sum(r.get("actual_return_pct") or 0 for r in all_rows) / total

    source_label = {"live": "live", "sim": "simulation", "all": "all sources"}[source]
    mode_label = f" · {mode}" if mode != "all" else ""
    ver_label = f" · v{scoring_version}" if scoring_version is not None else ""
    sep = "━" * 60

    # ── Section 1: Summary ──────────────────────────────────────
    console.print(f"\n[bold]Report — {source_label}{mode_label}{ver_label}[/bold]")
    console.print(f"[dim]{sep}[/dim]")

    stats_table = Table(box=box.SIMPLE, show_header=False)
    stats_table.add_column("Metric", style="cyan")
    stats_table.add_column("Value", justify="right")
    stats_table.add_row("Total trades", str(total))
    if live_rows and sim_rows:
        stats_table.add_row("  Live", str(len(live_rows)))
        stats_table.add_row("  Simulation", str(len(sim_rows)))
    wr_color = "green" if win_rate >= 50 else "red"
    stats_table.add_row("Win rate", f"[{wr_color}]{win_rate:.1f}%[/{wr_color}]")
    stats_table.add_row("Avg win", f"[green]{avg_win:+.2f}%[/green]")
    stats_table.add_row("Avg loss", f"[red]{avg_loss:+.2f}%[/red]")
    ret_color = "green" if avg_ret >= 0 else "red"
    stats_table.add_row("Avg return", f"[{ret_color}]{avg_ret:+.2f}%[/{ret_color}]")
    console.print(stats_table)

    # ── Section 2: Breakdowns ───────────────────────────────────
    breakdown = _compute_breakdown(all_rows)

    def _breakdown_table(title: str, data: dict) -> Table:
        t = Table(title=title, box=box.SIMPLE, show_header=True)
        t.add_column("Group", style="cyan")
        t.add_column("Trades", justify="right")
        t.add_column("Win Rate", justify="right")
        t.add_column("Avg Return", justify="right")
        t.add_column("W / L", justify="right")
        for grp, stats in data.items():
            if not stats:
                continue
            wr_col = "green" if stats["win_rate"] >= 50 else "red"
            ret_col = "green" if stats["avg_return"] >= 0 else "red"
            t.add_row(
                grp,
                str(stats["count"]),
                f"[{wr_col}]{stats['win_rate']:.0f}%[/{wr_col}]",
                f"[{ret_col}]{stats['avg_return']:+.2f}%[/{ret_col}]",
                f"{stats['wins']}W / {stats['losses']}L",
            )
        return t

    console.print()
    console.print(_breakdown_table("By Mode", breakdown["by_mode"]))
    console.print(_breakdown_table("By Tier", breakdown["by_tier"]))
    console.print(_breakdown_table("By Regime", breakdown["by_regime"]))
    console.print(_breakdown_table("By Confidence Band", breakdown["by_band"]))

    # ── Section 3: Trade log ────────────────────────────────────
    sorted_rows = sorted(all_rows, key=lambda r: r.get("exit_date") or "", reverse=True)
    display_rows = sorted_rows[:60]
    has_scores = any(_parse_scores(r) for r in display_rows)

    trade_table = Table(
        title=f"Trade Log (latest {len(display_rows)} of {total})",
        box=box.ROUNDED,
    )
    trade_table.add_column("Symbol", style="cyan")
    trade_table.add_column("Mode", justify="center")
    trade_table.add_column("Entry", justify="right")
    trade_table.add_column("Exit", justify="right")
    trade_table.add_column("P&L", justify="right")
    trade_table.add_column("Held", justify="center")
    trade_table.add_column("Conf", justify="center")
    trade_table.add_column("Regime", style="dim")
    if has_scores:
        trade_table.add_column("V", justify="center", style="dim")
        trade_table.add_column("M", justify="center", style="dim")
        trade_table.add_column("T", justify="center", style="dim")
        trade_table.add_column("P", justify="center", style="dim")
    trade_table.add_column("Src", style="dim")

    for r in display_rows:
        ret = r.get("actual_return_pct")
        pnl_color = "green" if (ret or 0) > 0 else "red"
        row = [
            (r.get("symbol") or "").replace(".NS", ""),
            _infer_mode(r),
            f"₹{r['entry_price']:.2f}" if r.get("entry_price") else "--",
            f"₹{r['exit_price']:.2f}" if r.get("exit_price") else "--",
            f"[{pnl_color}]{ret:+.2f}%[/{pnl_color}]" if ret is not None else "--",
            f"{r.get('holding_days', '?')}d",
            str(r.get("confidence_score") or "--"),
            r.get("market_regime") or "--",
        ]
        if has_scores:
            cs = _parse_scores(r)
            row += [
                str(cs.get("volume", "—")),
                str(cs.get("momentum", "—")),
                str(cs.get("technical", "—")),
                str(cs.get("pattern", "—")),
            ]
        row.append("sim" if r.get("source") == "simulation" else "live")
        trade_table.add_row(*row)

    console.print()
    console.print(trade_table)
    if has_scores:
        console.print("[dim]V=Volume  M=Momentum  T=Technical  P=Pattern[/dim]")

    # ── Section 4: Component correlation ───────────────────────
    scored_rows = [r for r in all_rows if _parse_scores(r)]
    if len(scored_rows) >= 10:
        corr = _compute_correlation(scored_rows)
        corr_table = Table(title="Component → Win Correlation", box=box.SIMPLE)
        corr_table.add_column("Component", style="cyan")
        corr_table.add_column("Wins avg", justify="right")
        corr_table.add_column("Losses avg", justify="right")
        corr_table.add_column("Signal")
        for comp, data in corr.items():
            sig = data["signal"]
            sig_color = "green" if "↑" in sig else "red" if "↓" in sig else "dim"
            sig_str = f"[{sig_color}]{sig}[/{sig_color}]"
            if comp == "volume" and "detail" in data:
                d = data["detail"]
                sig_str += (
                    f"  [dim](spike {d['spike_w']:.1f}/{d['spike_l']:.1f}"
                    f" | accum {d['accum_w']:.1f}/{d['accum_l']:.1f}"
                    f" | delivery {d['delivery_w']:.1f}/{d['delivery_l']:.1f})[/dim]"
                )
            corr_table.add_row(
                comp.capitalize(),
                f"{data['wins_avg']:.1f}",
                f"{data['losses_avg']:.1f}",
                sig_str,
            )
        console.print()
        console.print(corr_table)
    elif scored_rows:
        console.print(
            f"\n[dim]Component correlation needs 10 scored trades — {len(scored_rows)} so far.[/dim]"
        )
    else:
        console.print("\n[dim]No component scores available yet.[/dim]")
