"""Compare two stocks side-by-side: technicals, scoring, fundamentals."""

import click
from rich.table import Table
from rich import box

import config
from src.core.screener import BTSTScreener
from src.analysis.fundamentals_fetcher import fetch_fundamentals
from ._group import cli, console


@cli.command()
@click.argument("symbol_a")
@click.argument("symbol_b")
@click.option("--mode", "-m", default="btst",
    type=click.Choice(["btst", "swing", "long", "auto"]),
    help="Scoring mode (default: btst)")
@click.option("--holding-days", "-d", default=None, type=int,
    help="Holding period override (1-30)")
def compare(symbol_a: str, symbol_b: str, mode: str, holding_days: int):
    """Side-by-side comparison of two stocks.

    Shows price, technicals, scoring breakdown, RS vs Nifty, and fundamentals.

    Examples:
      btst compare RELIANCE TCS
      btst compare HDFCBANK ICICIBANK --mode swing
    """
    days = holding_days or config.DEFAULT_HOLDING_PERIOD
    screener = BTSTScreener(holding_days=days, mode=mode)

    sym_a = symbol_a if symbol_a.endswith(".NS") else f"{symbol_a}.NS"
    sym_b = symbol_b if symbol_b.endswith(".NS") else f"{symbol_b}.NS"

    console.print(f"[blue]Fetching data for {symbol_a} vs {symbol_b}...[/blue]\n")

    result_a = screener.analyze_stock(sym_a)
    result_b = screener.analyze_stock(sym_b)

    if "error" in result_a:
        console.print(f"[red]{symbol_a}: {result_a['error']}[/red]")
        return
    if "error" in result_b:
        console.print(f"[red]{symbol_b}: {result_b['error']}[/red]")
        return

    fund_a = fetch_fundamentals(sym_a)
    fund_b = fetch_fundamentals(sym_b)

    sig_a = result_a.get("signal")
    sig_b = result_b.get("signal")
    ind_a = result_a.get("indicators", {})
    ind_b = result_b.get("indicators", {})
    stk_a = result_a.get("stock")
    stk_b = result_b.get("stock")

    label_a = symbol_a.upper()
    label_b = symbol_b.upper()

    t = Table(box=box.ROUNDED, show_header=True, header_style="bold")
    t.add_column("Metric", style="dim", width=22)
    t.add_column(label_a, justify="right", style="cyan", width=22)
    t.add_column(label_b, justify="right", style="magenta", width=22)

    def _sig_color(sig_type):
        return {"BUY": "green", "WATCH": "yellow", "HOLD": "dim", "AVOID": "red"}.get(sig_type or "", "dim")

    def _rsi_color(v):
        if v is None:
            return "dim"
        if v >= 70:
            return "red"
        if v <= 30:
            return "green"
        if 40 <= v <= 60:
            return "green"
        return "yellow"

    def _score_color(score, max_score):
        if score is None or max_score == 0:
            return "dim"
        pct = score / max_score
        if pct >= 0.7:
            return "green"
        if pct >= 0.4:
            return "yellow"
        return "red"

    def _fmt(val, fmt=".1f", suffix="", color=None):
        if val is None:
            s = "--"
        else:
            try:
                s = f"{val:{fmt}}{suffix}"
            except Exception:
                s = str(val)
        return f"[{color}]{s}[/{color}]" if color and val is not None else s

    def _price(stock):
        return stock.current_price if stock else None

    def _ind(ind, key):
        v = ind.get(key)
        return float(v) if v is not None else None

    # ── Price & Market Cap ────────────────────────────────────
    t.add_row("[bold]── Price & Market[/bold]", "", "")
    pa = _price(stk_a)
    pb = _price(stk_b)
    t.add_row("Current Price", _fmt(pa, ",.2f", "₹"), _fmt(pb, ",.2f", "₹"))
    t.add_row("Market Cap", stk_a.market_cap_category if stk_a else "--", stk_b.market_cap_category if stk_b else "--")

    # ── Signal ───────────────────────────────────────────────
    t.add_row("[bold]── Signal[/bold]", "", "")
    sig_type_a = sig_a.signal_type if sig_a else "N/A"
    sig_type_b = sig_b.signal_type if sig_b else "N/A"
    t.add_row(
        "Signal",
        f"[{_sig_color(sig_type_a)}]{sig_type_a}[/{_sig_color(sig_type_a)}]",
        f"[{_sig_color(sig_type_b)}]{sig_type_b}[/{_sig_color(sig_type_b)}]",
    )
    conf_a = sig_a.confidence if sig_a else None
    conf_b = sig_b.confidence if sig_b else None
    t.add_row("Confidence", _fmt(conf_a, "d", "/100"), _fmt(conf_b, "d", "/100"))

    rs_a = sig_a.rs_value if sig_a else None
    rs_b = sig_b.rs_value if sig_b else None
    rs_col_a = "green" if rs_a and rs_a >= 0 else "red"
    rs_col_b = "green" if rs_b and rs_b >= 0 else "red"
    t.add_row(
        "RS vs Nifty",
        f"[{rs_col_a}]{rs_a:+.1f}%[/{rs_col_a}]" if rs_a is not None else "--",
        f"[{rs_col_b}]{rs_b:+.1f}%[/{rs_col_b}]" if rs_b is not None else "--",
    )

    # ── Scoring Breakdown ─────────────────────────────────────
    # Derive effective mode from signal's actual holding days
    def _effective_mode(sig):
        h = (sig.suggested_holding_days or sig.holding_period_days or 1) if sig else 1
        if h <= 5:
            return "btst"
        if h <= 15:
            return "swing"
        return "long"

    _WEIGHTS = {
        "btst":  {"V": 35, "M": 25, "T": 28, "P": 12},
        "swing": {"V": 20, "M": 25, "T": 40, "P": 15},
        "long":  {"V": 15, "M": 25, "T": 35, "P": 25},
    }

    eff_a = _effective_mode(sig_a)
    eff_b = _effective_mode(sig_b)
    wa = _WEIGHTS[eff_a]
    wb = _WEIGHTS[eff_b]

    mode_label_a = eff_a.upper()
    mode_label_b = eff_b.upper()
    scoring_header = f"── Scoring ({mode_label_a} / {mode_label_b})" if eff_a != eff_b else f"── Scoring ({mode_label_a} weights)"
    t.add_row(f"[bold]{scoring_header}[/bold]", "", "")

    vs_a = sig_a.volume_score if sig_a else None
    vs_b = sig_b.volume_score if sig_b else None
    t.add_row(
        f"Volume    (/{wa['V']} | /{wb['V']})",
        f"[{_score_color(vs_a, wa['V'])}]{vs_a if vs_a is not None else '--'}[/{_score_color(vs_a, wa['V'])}]",
        f"[{_score_color(vs_b, wb['V'])}]{vs_b if vs_b is not None else '--'}[/{_score_color(vs_b, wb['V'])}]",
    )
    ms_a = sig_a.momentum_score if sig_a else None
    ms_b = sig_b.momentum_score if sig_b else None
    t.add_row(
        f"Momentum  (/{wa['M']} | /{wb['M']})",
        f"[{_score_color(ms_a, wa['M'])}]{ms_a if ms_a is not None else '--'}[/{_score_color(ms_a, wa['M'])}]",
        f"[{_score_color(ms_b, wb['M'])}]{ms_b if ms_b is not None else '--'}[/{_score_color(ms_b, wb['M'])}]",
    )
    ts_a = sig_a.technical_score if sig_a else None
    ts_b = sig_b.technical_score if sig_b else None
    t.add_row(
        f"Technical (/{wa['T']} | /{wb['T']})",
        f"[{_score_color(ts_a, wa['T'])}]{ts_a if ts_a is not None else '--'}[/{_score_color(ts_a, wa['T'])}]",
        f"[{_score_color(ts_b, wb['T'])}]{ts_b if ts_b is not None else '--'}[/{_score_color(ts_b, wb['T'])}]",
    )
    ps_a = sig_a.pattern_score if sig_a else None
    ps_b = sig_b.pattern_score if sig_b else None
    t.add_row(
        f"Pattern   (/{wa['P']} | /{wb['P']})",
        f"[{_score_color(ps_a, wa['P'])}]{ps_a if ps_a is not None else '--'}[/{_score_color(ps_a, wa['P'])}]",
        f"[{_score_color(ps_b, wb['P'])}]{ps_b if ps_b is not None else '--'}[/{_score_color(ps_b, wb['P'])}]",
    )

    # ── Key Indicators ────────────────────────────────────────
    t.add_row("[bold]── Technicals[/bold]", "", "")
    rsi_a = _ind(ind_a, "RSI_14")
    rsi_b = _ind(ind_b, "RSI_14")
    t.add_row(
        "RSI(14)",
        f"[{_rsi_color(rsi_a)}]{rsi_a:.1f}[/{_rsi_color(rsi_a)}]" if rsi_a else "--",
        f"[{_rsi_color(rsi_b)}]{rsi_b:.1f}[/{_rsi_color(rsi_b)}]" if rsi_b else "--",
    )
    adx_a = _ind(ind_a, "ADX")
    adx_b = _ind(ind_b, "ADX")
    adx_col_a = "green" if adx_a and adx_a >= 25 else "yellow" if adx_a and adx_a >= 20 else "red"
    adx_col_b = "green" if adx_b and adx_b >= 25 else "yellow" if adx_b and adx_b >= 20 else "red"
    t.add_row(
        "ADX",
        f"[{adx_col_a}]{adx_a:.1f}[/{adx_col_a}]" if adx_a else "--",
        f"[{adx_col_b}]{adx_b:.1f}[/{adx_col_b}]" if adx_b else "--",
    )
    macd_a = _ind(ind_a, "MACD")
    macd_b = _ind(ind_b, "MACD")
    macd_sig_a = _ind(ind_a, "MACD_Signal")
    macd_sig_b = _ind(ind_b, "MACD_Signal")
    macd_disp_a = f"{macd_a:.2f} / {macd_sig_a:.2f}" if macd_a is not None and macd_sig_a is not None else "--"
    macd_disp_b = f"{macd_b:.2f} / {macd_sig_b:.2f}" if macd_b is not None and macd_sig_b is not None else "--"
    t.add_row("MACD / Signal", macd_disp_a, macd_disp_b)

    # Delivery
    del_a = sig_a.delivery_percent if sig_a and sig_a.delivery_available else None
    del_b = sig_b.delivery_percent if sig_b and sig_b.delivery_available else None
    del_col_a = "green" if del_a and del_a >= 60 else "yellow" if del_a and del_a >= 40 else "red" if del_a else "dim"
    del_col_b = "green" if del_b and del_b >= 60 else "yellow" if del_b and del_b >= 40 else "red" if del_b else "dim"
    t.add_row(
        "Delivery %",
        f"[{del_col_a}]{del_a:.1f}%[/{del_col_a}]" if del_a else "[dim]N/A[/dim]",
        f"[{del_col_b}]{del_b:.1f}%[/{del_col_b}]" if del_b else "[dim]N/A[/dim]",
    )

    # SL / Target
    t.add_row("[bold]── Trade Setup[/bold]", "", "")
    if sig_a and sig_a.suggested_entry and sig_a.suggested_target and sig_a.suggested_entry > 0:
        tgt_pct_a = (sig_a.suggested_target - sig_a.suggested_entry) / sig_a.suggested_entry * 100
        sl_pct_a = (sig_a.suggested_entry - sig_a.suggested_stop_loss) / sig_a.suggested_entry * 100 if sig_a.suggested_stop_loss else 0
        rr_a = f"1:{sig_a.risk_reward_ratio:.1f}" if sig_a.risk_reward_ratio else "--"
    else:
        tgt_pct_a = sl_pct_a = None
        rr_a = "--"

    if sig_b and sig_b.suggested_entry and sig_b.suggested_target and sig_b.suggested_entry > 0:
        tgt_pct_b = (sig_b.suggested_target - sig_b.suggested_entry) / sig_b.suggested_entry * 100
        sl_pct_b = (sig_b.suggested_entry - sig_b.suggested_stop_loss) / sig_b.suggested_entry * 100 if sig_b.suggested_stop_loss else 0
        rr_b = f"1:{sig_b.risk_reward_ratio:.1f}" if sig_b.risk_reward_ratio else "--"
    else:
        tgt_pct_b = sl_pct_b = None
        rr_b = "--"

    t.add_row(
        "Target %",
        f"[green]+{tgt_pct_a:.1f}%[/green]" if tgt_pct_a else "--",
        f"[green]+{tgt_pct_b:.1f}%[/green]" if tgt_pct_b else "--",
    )
    t.add_row(
        "Stop Loss %",
        f"[red]-{sl_pct_a:.1f}%[/red]" if sl_pct_a else "--",
        f"[red]-{sl_pct_b:.1f}%[/red]" if sl_pct_b else "--",
    )
    t.add_row("R:R", rr_a, rr_b)

    # ── Fundamentals ──────────────────────────────────────────
    t.add_row("[bold]── Fundamentals[/bold]", "", "")
    fund_col_a = "green" if fund_a.score >= 4 else "yellow" if fund_a.score >= 2 else "red"
    fund_col_b = "green" if fund_b.score >= 4 else "yellow" if fund_b.score >= 2 else "red"
    t.add_row(
        "Score (/5)",
        f"[{fund_col_a}]{fund_a.score}/5[/{fund_col_a}]",
        f"[{fund_col_b}]{fund_b.score}/5[/{fund_col_b}]",
    )
    t.add_row("Detail", fund_a.detail or "--", fund_b.detail or "--")

    console.print(t)

    # ── Verdict ───────────────────────────────────────────────
    console.print()
    if conf_a is not None and conf_b is not None:
        winner = label_a if conf_a >= conf_b else label_b
        loser = label_b if conf_a >= conf_b else label_a
        diff = abs(conf_a - conf_b)
        if diff <= 3:
            console.print(f"[dim]Both stocks are comparable (confidence gap {diff}pts). Check RS and delivery to decide.[/dim]")
        else:
            console.print(f"[bold]{winner}[/bold] scores higher by {diff}pts confidence. Stronger setup vs {loser}.")
