"""Scanning commands: scan, analyze, stocks, simulate."""

from typing import Optional
from datetime import date, timedelta

import click
import pandas as pd
from yfinance.exceptions import YFRateLimitError

import config
from src.core.screener import BTSTScreener
from src.data.client import StockClient
from src.data import StockDataFetcher
from src.market.events_calendar import EventsCalendar
from src.trading.position_sizer import PositionSizer
from src.storage.profile import get_effective_capital, get_lookback_days
from src import helpers as utils
from src.trading.position_tracker import PositionTracker
from ._group import cli, console, accuracy_tracker
from ._helpers import _print_regime_header, _display_signals_table, _display_capital_summary, _display_add_more_table, _print_market_context, _print_global_cues, _print_gift_nifty


def _scan_fetch_kinds(mode: str) -> list:
    """Per-symbol fetches the bulk scan runs in parallel.

    Delivery is always fetched: it reads the bhavcopy DB (last completed trading day)
    first, so it is valid after market close too. It used to run only while the market
    was open — a leftover from the live-NSE-API era — which left evening/weekend scans
    scoring every stock with delivery=None.
    """
    kinds = ["stock", "earnings", "delivery"]
    if mode in ("long", "auto"):
        kinds.append("fundamentals")
    return kinds


def _delivery_warning(missing: list, total: int) -> Optional[str]:
    """Warning line for symbols scored without delivery data (None when nothing missing)."""
    if not missing:
        return None
    names = ", ".join(s.replace(".NS", "") for s in list(missing)[:5])
    extra = f" (+{len(missing) - 5} more)" if len(missing) > 5 else ""
    return f"ℹ Delivery data unavailable ({len(missing)}/{total}): {names}{extra}"



def _expected_last_bar(now_ist):
    """Thin wrapper — rule lives in market_hours.expected_last_bar (shared with screener)."""
    from src.market.market_hours import expected_last_bar
    return expected_last_bar(now_ist)


def _delivery_lag_line(lag_date) -> Optional[str]:
    """Info line when evening scan had to use the previous day's delivery (review fix #3)."""
    if lag_date is None:
        return None
    return (f"ℹ Delivery % from {lag_date.isoformat()} — today's NSE file isn't out yet "
            "(usually ~6–7pm IST). Re-scan later to match the tested setup.")


def _sizing_stop_pct(entry, stop, atr) -> Optional[float]:
    """Risk % used for position sizing (review fix #4). None = don't size.

    Dual-bar sets entry to the live price but keeps the tested stop, so the live price can sit
    right on (or under) the stop. Risk distance is never smaller than 1×ATR → a near-stop live
    price gives a SMALLER position, not the max. At/below stop → no size (setup broken today).
    """
    if not entry or not stop or entry <= 0:
        return 1.5  # old default when levels are missing
    if entry <= stop:
        return None
    risk = max(entry - stop, float(atr) if atr and atr > 0 else 0.0)
    return max(risk / entry * 100, 0.5)


def _scan_health_lines(skipped: list, total: int, last_bar, expected, regime: dict) -> list:
    """Warnings the scan always prints (P4-4e/f). Empty list = all healthy."""
    lines = []
    if skipped:
        names = ", ".join(s.replace(".NS", "") for s in list(skipped)[:5])
        extra = f" (+{len(skipped) - 5} more)" if len(skipped) > 5 else ""
        lines.append(f"⚠ No price history for {len(skipped)}/{total} stocks — not scored: {names}{extra}")
    if last_bar is not None and expected is not None and last_bar < expected:
        lines.append(
            f"⚠ Price data looks stale — newest bar {last_bar.isoformat()}, expected {expected.isoformat()}. "
            "Re-run with --fresh."
        )
    if (regime or {}).get("is_stale"):
        secs = regime.get("stale_seconds", -1)
        age = f"{secs // 60} min old" if secs and secs > 0 else "from disk cache"
        lines.append(f"⚠ Market regime is a cached fallback (Nifty fetch failed) — {age}")
    return lines

def _forming_lines(signals: list, top_n: int = 10) -> list:
    """FORMING list (P0-5): passes BUY only on today's live, unfinished bar.

    Shown, never hidden — but not a tested BUY. Confirm with an evening scan.
    """
    forming = sorted(
        (s for s in signals if getattr(s, "forming", False)),
        key=lambda s: s.forming_confidence or 0, reverse=True,
    )[:top_n]
    if not forming:
        return []
    lines = [f"FORMING ({len(forming)}) — passes BUY on today's live bar only. Confirm after 3:30pm:"]
    for s in forming:
        sym = s.symbol.replace(".NS", "").replace(".BO", "")
        fin = f"finished bar {s.confidence}" if s.scored_bar_date else "no finished-bar setup"
        lines.append(f"  {sym:<12} live {s.forming_confidence} · {fin} · ₹{s.current_price:.2f}")
    return lines


def _live_warning_lines(signals: list) -> list:
    """⚠ lines from today's live bar for shown BUYs (P0-5). Info only, never blocks."""
    out = []
    for s in signals:
        sym = s.symbol.replace(".NS", "").replace(".BO", "")
        for r in s.reasoning:
            if r.startswith("⚠"):
                out.append(f"  {sym:<12} {r}")
    return out


def _blocker_label(sig) -> str:
    """Why this stock is not a BUY/WATCH — the gate that forced HOLD."""
    if sig.signal_type in ("BUY", "WATCH"):
        return "—"
    joined = " ".join(sig.reasoning or []).lower()
    if "adx" in joined and "floor" in joined:
        return "ADX<floor"
    if "pullback guard" in joined:
        return "pullback-guard"
    if "trend too weak" in joined or "uptrend" in joined or "knife" in joined:
        return "knife-guard"
    if "sector weak" in joined or "skip until sector" in joined:
        return "sector-weak"
    # Must match the actual force-HOLD gate message (screener.py "Distribution
    # signal at resistance: ..."), not breadth.py's unrelated "broad distribution"
    # phrase — that collision used to mislabel almost every low-confidence stock.
    if "distribution signal at resistance" in joined:
        return "distribution"
    if "vix" in joined:
        return "VIX"
    if "earnings" in joined:
        return "earnings"
    if "breadth" in joined:
        return "breadth-weak"
    # No gate phrase → fell through on confidence/RS thresholds
    return "low conf/RS"


@cli.command()
@click.option('--symbols', '-s', help='Comma-separated stock symbols')
@click.option('--index', '-i', default=None, help='Single index (e.g. nifty50). If not provided, uses profile default_indices.')
@click.option('--indices', default=None, help='Comma-separated indices (e.g. nifty50,niftybank). Overrides profile default_indices.')
@click.option('--file', '-f', type=click.Path(), help='File with stock symbols')
@click.option('--watchlist', '-w', 'use_watchlist', is_flag=True, help='Scan from watchlist (uses per-symbol holding days)')
@click.option('--list', 'list_name', default=None, help='Watchlist list name to scan (use with --watchlist)')
@click.option('--min-confidence', '-c', default=None, type=int, help='Minimum confidence threshold (default: 70 for swing, 75 for btst/long)')
@click.option('--holding-days', '-d', default=None, type=int, help='Override holding period for all stocks (1-30)')
@click.option('--export', '-e', type=click.Path(), help='Export results to file')
@click.option('--format', 'export_format', type=click.Choice(['csv', 'json']), default='csv', help='Export format')
@click.option('--capital', '-C', default=None, type=float, help='Total trading capital in INR (e.g. 1000000 for ₹10L). Uses profile value if not provided.')
@click.option('--fresh', is_flag=True, help='Force fresh data fetch — bypasses cache')
@click.option('--exact-days', 'exact_days', is_flag=True, help='Use exactly the specified holding days (disables smart-days)')
@click.option('--top', 'top_n', default=5, type=int, help='Max results to show (default: 5)')
@click.option('--portfolio', '-p', default=None, help='Scan all open positions in a portfolio (e.g. divyashree-zerodha)')
@click.option('--mode', '-m', default=None, type=click.Choice(['btst', 'swing', 'long', 'auto']), help='Scan mode: btst (1-5d), swing (7-15d), long (20-30d), auto (best tier across all). Default: profile default_scan_mode.')
@click.option('--debug', is_flag=True, help='Show all stocks with confidence + RS values before filtering')
def scan(symbols: Optional[str], index: Optional[str], indices: Optional[str], file: Optional[str], use_watchlist: bool, list_name: Optional[str], min_confidence: Optional[int], holding_days: Optional[int], export: Optional[str], export_format: str, capital: Optional[float], fresh: bool, exact_days: bool, top_n: int, portfolio: Optional[str], mode: Optional[str], debug: bool):
    utils.print_banner()

    # Resolve mode from profile if not explicitly set
    if mode is None:
        from src.storage.profile import UserProfile
        mode = UserProfile().get_default_scan_mode()

    # Refresh full-market delivery history (1 HTTP call/day; 90-day backfill on first ever run)
    try:
        from src.data.delivery_history import bulk_refresh_delivery
        bulk_refresh_delivery()
    except Exception:
        pass

    # P4-5: cheap cache pruning each scan (no VACUUM — that's a manual one-off)
    try:
        from src.storage.database import run_housekeeping
        run_housekeeping(vacuum=False)
    except Exception:
        pass

    # Get effective capital from flag or profile
    effective_capital = get_effective_capital(capital)

    # Track whether user explicitly set --min-confidence
    user_set_confidence = min_confidence is not None

    # Apply mode-appropriate default threshold when user didn't explicitly set one
    if min_confidence is None:
        if mode == "swing":
            min_confidence = config.MIN_CONFIDENCE_SWING
        elif mode == "long":
            min_confidence = config.MIN_CONFIDENCE_LONG
        elif mode == "auto":
            min_confidence = min(config.MIN_CONFIDENCE_SWING, config.MIN_CONFIDENCE_LONG, config.MIN_CONFIDENCE_THRESHOLD)
        else:
            min_confidence = config.MIN_CONFIDENCE_THRESHOLD

    # holding_days default — mode-aware so requested_days aligns with the mode's tiers
    if holding_days is None:
        _mode_defaults = {"btst": 5, "swing": config.SWING_HOLD_DAYS, "long": 25, "auto": 30}
        holding_days = _mode_defaults.get(mode, config.DEFAULT_HOLDING_PERIOD)
    holding_days = max(1, min(holding_days, 30))

    # per-symbol holding days map (populated for watchlist mode)
    symbol_days: dict = {}

    client = StockClient()

    # Resolve which indices to scan
    portfolio_map: dict = {}  # symbol -> Position, populated when --portfolio used
    if portfolio:
        tracker = PositionTracker(portfolio=portfolio)
        open_pos = tracker.get_open_positions()
        if not open_pos:
            console.print(f"[yellow]No open positions in '{portfolio}' portfolio.[/yellow]")
            return
        from src.storage.profile import UserProfile
        lookback_days = get_lookback_days()
        default_holding_days = UserProfile().get("default_holding_days", config.DEFAULT_HOLDING_PERIOD)
        cutoff = date.today() - timedelta(days=lookback_days)
        recent_pos = [p for p in open_pos if p.entry_date >= cutoff]
        skipped = len(open_pos) - len(recent_pos)
        symbol_list = [p.symbol for p in recent_pos]
        portfolio_map = {p.symbol: p for p in recent_pos}
        # Per-symbol remaining holding days
        today = date.today()
        for p in recent_pos:
            days_held = (today - p.entry_date).days if p.entry_date else 0
            symbol_days[p.symbol] = max(1, default_holding_days - days_held)
        source_label = f"portfolio:{portfolio}"
        if skipped:
            console.print(f"[dim]Skipping {skipped} positions held > {lookback_days} days[/dim]")
        if not symbol_list:
            console.print(f"[yellow]All positions in '{portfolio}' are held > {lookback_days} days — nothing to scan.[/yellow]")
            return
    elif use_watchlist:
        utils.migrate_txt_to_json()
        if list_name:
            entries = utils.get_list_entries(list_name)
            source_label = f"watchlist:{list_name}"
        else:
            all_lists = utils.get_lists()
            entries = []
            for lst in all_lists:
                entries.extend(utils.get_list_entries(lst))
            source_label = "watchlist (all)"
        if not entries:
            console.print("[yellow]Watchlist is empty.[/yellow]")
            return
        symbol_list = [e["symbol"] for e in entries]
        # store per-symbol days; --holding-days overrides if provided explicitly
        for e in entries:
            symbol_days[e["symbol"]] = holding_days if holding_days != config.DEFAULT_HOLDING_PERIOD else e["days"]
    elif symbols:
        symbol_list = utils.parse_symbol_list(symbols)
        source_label = "custom symbols"
    elif file:
        symbol_list = utils.load_watchlist(file)
        source_label = f"file: {file}"
    elif indices:
        # Explicit --indices flag takes priority
        index_list = [i.strip() for i in indices.split(",")]
        all_symbols = []
        seen = set()
        for idx in index_list:
            idx_symbols = client.get_index_stocks(idx)
            for s in idx_symbols:
                if s not in seen:
                    seen.add(s)
                    all_symbols.append(s)
        symbol_list = all_symbols
        source_label = " | ".join(i.upper() for i in index_list)
    elif index:
        # Single --index flag
        symbol_list = client.get_index_stocks(index)
        source_label = index.upper()
    else:
        # Fall back to profile default_indices
        from src.storage.profile import UserProfile
        profile = UserProfile()
        default_indices = profile.get_default_indices()
        all_symbols = []
        seen = set()
        for idx in default_indices:
            idx_symbols = client.get_index_stocks(idx)
            for s in idx_symbols:
                if s not in seen:
                    seen.add(s)
                    all_symbols.append(s)
        symbol_list = all_symbols
        source_label = " | ".join(i.upper() for i in default_indices)
    
    if not symbol_list:
        console.print("[red]No symbols to scan. Use --symbols, --index, or --file option.[/red]")
        console.print("\n[dim]Available indices: nifty50, nifty100, niftynext50, niftybank, niftymidcap50, niftyit[/dim]")
        return
    
    # Display strategy info
    if use_watchlist:
        strategy = "Watchlist"
    elif exact_days:
        if holding_days == 1:
            strategy = "BTST"
        elif holding_days <= 5:
            strategy = f"Short swing ({holding_days}d)"
        else:
            strategy = f"Hold {holding_days}d"
    elif mode == "swing":
        strategy = "Swing (7-15d)"
    elif mode == "long":
        strategy = "Long (20-30d)"
    elif mode == "auto":
        strategy = "Auto (best tier)"
    else:
        strategy = "BTST (1-5d)"
    
    # Determine if we're using multiple indices for display
    index_count = 0
    if indices:
        index_count = len([i.strip() for i in indices.split(",")])
    elif not index and not symbols and not file:
        # Using profile default_indices
        from src.storage.profile import UserProfile
        profile = UserProfile()
        default_indices = profile.get_default_indices()
        index_count = len(default_indices)
    
    if index_count > 1:
        console.print(f"[blue]{source_label} | {strategy} | {len(symbol_list)} stocks (deduplicated)[/blue]\n")
    else:
        console.print(f"[blue]{source_label} | {strategy} | {len(symbol_list)} stocks[/blue]\n")
    
    screener = BTSTScreener(holding_days=holding_days or config.DEFAULT_HOLDING_PERIOD, mode=mode)

    # Get market regime for display.
    # --fresh: drop yfinance's own disk cache + bypass regime caches so the Nifty
    # header is the latest available bar (still ~15min delayed — yfinance limit).
    if fresh:
        from src.data.stock_fetcher import clear_yfinance_cache
        clear_yfinance_cache()
    regime = screener.get_market_regime(force_fresh=fresh)

    # Get upcoming events
    events_calendar = EventsCalendar()
    upcoming_events = events_calendar.get_upcoming_events(config.EVENTS_LOOKAHEAD_DAYS)

    # Real BUY bar comes from the screener's own threshold logic — the regime dict's
    # confidence_adjustment is display-only and never used for gating (it showed
    # "75 (-5 bull)" while swing actually needs 80 in bull).
    from src.core.scoring import holding_tier

    def _buy_bar(sig) -> int:
        """Confidence this signal needed for BUY (mirrors _determine_signal_type)."""
        rname = regime.get("regime", "unknown")
        if rname in ("sideways", "bear", "unknown"):
            bar = config.RS_BUY_CONFIDENCE_BEAR if rname in ("bear", "unknown") else config.RS_BUY_CONFIDENCE_SIDEWAYS
        else:
            eff_mode = screener._effective_mode(sig.holding_period_days) if mode == "auto" else mode
            bar = screener._compute_effective_threshold(
                rname, holding_tier(sig.holding_period_days), eff_mode,
                delivery_available=sig.delivery_available,
            )
        return max(bar, min_confidence) if user_set_confidence else bar

    def _bull_bar(m: str) -> int:
        bar = screener._compute_effective_threshold("bull", "long", m)
        return max(bar, min_confidence) if user_set_confidence else bar

    if mode == "auto":
        bull_bar_label = " · ".join(f"{m} {_bull_bar(m)}" for m in ("btst", "swing", "long"))
    else:
        bull_bar_label = str(_bull_bar(mode))

    # Display market regime header with events
    _print_regime_header(regime, min_confidence, upcoming_events, bull_bar=bull_bar_label)
    if fresh:
        console.print("[dim]--fresh: caches bypassed. Note: yfinance quotes are ~15min delayed — not real-time tick.[/dim]\n")

    # ── Regime-aware banner — no hard block, signals capped to WATCH in non-bull ─
    regime_name = regime.get("regime", "unknown")
    if regime_name == "sideways":
        console.print("[yellow]⚠ Sideways market — strong setups shown as WATCH. Good for watchlist building, not trading.[/yellow]\n")
    elif regime_name == "bear":
        console.print("[yellow]⚠ Bear market — only very strong setups shown as WATCH. High bar, do not trade.[/yellow]\n")

    # ── Market context (VIX + PCR) — BTST and Swing only ────────────────────
    vix_multiplier = 1.0
    global_multiplier = 1.0
    gcues = None
    if mode in ("btst", "swing", "auto"):
        from src.market.vix_pcr import fetch_market_context
        from src.market.global_cues import fetch_global_cues
        mctx = fetch_market_context()
        gcues = fetch_global_cues()
        vix_multiplier = mctx.vix_size_multiplier
        global_multiplier = gcues.allocation_multiplier
        _print_market_context(mctx, mode)
        _print_global_cues(gcues)
        if mode == "btst":
            try:
                from src.market.gift_nifty import fetch_gift_nifty
                _print_gift_nifty(fetch_gift_nifty())
            except Exception:
                pass

    # ── Fetch all data in parallel, then score sequentially ──────────────────
    from concurrent.futures import ThreadPoolExecutor, as_completed

    fetcher = StockDataFetcher()

    # Normalise symbols to .NS suffix for bulk fetch
    ns_map = {
        s: (s if s.endswith((".NS", ".BO")) or s.startswith("^") else f"{s}.NS")
        for s in symbol_list
    }
    ns_symbols = list(ns_map.values())

    # 1. Bulk OHLCV — one HTTP call for all symbols
    if fresh:
        fetcher.cache = {}
    # Long/auto/swing need 1y data for SMA200 (200+ candles).
    # Swing (pullback-entry): uptrend guard + SMA200 slope need 220+ bars; 3mo skipped them.
    bulk_period = "1y" if mode in ("long", "auto", "swing") else "3mo"

    try:
        bulk_history = fetcher.fetch_ohlcv_bulk(ns_symbols, period=bulk_period)
        # Bulk sector/industry from DB cache (daily TTL). Populates DB on first daily run
        # via ticker.info (10 workers). All subsequent same-day scans: zero ticker.info calls.
        bulk_meta = client.fetch_meta_bulk(ns_symbols)
    except YFRateLimitError:
        console.print("[red]❌ yfinance rate limit hit. Wait 5–10 min and retry.[/red]")
        raise SystemExit(1)
    except Exception as e:
        console.print(f"[red]❌ Data fetch failed: {str(e)[:100]}[/red]")
        raise SystemExit(1)

    # Silent failure check: if bulk_history nearly empty, yfinance likely rate-limited
    # (raise_errors=False suppresses exception → returns empty DataFrame). Scans with
    # 0 or <50% fetched history but 200+ symbols attempted = rate limit, not legitimate low data.
    if len(bulk_history) == 0 or (len(ns_symbols) >= 200 and len(bulk_history) < len(ns_symbols) * 0.5):
        console.print(
            f"[red]❌ OHLCV fetch failed: {len(bulk_history)}/{len(ns_symbols)} symbols fetched. "
            f"yfinance likely rate-limited or network down. Wait 5–10 min and retry.[/red]"
        )
        raise SystemExit(1)

    # 2. Parallel: stock info + earnings + delivery per symbol
    # Each op submitted as independent future rather than bundled serial calls.
    # yfinance semaphore (10) prevents rate limiting; pool stays at 20 so
    # NSE/fundamentals tasks aren't blocked by yfinance throttle.
    import threading as _threading
    _yf_sem = _threading.Semaphore(10)

    client = screener.client

    def _stock_from_history(sym, hist, meta):
        """Build a Stock from the bulk OHLCV last bar when live fast_info throttles.

        Not stale: history is cached ≤15min (_HISTORY_TTL), matching yfinance's own
        15-20min delay. Recovers stocks that would otherwise drop silently (no_stock)
        purely because the per-symbol fast_info HTTP call was rate-limited.
        """
        from datetime import datetime as _dt
        from src.core.models.market import Stock
        if hist is None or hist.empty or len(hist) < 2:
            return None
        last = hist.iloc[-1]
        price = float(last["Close"])
        prev_close = float(hist["Close"].iloc[-2])
        if not price or not prev_close:
            return None
        change = price - prev_close
        shares = (meta or {}).get("shares_outstanding")
        mcap = (shares * price) if shares else None
        return Stock(
            symbol=sym,
            company_name=(meta or {}).get("long_name") or sym,
            exchange="NSE" if sym.endswith(".NS") else "BSE",
            current_price=price,
            previous_close=prev_close,
            open_price=float(last.get("Open") or 0),
            day_high=float(last.get("High") or 0),
            day_low=float(last.get("Low") or 0),
            change=change,
            change_percent=(change / prev_close * 100) if prev_close else 0.0,
            volume=int(last.get("Volume") or 0),
            avg_volume_20d=None,
            volume_spike=None,
            market_cap=mcap,
            pe_ratio=None,
            sector=(meta or {}).get("sector"),
            industry=(meta or {}).get("industry"),
            timestamp=_dt.now(),
        )

    def _fetch_stock(sym):
        with _yf_sem:
            meta = bulk_meta.get(sym)
            if meta:  # non-empty dict = fetch_meta_bulk succeeded
                r = client.fetch_stock_fast(sym, meta)
            else:  # empty dict or missing = fetch failed, full fetch for correctness
                r = client.fetch_stock(sym)
        # fast_info throttled → fall back to the fresh (≤15min) OHLCV last bar rather
        # than drop the stock silently. Live price unavailable, not the whole stock.
        if r is None:
            r = _stock_from_history(sym, bulk_history.get(sym), meta)
        return sym, "stock", r

    def _fetch_earnings(sym):
        with _yf_sem:
            r = client.fetch_earnings_date(sym)
        return sym, "earnings", r

    def _fetch_delivery(sym):
        # DB-first (bhavcopy, last completed day) with live fallback — see screener._get_delivery
        return sym, "delivery", screener._get_delivery(sym)

    def _fetch_fundamentals(sym):
        from src.analysis.fundamentals_fetcher import fetch_fundamentals
        return sym, "fundamentals", fetch_fundamentals(sym)

    meta_stock: dict = {}
    meta_earnings: dict = {}
    meta_delivery: dict = {}
    meta_fundamentals: dict = {sym: None for sym in ns_symbols}

    _fetchers = {
        "stock": _fetch_stock,
        "earnings": _fetch_earnings,
        "delivery": _fetch_delivery,
        "fundamentals": _fetch_fundamentals,
    }
    task_fns = [_fetchers[k] for k in _scan_fetch_kinds(mode)]

    failed_fetches = {}  # Track failures for debug
    with ThreadPoolExecutor(max_workers=20) as executor:
        futures = {
            executor.submit(fn, sym): (fn.__name__, sym)
            for sym in ns_symbols
            for fn in task_fns
        }
        for future in as_completed(futures):
            try:
                sym, kind, result = future.result()
                if kind == "stock":
                    meta_stock[sym] = result
                elif kind == "earnings":
                    meta_earnings[sym] = result
                elif kind == "delivery":
                    meta_delivery[sym] = result
                elif kind == "fundamentals":
                    meta_fundamentals[sym] = result
            except Exception as e:
                fn_name, sym = futures[future]
                if sym not in failed_fetches:
                    failed_fetches[sym] = []
                failed_fetches[sym].append((fn_name, str(e)[:50]))

    metadata = {
        sym: (
            meta_stock.get(sym),
            meta_earnings.get(sym),
            meta_delivery.get(sym),
            meta_fundamentals.get(sym),
        )
        for sym in ns_symbols
    }

    # 3. Prefetch FII signal once — avoids per-stock DB round-trips inside screener
    _prefetched_fii: dict | None = None
    try:
        from src.data.fii_fetcher import store_fii_today, get_fii_signal
        store_fii_today()
        _prefetched_fii = get_fii_signal(lookback_days=5)
    except Exception:
        pass

    # 4. Score each symbol sequentially (CPU-bound, no IO)
    signals = []
    skipped_no_history = 0
    skipped_hist_syms: list = []
    skipped_no_meta = 0
    skipped_no_stock = 0
    for orig_sym, ns_sym in ns_map.items():
        history = bulk_history.get(ns_sym)
        meta = metadata.get(ns_sym)
        if not meta or history is None or history.empty:
            if history is None or history.empty:
                skipped_no_history += 1
                skipped_hist_syms.append(ns_sym)
            else:
                skipped_no_meta += 1
            continue
        stock, earnings_date, delivery_pct, fundamentals_result = meta
        if not stock:
            skipped_no_stock += 1
            continue
        sym_days = symbol_days.get(orig_sym, holding_days or config.DEFAULT_HOLDING_PERIOD)
        signal = screener.calculate_signal_from_df(
            symbol=ns_sym,
            df=history,
            holding_days=sym_days,
            stock=stock,
            exact_days=exact_days,
            delivery_pct=delivery_pct,
            earnings_date=earnings_date,
            fundamentals_result=fundamentals_result,
            _delivery_prefetched=True,
            _earnings_prefetched=True,
            _fundamentals_prefetched=True,
            fii_signal=_prefetched_fii,
        )
        if signal:
            signals.append(signal)

    # Visible warning when stocks drop despite the history fallback — never silent.
    # no_stock now means BOTH live price AND usable history failed (genuine data gap).
    if skipped_no_stock > 0:
        console.print(
            f"[yellow]⚠ {skipped_no_stock} stock(s) skipped — no live price and no usable history "
            f"(yfinance likely throttled). Re-run shortly for full coverage.[/yellow]"
        )

    # P4-4e/f: always warn on skipped stocks, stale prices, stale regime
    try:
        from src.market.market_hours import get_current_ist_time
        _last_bars = [h.index[-1] for h in bulk_history.values() if h is not None and not h.empty]
        _last_bar = max(pd.Timestamp(t).date() for t in _last_bars) if _last_bars else None
        for _line in _scan_health_lines(skipped_hist_syms, len(ns_map), _last_bar,
                                        _expected_last_bar(get_current_ist_time()), regime):
            console.print(f"[yellow]{_line}[/yellow]")
        _lag = _delivery_lag_line(getattr(screener, "delivery_lag_date", None))
        if _lag:
            console.print(f"[dim]{_lag}[/dim]")
    except Exception:
        pass

    # Debug: show fetch/scoring diagnostics
    if debug:
        total_evaluated = len(ns_map)
        skipped_fetch = skipped_no_history + skipped_no_meta + skipped_no_stock
        scored = len(signals)
        console.print(
            f"[dim]Debug: {total_evaluated} stocks → "
            f"{skipped_fetch} skipped (no_history={skipped_no_history}, no_meta={skipped_no_meta}, no_stock={skipped_no_stock}) → "
            f"{scored} scored[/dim]\n"
        )
        if failed_fetches:
            stock_failures = {s: e for s, e in failed_fetches.items() if any(f[0] == "_fetch_stock" for f in e)}
            if stock_failures:
                console.print(f"[yellow]Debug: {len(stock_failures)} stock fetches failed. Sample: {list(stock_failures.items())[:3]}[/yellow]\n")

    # Rank by percentile within scanned universe, use as sort key.
    # A 1-pt raw score change rarely shifts percentile rank in a 60+ stock universe,
    # making repeated scan runs produce stable ordering.
    if signals:
        scores = pd.Series([s.confidence for s in signals])
        pct_ranks = scores.rank(pct=True, method="average")
        for sig, rank in zip(signals, pct_ranks):
            sig._pct_rank = rank
    signals.sort(key=lambda x: getattr(x, "_pct_rank", x.confidence), reverse=True)

    # _determine_signal_type already applies regime-aware thresholds internally.
    # Only re-filter on confidence when user explicitly passed --min-confidence;
    # otherwise trust the internal gating — avoids double-dip that silently drops
    # valid RS-gate signals (e.g. swing WATCH at 75 in sideways killed by default 80).
    effective_threshold = min_confidence if user_set_confidence else 0

    # Debug mode: show all stocks with confidence + RS before filtering
    if debug:
        from rich.table import Table

        if signals:
            debug_table = Table(title="Debug: All Stocks (pre-filter)", show_lines=False)
            debug_table.add_column("Symbol", style="cyan", no_wrap=True)
            debug_table.add_column("Conf", justify="right")
            debug_table.add_column("RS%", justify="right")
            debug_table.add_column("ADX", justify="right")
            debug_table.add_column("Signal", justify="center")
            debug_table.add_column("Blocker", style="dim")
            color_map = {"BUY": "green", "WATCH": "yellow", "HOLD": "dim", "AVOID": "red"}
            # Tally blockers so the dominant constraint is obvious
            blocker_counts: dict = {}
            for s in signals:
                rs_str = f"{s.rs_value:+.1f}" if s.rs_value is not None else "N/A"
                adx_str = f"{s.adx:.0f}" if s.adx is not None else "N/A"
                color = color_map.get(s.signal_type, "white")
                sym = s.symbol.replace(".NS", "").replace(".BO", "")
                blk = _blocker_label(s)
                blocker_counts[blk] = blocker_counts.get(blk, 0) + 1
                debug_table.add_row(sym, str(s.confidence), rs_str, adx_str, f"[{color}]{s.signal_type}[/{color}]", blk)
            console.print(debug_table)
            # Blocker summary — the actual binding constraint across the universe
            summary = ", ".join(f"{k}={v}" for k, v in sorted(blocker_counts.items(), key=lambda x: -x[1]))
            console.print(f"[bold]Blocker tally:[/bold] {summary}\n")
        else:
            console.print("[yellow]Debug: No signals generated. Parallel fetch may have failed silently.[/yellow]\n")

    # Re-entry cooldown: suppress BUY for symbols stopped out in last N days
    stopped_symbols: set = set()
    suppressed_buys: list = []
    try:
        from src.trading.position_tracker import PositionTracker
        tracker = PositionTracker(portfolio=portfolio or "paper")
        stopped_symbols = tracker.get_recently_stopped_symbols(
            cooldown_days=config.SL_REENTRY_COOLDOWN_DAYS,
            stop_tolerance=config.SL_REENTRY_STOP_TOLERANCE,
        )
    except Exception:
        pass  # position tracker unavailable — skip filter silently

    # Filter by effective confidence threshold (raw score, not percentile)
    buy_signals   = []
    watch_floor   = min_confidence if user_set_confidence else 0
    watch_signals = [s for s in signals if s.signal_type == "WATCH" and s.confidence >= watch_floor]
    for s in signals:
        if s.signal_type != "BUY" or s.confidence < effective_threshold:
            continue
        sym = s.symbol.replace(".NS", "").replace(".BO", "").upper()
        if sym in stopped_symbols:
            suppressed_buys.append(sym)
        else:
            buy_signals.append(s)


    if buy_signals:
        buy_signals = buy_signals[:top_n]

        if portfolio:
            # Split signals into ADD MORE (winners) vs averaging (losers)
            add_more_signals = []
            avg_signals = []
            for sig in buy_signals:
                pos = portfolio_map.get(sig.symbol)
                if pos and sig.current_price > pos.entry_price:
                    add_more_signals.append((sig, pos))
                else:
                    avg_signals.append(sig)

            if add_more_signals:
                console.print(f"\n[green bold]ADD MORE opportunities ({len(add_more_signals)})[/green bold]")
                console.print("[dim]These holdings are already UP from your entry and showing fresh momentum[/dim]\n")
                _display_add_more_table(add_more_signals)
            else:
                console.print("\n[dim]No ADD MORE signals — none of your winning positions are showing fresh momentum right now.[/dim]")

            losing_count = len([p for p in portfolio_map.values() if p.current_price < p.entry_price])
            if losing_count:
                console.print(f"\n[dim]{losing_count} position(s) in loss — run [bold]btst avg-candidates --portfolio {portfolio}[/bold] for averaging advice.[/dim]")

        else:
            console.print(f"\n[green]Found {len(buy_signals)} BUY signal(s) (showing top {min(top_n, len(buy_signals))})[/green]")
            # Position sizing if capital provided
            position_data = None
            if capital:
                from src.trading.position_sizer import PositionSizer
                sizer = PositionSizer(total_capital=capital)
                position_data = {}
                no_size = []
                for signal in buy_signals:
                    entry = signal.suggested_entry or signal.current_price
                    sl_pct = _sizing_stop_pct(entry, signal.suggested_stop_loss, signal.atr_value)
                    if sl_pct is None:
                        no_size.append(signal.symbol.replace(".NS", ""))
                        continue
                    pos = sizer.calculate_position(
                        symbol=signal.symbol,
                        entry_price=entry,
                        stop_loss_pct=sl_pct,
                        confidence=signal.confidence,
                        market_cap_category=signal.market_cap_category,
                        vix_multiplier=vix_multiplier,
                    )
                    # Show the REAL (tested) stop and the real loss if it's hit — sizing may have
                    # used a wider 1×ATR risk distance, which only makes the position smaller.
                    if signal.suggested_stop_loss and signal.suggested_stop_loss < entry:
                        pos.hard_stop_price = round(signal.suggested_stop_loss, 2)
                        pos.max_loss_amount = round((entry - signal.suggested_stop_loss) * pos.shares, 2)
                    position_data[signal.symbol] = pos
                if no_size:
                    console.print(f"[yellow]⚠ No position size for {', '.join(no_size)}: live price at/below the stop "
                                  f"today — setup broken intraday, wait for the close.[/yellow]")

            # Allocation % — relative sizing adjusted by VIX + global cues
            total_conf = sum(s.confidence for s in buy_signals) or 1
            allocation_data = {
                s.symbol: round((s.confidence / total_conf) * 100 * vix_multiplier * global_multiplier)
                for s in buy_signals
            }

            # ── Bulk/block deal lookup (auto-fetched, daily cache) ──────────────
            buy_symbols = None
            try:
                from src.market.bulk_deals import fetch_deals
                _deals = fetch_deals()
                buy_symbols = _deals.all_buy_symbols()
            except Exception:
                pass

            _display_signals_table(buy_signals, position_data=position_data, allocation_data=allocation_data, bulk_buy_symbols=buy_symbols)

            # Today's live bar: warnings only (BUY decided on the finished bar)
            _warn = _live_warning_lines(buy_signals)
            if _warn:
                console.print("\n[yellow]Today's move (live, info only):[/yellow]")
                for line in _warn:
                    console.print(f"[yellow]{line}[/yellow]")

            # Show capital summary if capital provided
            if capital and position_data:
                _display_capital_summary(capital, position_data)

            # Bulk deal callouts
            if buy_symbols:
                flagged = [s for s in buy_signals if s.symbol.replace(".NS", "").replace(".BO", "") in buy_symbols]
                if flagged:
                    console.print("\n[bold cyan]Institutional Activity (today)[/bold cyan]")
                    for sig in flagged:
                        sym = sig.symbol.replace(".NS", "").replace(".BO", "")
                        deals = _deals.buys_for(sym)
                        for d in deals:
                            console.print(f"  [cyan]{sym}[/cyan]  {d.deal_type.upper()}  {d.client_name}  BUY {d.qty:,} @ ₹{d.price:.2f}")

            # ── Entry logging hints ───────────────────────────────────────────
            console.print("\n[dim]To log entries:[/dim]")
            for signal in buy_signals:
                sym = signal.symbol.replace(".NS", "").replace(".BO", "")
                price = signal.suggested_entry or signal.current_price
                sl = signal.suggested_stop_loss
                cmd = f"  btst position-add {sym} --price {price:.2f} -c {signal.confidence}"
                if sl:
                    cmd += f" --sl {sl:.2f}"
                console.print(f"[dim]{cmd}[/dim]")

            # Auto-save BUY signals to accuracy tracker
            for signal in buy_signals:
                try:
                    accuracy_tracker.save_signal(signal)
                except Exception:
                    pass

    elif watch_signals and not portfolio:
        # Non-bull regime: show WATCH candidates — no position sizing, no accuracy save
        watch_signals = watch_signals[:top_n]
        console.print(f"\n[yellow]Found {len(watch_signals)} WATCH candidate(s) — monitor, do not trade (showing top {min(top_n, len(watch_signals))})[/yellow]")
        _display_signals_table(watch_signals)

    # FORMING: live-bar-only setups (market hours). Shown, never hidden, not saved.
    if not portfolio:
        _flines = _forming_lines(signals, top_n)
        if _flines:
            console.print(f"\n[cyan]{_flines[0]}[/cyan]")
            for line in _flines[1:]:
                console.print(f"[cyan]{line}[/cyan]")
        _sbd = next((s.scored_bar_date for s in signals if s.scored_bar_date), None)
        if _sbd and any(s.forming_confidence is not None for s in signals):
            console.print(f"[dim]ℹ Market open — scores use the finished bar of {_sbd}; entry uses the live price.[/dim]")

    # Always warn — a majority missing delivery is the case that matters most
    _dwarn = _delivery_warning(sorted(screener.delivery_unavailable_symbols), len(symbol_list))
    if _dwarn:
        console.print(f"[dim]{_dwarn}[/dim]")

    if suppressed_buys:
        syms = ", ".join(suppressed_buys)
        console.print(f"[dim]⛔ SL cooldown ({config.SL_REENTRY_COOLDOWN_DAYS}d): BUY suppressed for {syms}[/dim]")

    if not buy_signals and not watch_signals:
        if portfolio:
            console.print("\n[dim]No ADD MORE signals — none of your holdings are showing fresh buy momentum right now.[/dim]")
            losing_count = len([p for p in portfolio_map.values() if p.current_price < p.entry_price])
            if losing_count:
                console.print(f"[dim]{losing_count} position(s) in loss — run [bold]btst avg-candidates --portfolio {portfolio}[/bold] for averaging advice.[/dim]")
        else:
            if regime_name in ("sideways", "bear", "unknown"):
                # Operative gate = regime RS-gate confidences (matches header), NOT the
                # swing default. The 80 default is only applied when user passes -c.
                is_bear = regime_name == "bear"
                buy_c   = config.RS_BUY_CONFIDENCE_BEAR   if is_bear else config.RS_BUY_CONFIDENCE_SIDEWAYS
                watch_c = config.RS_WATCH_CONFIDENCE_BEAR if is_bear else config.RS_WATCH_CONFIDENCE_SIDEWAYS
                if user_set_confidence:  # user -c floor raises the bar
                    buy_c, watch_c = max(buy_c, min_confidence), max(watch_c, min_confidence)
                console.print(f"\n[dim]No signals — needs RS >+2% & conf ≥{buy_c} (BUY), or RS >0% & conf ≥{watch_c} (WATCH).[/dim]")
            else:
                console.print(f"\n[dim]No signals met BUY bar ({bull_bar_label}).[/dim]")

            # Near-misses: tells "quiet market" apart from "something broken"
            # without needing --debug.
            if signals:
                closest = sorted(signals, key=lambda s: s.confidence, reverse=True)[:5]
                console.print("[dim]Closest:[/dim]")
                for s in closest:
                    sym = s.symbol.replace(".NS", "").replace(".BO", "")
                    bar = _buy_bar(s)
                    rs_str = f"RS {s.rs_value:+.1f}%" if s.rs_value is not None else "RS N/A"
                    console.print(
                        f"[dim]  {sym:<12} {s.confidence:>3} (bar {bar}, {s.confidence - bar:+d})"
                        f" · {rs_str} · {_blocker_label(s)}[/dim]"
                    )
    
    # Export if requested
    if export:
        if export_format == 'csv':
            utils.export_signals_to_csv(buy_signals or signals, export)
        else:
            utils.export_signals_to_json(buy_signals or signals, export)


@cli.command()
@click.argument('symbol')
@click.option('--holding-days', '-d', default=None, type=int, help='Holding period in days (1-30)')
@click.option('--mode', '-m', default=None, type=click.Choice(['btst', 'swing', 'long', 'auto']), help='Mode: btst (1-5d), swing (7-15d), long (20-30d), auto (best tier). Default: profile default_scan_mode.')
@click.option('--debug-rsi', is_flag=True, help='Show RSI calculation debug info')
@click.option('--fresh', is_flag=True, help='Force fresh data fetch — bypasses cache')
@click.option('--exact-days', 'exact_days', is_flag=True, help='Use exactly the specified holding days (disables smart-days)')
@click.option('--portfolio', '-p', default=None, help='Show portfolio context for this symbol (bought date, days held)')
@click.option('--explain', 'run_explain', is_flag=True, help='Append LLM explanation after analysis')
def analyze(symbol: str, holding_days: int, mode: Optional[str], debug_rsi: bool, fresh: bool, exact_days: bool, portfolio: str, run_explain: bool):
    """Deep analysis of a single stock.

    Examples:
      python main.py analyze RELIANCE
      python main.py analyze TCS.NS -d 10
      python main.py analyze TMCV --debug-rsi
      python main.py analyze ASIANPAINT --portfolio divyashree-zerodha
    """
    from src.data import StockDataFetcher, check_data_freshness

    utils.print_banner()

    # Resolve mode from profile if not explicitly set
    if mode is None:
        from src.storage.profile import UserProfile
        mode = UserProfile().get_default_scan_mode()

    try:
        from src.data.delivery_history import bulk_refresh_delivery
        bulk_refresh_delivery()
    except Exception:
        pass

    symbol = utils.validate_symbol(symbol)
    days_explicitly_set = holding_days is not None
    holding_days = max(1, min(holding_days or config.DEFAULT_HOLDING_PERIOD, 30))

    # Show portfolio context if --portfolio provided
    if portfolio:
        from datetime import date as date_type
        from src.trading.position_tracker import PositionTracker
        from src.storage.profile import UserProfile
        tracker = PositionTracker(portfolio=portfolio)
        pos = tracker.get_position_by_symbol(symbol)
        if pos:
            days_held = (date_type.today() - pos.entry_date).days if pos.entry_date else 0
            avg_label = f"  · averaged {pos.avg_count}×" if pos.avg_count > 0 else ""
            console.print(f"[dim]Portfolio '{portfolio}': bought {pos.entry_date} ({days_held}d ago) @ ₹{pos.entry_price:.2f} · {pos.shares} shares{avg_label}[/dim]")
            if not days_explicitly_set and pos.entry_date:
                default_hd = UserProfile().get("default_holding_days", config.DEFAULT_HOLDING_PERIOD)
                holding_days = max(1, min(default_hd - days_held, 30))
                console.print(f"[dim]Holding days auto-derived: {holding_days}d remaining of {default_hd}d window[/dim]")
            console.print()
        else:
            console.print(f"[dim]{symbol.replace('.NS','')} not found in '{portfolio}' portfolio[/dim]\n")

    # Force fresh data if requested
    if fresh:
        console.print("[dim]Fetching fresh data...[/dim]\n")
    
    # Debug RSI if requested
    if debug_rsi:
        fetcher = StockDataFetcher()
        df = fetcher.fetch_ohlcv([symbol], period="3mo", interval="1d", force_fresh=fresh)
        
        if not df.empty:
            if isinstance(df.columns, pd.MultiIndex):
                df.columns = df.columns.droplevel(1)
            
            # Full indicator debug
            from src.core.indicators import debug_all_indicators, calculate_rsi
            debug_all_indicators(df, symbol)
            
            # Also run standard RSI debug
            rsi_series = calculate_rsi(df['Close'], period=14, debug=True, debug_symbol=symbol)
            current_rsi = rsi_series.iloc[-1]
            
            # Check data freshness
            freshness = check_data_freshness(df, symbol)
            console.print(f"\n[bold]RSI Debug Result:[/bold]")
            console.print(f"Current RSI (14): {current_rsi:.2f}")
            console.print(f"\n[dim]Data as of: {freshness['last_date']} ({freshness['hours_old']}h ago)[/dim]")
            if freshness['warning']:
                console.print(f"[yellow]{freshness['warning']}[/yellow]")
            console.print(f"\n[dim]Note: RSI uses Wilder's smoothing (alpha=1/14)[/dim]")
            return
    
    screener = BTSTScreener(holding_days=holding_days, mode=mode)
    analysis = screener.analyze_stock(symbol, force_fresh=fresh, exact_days=exact_days)
    
    if "error" in analysis:
        console.print(f"[red]{analysis['error']}[/red]")
        return
    
    stock = analysis["stock"]
    signal = analysis["signal"]
    
    # Check data freshness using already-fetched df (no second network call)
    _hist_df = analysis.get("df")
    if _hist_df is not None and not _hist_df.empty:
        freshness = check_data_freshness(_hist_df, symbol)
        if freshness['warning']:
            console.print(f"[yellow]{freshness['warning']}[/yellow]")
        console.print(f"[dim]Data as of: {freshness['last_date']} ({freshness['hours_old']}h ago)[/dim]\n")
    
    # ── Compact stock header ───────────────────────────────────────
    from rich.table import Table
    from rich import box
    chg_color = "green" if stock.change_percent >= 0 else "red"
    vol_str = utils.format_number(stock.volume)
    spike_str = f" ({stock.volume_spike:.1f}×)" if stock.volume_spike else ""
    mcap_str = utils.format_currency(stock.market_cap) if stock.market_cap else "—"
    pe_str = f"  |  PE {stock.pe_ratio:.1f}" if stock.pe_ratio else ""
    sector_str = f"  |  Sector {stock.sector}" if stock.sector else ""
    console.print(f"\n[bold]{stock.company_name}[/bold] [dim]({symbol})[/dim]")
    console.print(
        f"Price ₹{stock.current_price:.2f}  [{chg_color}]{stock.change_percent:+.2f}%[/{chg_color}]"
        f"  |  Range ₹{stock.day_low:.2f}–{stock.day_high:.2f}"
        f"  |  Vol {vol_str}{spike_str}  |  MCap {mcap_str}{pe_str}{sector_str}"
    )

    # ── Signal ────────────────────────────────────────────────────
    _eff_mode = mode
    if signal:
        regime = screener.get_market_regime()
        regime_name = regime.get("regime", "unknown").upper()

        if signal.signal_type == "BUY":
            display_type = "[green]BUY[/green]"
            regime_note = None
        elif signal.signal_type == "WATCH":
            display_type = "[yellow]WATCH[/yellow]"
            regime_note = f"Strong setup — capped to WATCH in {regime_name} market. Monitor, do not trade."
        elif signal.signal_type == "AVOID":
            display_type = "[red]AVOID[/red]"
            regime_note = None
        else:
            display_type = "[dim]HOLD[/dim]"
            regime_note = None

        # Allocation
        alloc_str = ""
        if signal.signal_type in ("BUY", "WATCH"):
            from src.market.vix_pcr import fetch_market_context
            from src.market.global_cues import fetch_global_cues
            _mctx = fetch_market_context()
            _gcues = fetch_global_cues()
            _vix_m = _mctx.vix_size_multiplier
            _glob_m = _gcues.allocation_multiplier
            _base = 10 if signal.confidence >= 85 else 7 if signal.confidence >= 75 else 5 if signal.confidence >= 65 else 3
            _alloc = round(_base * _vix_m * _glob_m)
            _alloc_note = f" [dim](VIX ×{_vix_m} · {_gcues.sentiment} ×{_glob_m})[/dim]" if _vix_m < 1.0 or _glob_m < 1.0 else ""
            alloc_str = f"  |  Alloc [cyan]{_alloc}%[/cyan]{_alloc_note}"

        holding_note = ""
        if days_explicitly_set and signal.suggested_holding_days and signal.suggested_holding_days != holding_days:
            holding_note = f" [dim](asked {holding_days}d → algo {signal.suggested_holding_days}d)[/dim]"

        console.print(
            f"\n{display_type} [bold]{signal.confidence}/100[/bold]"
            f"  |  {signal.holding_period_days}d · [dim]{regime_name}[/dim]{holding_note}{alloc_str}"
        )

        if regime_note:
            console.print(f"[yellow]{regime_note}[/yellow]")

        # Scores inline
        from src.core.scoring import holding_tier as _holding_tier
        if mode == "auto" and signal.holding_period_days:
            _tier = _holding_tier(signal.holding_period_days)
            _eff_mode = "btst" if _tier == "short" else "swing" if _tier == "medium" else "long"

        if _eff_mode == "swing":
            v_max, m_max, t_max, p_max = config.SWING_VOLUME_WEIGHT, config.SWING_MOMENTUM_WEIGHT, config.SWING_TECHNICAL_WEIGHT, config.SWING_PATTERN_WEIGHT
        elif _eff_mode == "long":
            v_max, m_max, t_max, p_max = config.LONG_VOLUME_WEIGHT, config.LONG_MOMENTUM_WEIGHT, config.LONG_TECHNICAL_WEIGHT, config.LONG_FUNDAMENTALS_WEIGHT
        else:
            v_max, m_max, t_max, p_max = config.VOLUME_WEIGHT, config.MOMENTUM_WEIGHT, config.TECHNICAL_WEIGHT, config.PATTERN_WEIGHT

        v_display_max = (config.VOLUME_WEIGHT // 2) + 10 if not signal.delivery_available and _eff_mode not in ("swing", "long") else v_max
        no_del = " [dim](no delivery)[/dim]" if not signal.delivery_available and _eff_mode not in ("swing", "long") else ""

        if _eff_mode == "long":
            fund_score = min(signal.fundamentals_score or 0, p_max)
            last_score = f"Fundamentals {fund_score}/{p_max}"
        else:
            last_score = f"Pattern {signal.pattern_score}/{p_max}"

        console.print(
            f"[dim]Volume[/dim] {signal.volume_score}/{v_display_max}{no_del}  "
            f"[dim]Momentum[/dim] {signal.momentum_score}/{m_max}  "
            f"[dim]Technical[/dim] {signal.technical_score}/{t_max}  "
            f"[dim]{last_score}[/dim]"
        )

        # Market context — 2 lines
        rsi_str = ""
        if signal.rsi is not None:
            if signal.rsi >= 70:
                rsi_str = f"RSI [yellow]{signal.rsi:.1f} ⚠ overbought[/yellow]"
            elif signal.rsi <= 30:
                rsi_str = f"RSI [cyan]{signal.rsi:.1f} ⚠ oversold[/cyan]"
            else:
                rsi_str = f"RSI {signal.rsi:.1f}"

        rs_str = ""
        if signal.rs_value is not None:
            rs_color = "green" if signal.rs_value >= 2.0 else "yellow" if signal.rs_value >= 0 else "red"
            rs_str = f"RS [{rs_color}]{signal.rs_value:+.1f}%[/{rs_color}]"

        adx_str = ""
        if signal.adx is not None:
            adx_label = "strong" if signal.adx >= 25 else "weak"
            adx_str = f"ADX {signal.adx:.0f} [dim]({adx_label})[/dim]"

        del_str = ""
        if signal.delivery_percent is not None:
            z = f" [dim](z={signal.delivery_zscore:+.2f})[/dim]" if signal.delivery_zscore is not None else ""
            del_str = f"Del {signal.delivery_percent:.1f}%{z}"

        line1_parts = [p for p in [rsi_str, rs_str, adx_str, del_str] if p]

        sr_str = ""
        if signal.support_level and signal.resistance_level:
            sr_str = f"S ₹{signal.support_level:.2f} · R ₹{signal.resistance_level:.2f}"

        range_str = ""
        if signal.week_52_low and signal.week_52_high:
            yr = signal.week_52_high - signal.week_52_low
            pos = round((signal.current_price - signal.week_52_low) / yr * 100) if yr > 0 else 0
            range_str = f"52w ₹{signal.week_52_low:.0f}–{signal.week_52_high:.0f} [dim]({pos}%)[/dim]"

        earn_str = ""
        if signal.earnings_days_away is not None:
            e_color = "red" if signal.earnings_days_away <= signal.holding_period_days else "yellow" if signal.earnings_days_away <= signal.holding_period_days + 3 else "dim"
            earn_str = f"Earnings [{e_color}]{signal.earnings_days_away}d[/{e_color}]"

        line2_parts = [p for p in [sr_str, range_str, earn_str] if p]

        if line1_parts:
            console.print("  " + "  |  ".join(line1_parts))
        if line2_parts:
            console.print("  " + "  |  ".join(line2_parts))

        # Entry / levels
        if signal.suggested_entry:
            console.print(
                f"\n[bold]Entry[/bold] ₹{signal.suggested_entry:.2f}"
                f"  [bold]Stop[/bold] ₹{signal.suggested_stop_loss:.2f}"
                f"  [bold]Target[/bold] ₹{signal.suggested_target:.2f}"
                f"  [dim]R:R 1:{signal.risk_reward_ratio:.2f}[/dim]"
            )

        # Reasoning — strip boilerplate
        _boilerplate = ("Positional trade:", "Short-term swing:", "Medium-term swing:", "BTST:", "ATR:", "Target:")
        filtered_reasoning = [r for r in signal.reasoning if not any(r.startswith(b) for b in _boilerplate)]
        if filtered_reasoning:
            console.print()
            for reason in filtered_reasoning:
                console.print(f"  [dim]•[/dim] {reason}")

    # ── Fundamentals — single line ─────────────────────────────────
    from src.analysis.fundamentals_fetcher import fetch_fundamentals
    fund = fetch_fundamentals(symbol)
    if fund.score is None:
        console.print(f"\n[dim]Fundamentals: unavailable[/dim]")
    else:
        labels = ["PE", "D/E", "RevGrowth", "Margin", "ROE"]
        raw = fund.metrics
        values = [
            f"{raw.get('pe'):.1f}" if raw.get("pe") is not None else "—",
            f"{raw.get('de'):.2f}" if raw.get("de") is not None else "—",
            f"{raw.get('rev_growth'):+.1f}%" if raw.get("rev_growth") is not None else "—",
            f"{raw.get('profit_margin'):.1f}%" if raw.get("profit_margin") is not None else "—",
            f"{raw.get('roe'):.1f}%" if raw.get("roe") is not None else "—",
        ]
        detail_tokens = fund.detail.split()
        parts = []
        for i, label in enumerate(labels):
            tok = detail_tokens[i] if i < len(detail_tokens) else ""
            passed = tok.endswith("✓")
            check = "[green]✓[/green]" if passed else "[red]✗[/red]"
            parts.append(f"{label} {values[i]}{check}")
        score_color = "green" if fund.score >= 4 else "yellow" if fund.score >= 2 else "red"
        score_str = f"[{score_color}]{fund.score}/5[/{score_color}]"
        console.print(f"\n[dim]Fundamentals ({fund.source}):[/dim]  " + "  ".join(parts) + f"  → {score_str}")
        if fund.source == "yfinance":
            console.print("[dim]  ⚠ D/E and ROE from yfinance — verify manually for Indian cos[/dim]")

    if run_explain and signal:
        from src.analysis.llm_explainer import explain as llm_explain
        console.print()
        llm_explain(signal, _eff_mode, console)


@cli.command()
@click.argument('index_name', default='')
def stocks(index_name: str):
    """List stocks in an NSE index (fetched dynamically).
    
    Available indices: nifty50, nifty100, niftynext50, niftybank, niftymidcap50, niftyit
    
    Examples:
      python main.py stocks                  # Show available indices
      python main.py stocks nifty50          # List Nifty 50 stocks
      python main.py stocks niftybank        # List Nifty Bank stocks
      python main.py stocks niftyit          # List Nifty IT stocks
    """
    client = StockClient()
    
    if not index_name:
        # Show available indices from data/indices.json
        console.print("\n[bold]Available NSE Indices:[/bold]")
        console.print("[dim](Configured in data/indices.json — edit to add more)[/dim]\n")
        
        from rich.table import Table
        from rich import box
        index_table = Table(box=box.ROUNDED)
        index_table.add_column("Index", style="cyan")
        index_table.add_column("Description", style="white")
        index_table.add_column("Command", style="green")
        
        all_indices = client.get_index_info()
        
        for idx, info in all_indices.items():
            desc = info.get("description", "NSE Index")
            index_table.add_row(idx, desc, f"python main.py stocks {idx}")
        
        console.print(index_table)
        return
    symbols = client.get_index_stocks(index_name)
    
    if not symbols:
        console.print(f"[red]Could not fetch stocks for '{index_name}'[/red]")
        console.print(f"[dim]Available indices: {', '.join(client.get_available_indices())}[/dim]")
        return
    
    from rich.table import Table
    from rich import box
    table = Table(title=f"{index_name.upper()} Stocks ({len(symbols)} total)", box=box.ROUNDED)
    table.add_column("#", style="cyan", justify="right")
    table.add_column("Symbol", style="green")
    
    for i, symbol in enumerate(symbols, 1):
        table.add_row(str(i), symbol)
    
    console.print(table)

@cli.command()
@click.option("--index", "-i", default=None, help="NSE index (default: profile default_index)")
@click.option("--indices", default=None, help="Comma-separated indices, e.g. nifty50,niftybank")
@click.option("--period", default="6mo", type=click.Choice(["3mo", "6mo", "1y", "2y", "3y"]), show_default=True,
              help="Lookback period for simulation")
@click.option("--holding-days", "-d", default=None, type=int,
              help="Holding period per trade in days (default: 5 btst / 10 swing / 25 long)")
@click.option("--capital", "-C", default=None, type=float, help="Virtual capital (default: profile capital)")
@click.option("--max-positions", default=10, type=int, show_default=True,
              help="Max concurrent positions")
@click.option("--min-confidence", default=None, type=int,
              help="Minimum confidence to enter a trade (default: mode-specific from config)")
@click.option("--mode", "-m", default="btst", type=click.Choice(["btst", "swing", "long", "auto"]),
              show_default=True, help="Scoring mode: btst (1-5d), swing (7-15d), long (20-30d), auto (best tier)")
@click.option("--skip-bootstrap", is_flag=True, default=False,
              help="Skip delivery data download (faster, uses delivery=0)")
@click.option("--sideways-adj", default=None, type=int,
              help="Override sideways regime confidence penalty (default: tier-based 8/12)")
@click.option("--bear-adj", default=None, type=int,
              help="Override bear regime confidence penalty (default: tier-based 18/10)")
@click.option("--adaptive-holding", is_flag=True, default=False,
              help="Option B: bull=15d hold, sideways/bear=10d (ignores --holding-days)")
@click.option("--lower-ext-gates", is_flag=True, default=False,
              help="Option A: relaxed extension thresholds (bear>=65, sideways>=60, bull>=58)")
@click.option("--sl-grace-days", default=None, type=int,
              help="Days to ignore stop-loss after entry (default: config SL_GRACE_DAYS=7). Higher = more breathing room.")
@click.option("--grace-disaster-pct", default=None, type=float,
              help="During SL grace, sell if price falls this %% below the stop (default: config SL_GRACE_HARD_BREACH). <=0 = off.")
@click.option("--no-cache", "no_cache", is_flag=True, default=False,
              help="Force re-fetch OHLCV and stock metadata (ignore 24h disk cache).")
@click.option("--overfit-check", "overfit_check", is_flag=True, default=False,
              help="Split the window into TRAIN (older) + HOLDOUT (recent), report WR on each + verdict. "
                   "A change is only real if it also lifts HOLDOUT. Best with --period 1y/2y.")
@click.option("--split", default=0.6, type=float, show_default=True,
              help="TRAIN fraction for --overfit-check (rest is HOLDOUT).")
def simulate(index, indices, period, holding_days, capital, max_positions, min_confidence, mode, skip_bootstrap, sideways_adj, bear_adj, adaptive_holding, lower_ext_gates, sl_grace_days, grace_disaster_pct, no_cache, overfit_check, split):
    """Paper-trade last N months historically to generate outcome data for weight retuning.

    Downloads NSE bhavcopy (delivery %) once, then replays OHLCV day-by-day with your
    scoring algo. Closed trades stored in signal_records (source=simulation).

    Examples:
      btst simulate
      btst simulate --index nifty50 --period 6mo --holding-days 5
      btst simulate --indices nifty50,niftybank --capital 2000000
    """
    from src.data.client import StockClient
    from src.storage.profile import get_effective_capital, UserProfile
    from src.analysis.paper_trader import PaperTrader
    from src.data.delivery_history import bootstrap_bulk
    from rich.table import Table
    from rich import box

    # Resolve index/indices
    profile = UserProfile()
    if indices:
        index_list = [i.strip() for i in indices.split(",")]
    elif index:
        index_list = [index]
    else:
        index_list = profile.get_default_indices()

    # Resolve capital
    effective_capital = get_effective_capital(capital)
    if not effective_capital:
        console.print("[red]No capital set. Run `btst profile --capital <amount>` or pass --capital.[/red]")
        return

    # Collect symbols
    client = StockClient()
    all_symbols: list = []
    seen: set = set()
    for idx in index_list:
        for sym in client.get_index_stocks(idx):
            if sym not in seen:
                all_symbols.append(sym)
                seen.add(sym)

    if not all_symbols:
        console.print("[red]No symbols found for given index/indices.[/red]")
        return

    # Date range
    period_days = {"3mo": 91, "6mo": 182, "1y": 365, "2y": 730, "3y": 1095}[period]
    start_date = date.today() - timedelta(days=period_days)
    end_date = date.today() - timedelta(days=1)

    # Default holding_days by mode
    if holding_days is None:
        holding_days = {"btst": 5, "swing": config.SWING_HOLD_DAYS, "long": 25, "auto": 5}.get(mode, 5)

    # Default min_confidence by mode
    if min_confidence is None:
        min_confidence = {
            "long": config.MIN_CONFIDENCE_LONG,
            "swing": config.MIN_CONFIDENCE_SWING,
            "auto": min(config.MIN_CONFIDENCE_SWING, config.MIN_CONFIDENCE_LONG, config.MIN_CONFIDENCE_THRESHOLD),
        }.get(mode, config.MIN_CONFIDENCE_THRESHOLD)

    console.print(f"\n[bold]Paper Trading Simulation[/bold]")
    console.print(f"Indices: {', '.join(index_list)}  |  Symbols: {len(all_symbols)}  |  Period: {start_date} → {end_date}")
    holding_label = "adaptive(bull=15d/other=10d)" if adaptive_holding else f"{holding_days}d"
    ext_label = "  |  Ext: lower-gates" if lower_ext_gates else ""
    console.print(f"Capital: ₹{effective_capital:,.0f}  |  Mode: {mode}  |  Max positions: {max_positions}  |  Holding: {holding_label}  |  Min confidence: {min_confidence}{ext_label}\n")

    # Bootstrap delivery data
    if not skip_bootstrap:
        console.print("[dim]Downloading NSE delivery data (bhavcopy)...[/dim]")
        stored = bootstrap_bulk(all_symbols, start_date)
        console.print(f"[dim]Delivery data: {stored} rows stored.[/dim]\n")

    def _run_sim(s_date, e_date):
        """Fresh PaperTrader per run (state isolation) over [s_date, e_date]."""
        t = PaperTrader(mode=mode, max_positions=max_positions, min_confidence=min_confidence,
                        sideways_adj=sideways_adj, bear_adj=bear_adj, adaptive_holding=adaptive_holding,
                        lower_ext_gates=lower_ext_gates, sl_grace_days=sl_grace_days, use_cache=not no_cache,
                        **({} if grace_disaster_pct is None
                           else {"grace_disaster_pct": grace_disaster_pct if grace_disaster_pct > 0 else None}))
        return t.run(symbols=all_symbols, holding_days=holding_days, start_date=s_date,
                     end_date=e_date, capital=effective_capital, fetch_period=period)

    # --- Overfit check: TRAIN (older) tuned-on vs HOLDOUT (recent) unseen ---
    if overfit_check:
        span = (end_date - start_date).days
        split_date = start_date + timedelta(days=int(span * split))
        console.print(
            f"[bold]Overfit check[/bold]  TRAIN {start_date} → {split_date} ({int(split*100)}%)  |  "
            f"HOLDOUT {split_date} → {end_date} ({int((1-split)*100)}%)\n"
        )
        train = _run_sim(start_date, split_date)
        hold = _run_sim(split_date, end_date)

        cmp = Table(box=box.SIMPLE)
        cmp.add_column("Split", style="cyan")
        cmp.add_column("Trades", justify="right")
        cmp.add_column("Win Rate", justify="right")
        cmp.add_column("Avg Ret", justify="right")
        cmp.add_column("Net P&L", justify="right")
        for lbl, r in (("TRAIN", train), ("HOLDOUT", hold)):
            wrc = "green" if r.win_rate >= 55 else "yellow" if r.win_rate >= 45 else "red"
            ar = f"{r.avg_return_pct:+.2f}%" if r.avg_return_pct is not None else "N/A"
            cmp.add_row(lbl, str(r.total_trades), f"[{wrc}]{r.win_rate:.1f}%[/{wrc}]", ar,
                        f"₹{r.total_pnl_amount:+,.0f}")
        console.print(cmp)

        delta = hold.win_rate - train.win_rate
        if delta >= -3:
            vc, vm = "green", f"Holdout holds (Δ {delta:+.1f}pp) — generalizes, not just train-fit."
        elif delta >= -10:
            vc, vm = "yellow", f"Holdout weaker (Δ {delta:+.1f}pp) — treat with caution."
        else:
            vc, vm = "red", f"Holdout collapses (Δ {delta:+.1f}pp) — likely OVERFIT to train."
        console.print(f"\n[{vc}]TRAIN {train.win_rate:.1f}% → HOLDOUT {hold.win_rate:.1f}%  —  {vm}[/{vc}]")
        if train.total_trades < 20 or hold.total_trades < 20:
            console.print(
                f"[yellow]⚠ Small sample (train {train.total_trades}, holdout {hold.total_trades}) — "
                f"use --period 1y/2y for a reliable read.[/yellow]"
            )
        console.print("\n[dim]Workflow: note HOLDOUT WR, make your change, rerun — only keep changes that lift HOLDOUT.[/dim]")
        return

    # Run simulation (single full-period path)
    result = _run_sim(start_date, end_date)

    if result.total_trades == 0:
        console.print("[yellow]No trades generated. Try lowering --min-confidence or changing --period.[/yellow]")
        if result.rejections:
            total_rejected = sum(result.rejections.values())
            rej_table = Table(title=f"Signal Rejection Breakdown ({total_rejected:,} rejected)", box=box.SIMPLE)
            rej_table.add_column("Reason", style="yellow")
            rej_table.add_column("Count", justify="right")
            for reason, count in result.rejections.items():
                rej_table.add_row(reason, str(count))
            console.print(rej_table)
        return

    # Summary
    console.print(f"\n[bold]Simulation Results[/bold]")
    summary = Table(box=box.SIMPLE, show_header=False)
    summary.add_column("Metric", style="cyan")
    summary.add_column("Value", justify="right")
    wr_color = "green" if result.win_rate >= 55 else "yellow" if result.win_rate >= 45 else "red"
    pnl_color = "green" if result.total_pnl_amount >= 0 else "red"
    summary.add_row("Total Trades", str(result.total_trades))
    summary.add_row("Hold Extensions", str(result.total_extensions))
    summary.add_row("Avg Position Size", f"₹{result.avg_position_size:,.0f}")
    summary.add_row("Wins / Losses", f"[green]{result.wins}[/green] / [red]{result.losses}[/red]")
    summary.add_row("Win Rate", f"[{wr_color}]{result.win_rate:.1f}%[/{wr_color}]")
    summary.add_row("Avg Return", f"{result.avg_return_pct:+.2f}%" if result.avg_return_pct is not None else "N/A")
    summary.add_row("Avg Win", f"[green]{result.avg_win_pct:+.2f}%[/green]" if result.avg_win_pct is not None else "N/A")
    summary.add_row("Avg Loss", f"[red]{result.avg_loss_pct:+.2f}%[/red]" if result.avg_loss_pct is not None else "N/A")
    summary.add_row("─" * 20, "─" * 12)
    summary.add_row("Net P&L", f"[{pnl_color}]₹{result.total_pnl_amount:+,.0f}[/{pnl_color}]")
    summary.add_row("Starting Capital", f"₹{result.starting_capital:,.0f}")
    summary.add_row("Ending Capital", f"[{pnl_color}]₹{result.ending_capital:,.0f}[/{pnl_color}]")
    console.print(summary)

    # Component correlation
    if result.component_avgs:
        _is_long  = mode == "long"
        _is_swing = mode == "swing"
        _vol_w  = config.LONG_VOLUME_WEIGHT    if _is_long else (config.SWING_VOLUME_WEIGHT    if _is_swing else config.VOLUME_WEIGHT)
        _mom_w  = config.LONG_MOMENTUM_WEIGHT  if _is_long else (config.SWING_MOMENTUM_WEIGHT  if _is_swing else config.MOMENTUM_WEIGHT)
        _tech_w = config.LONG_TECHNICAL_WEIGHT if _is_long else (config.SWING_TECHNICAL_WEIGHT if _is_swing else config.TECHNICAL_WEIGHT)
        _pat_w  = 0 if _is_long else (config.SWING_PATTERN_WEIGHT if _is_swing else config.PATTERN_WEIGHT)
        weights = {"volume": _vol_w, "momentum": _mom_w, "technical": _tech_w, "pattern": _pat_w}
        if _is_long:
            # Long mode sub-component maxes (rsi=60%mom, ret60d=DISABLED, prox52w=20%mom)
            sub_weights = {
                "spike_score": 0,
                "accum_score": int(_vol_w * 0.80), "delivery_score": int(_vol_w * 0.20),
                "rsi_score": int(_tech_w * 0.55),   # sma200_pts (best zone)
                "macd_score": int(_tech_w * 0.15),  # sma50_pts
                "bb_score": 0, "sr_score": 0, "vwap_score": 0,
                "price_score": int(_mom_w * 0.60),   # rsi_pts (raised: positive predictor)
                "breakout_score": 0,                  # ret60d_pts — DISABLED (ret_max=0; inverted in 3/4 sim runs)
                "rs_score": int(_mom_w * 0.20),       # prox52w_pts
                "cb_score": int(_mom_w * 0.15),        # rs_pts (RS vs Nifty)
                "rs_delta_score": 0,
            }
        elif _is_swing:
            sub_weights = {
                "spike_score": 0,   # zeroed — loss predictor (v25: wins 2.3 vs losses 4.4)
                "accum_score": 0,   # zeroed — loss predictor (v26-v28: wins 6.4 vs losses 7.1-7.3)
                "delivery_score": _vol_w,  # full weight — sole remaining volume component
                "rsi_score": int(_tech_w * 0.5),
                "macd_score": 0,                            # positive removed; only -6 deteriorating gate
                "sma50_score": 0,                           # positive removed; only -10 below-SMA50 gate
                "sma50_slope_score": int(_tech_w * 0.35),  # 14 — doubled (strongest signal v23)
                "sma200_score": int(_tech_w * 0.3),        # 12 — unchanged
                "range_pos_score": 100,                     # 0-100 scale; 8pts activated at ≥80
                "price_score": int(_mom_w * 0.9),
                "breakout_score": int(_mom_w * 0.3),
                "rs_score": int(_mom_w * 0.2),
                "cb_score": 0,
                "rs_delta_score": 0,
            }
        else:  # btst
            sub_weights = {
                "spike_score": _vol_w // 2,
                "accum_score": 10, "delivery_score": _vol_w // 2,
                "rsi_score": int(_tech_w * 0.5),
                "macd_score": int(_tech_w * 0.38),
                "bb_score": int(_tech_w * 0.35),
                "sr_score": int(_tech_w * 0.3),
                "vwap_score": int(_tech_w * 0.1),
                "price_score": int(_mom_w * 0.9),
                "breakout_score": int(_mom_w * 0.3),
                "rs_score": int(_mom_w * 0.2),
                "cb_score": config.CONSOLIDATION_BREAKOUT_BONUS,
                "rs_delta_score": config.RS_DELTA_1D_BONUS_HIGH,
            }
        sub_parents = {
            "spike_score": "volume", "accum_score": "volume", "delivery_score": "volume",
            "rsi_score": "technical", "macd_score": "technical",
            # legacy btst keys
            "bb_score": "technical", "sr_score": "technical", "vwap_score": "technical",
            # swing / renamed keys
            "sma50_score": "technical", "sma50_slope_score": "technical",
            "sma200_score": "technical", "range_pos_score": "technical",
            "price_score": "momentum", "breakout_score": "momentum",
            "rs_score": "momentum", "cb_score": "momentum", "rs_delta_score": "momentum",
        }
        comp_table = Table(title="Component → Win Correlation", box=box.SIMPLE)
        comp_table.add_column("Component", style="cyan")
        comp_table.add_column("Max", justify="right")
        comp_table.add_column("Wins avg", justify="right")
        comp_table.add_column("Losses avg", justify="right")
        comp_table.add_column("Signal", justify="left")

        top_level = ["volume", "momentum", "technical", "pattern"]
        for comp in top_level:
            avgs = result.component_avgs.get(comp, {})
            w_avg = avgs.get("wins", 0)
            l_avg = avgs.get("losses", 0)
            diff = w_avg - l_avg
            sig = "[green]↑ winners score higher[/green]" if diff > 1 else "[red]↓ losses score higher[/red]" if diff < -1 else "[dim]→ neutral[/dim]"
            comp_table.add_row(comp.capitalize(), str(weights.get(comp, "?")), f"{w_avg:.1f}", f"{l_avg:.1f}", sig)
            # Sub-components
            for sub, parent in sub_parents.items():
                if parent != comp:
                    continue
                sub_avgs = result.component_avgs.get(sub, {})
                sw = sub_avgs.get("wins", 0)
                sl = sub_avgs.get("losses", 0)
                if sw == 0 and sl == 0:
                    continue  # skip if no data (non-btst mode)
                sdiff = sw - sl
                ssig = "[green]↑[/green]" if sdiff > 0.5 else "[red]↓[/red]" if sdiff < -0.5 else "[dim]→[/dim]"
                _label_overrides: dict[str, dict[str, str]] = {
                    "swing": {
                        "sma50_score": "sma50 pos", "sma50_slope_score": "sma50 slope",
                        "sma200_score": "sma200 slope", "range_pos_score": "range pos%",
                        # keep btst legacy keys in case old records appear
                        "bb_score": "sma50 pos", "sr_score": "sma200 slope", "vwap_score": "range pos%",
                    },
                    "long":  {"rsi_score": "sma200", "macd_score": "sma50",
                              "price_score": "rsi", "breakout_score": "ret60d (disabled)",
                              "rs_score": "prox52w", "cb_score": "rs vs nifty"},
                }
                label = _label_overrides.get(mode, {}).get(sub) or sub.replace("_score", "").replace("_", " ")
                comp_table.add_row(f"  ↳ {label}", str(sub_weights.get(sub, "?")), f"{sw:.1f}", f"{sl:.1f}", ssig)
        console.print(comp_table)

    # Rejection breakdown
    if result.rejections:
        total_rejected = sum(result.rejections.values())
        rej_table = Table(title=f"Signal Rejection Breakdown ({total_rejected:,} rejected)", box=box.SIMPLE)
        rej_table.add_column("Reason", style="yellow")
        rej_table.add_column("Count", justify="right")
        rej_table.add_column("% of Rejected", justify="right")
        for reason, count in result.rejections.items():
            rej_table.add_row(reason, str(count), f"{count/total_rejected*100:.1f}%")
        console.print(rej_table)

    # P1-6: bought near the stop (within 1×ATR at the open) vs the rest — measure only
    gs = getattr(result, "gap_stats", None) or {}
    if gs.get("near_stop", {}).get("trades") or gs.get("normal", {}).get("trades"):
        gap_table = Table(title="Entry at Open: near stop (<1×ATR) vs normal", box=box.SIMPLE)
        for col in ("Group", "Trades", "Win%", "Avg Ret", "P&L"):
            gap_table.add_column(col, justify="left" if col == "Group" else "right")
        for key, label in (("near_stop", "Near stop"), ("normal", "Normal")):
            g = gs.get(key, {})
            gap_table.add_row(label, str(g.get("trades", 0)), f"{g.get('win_rate', 0):.1f}%",
                              f"{g.get('avg_return_pct', 0):+.2f}%", f"₹{g.get('pnl', 0):+,.0f}")
        console.print(gap_table)
        miss = gs.get("open_missing", {}).get("count", 0)
        if miss:
            console.print(f"[dim]  {miss} entries had no Open price → used previous close[/dim]")

    # Pattern breakdown (long mode only)
    if result.pattern_breakdown:
        base_wr = result.win_rate
        pat_table = Table(title="Multi-week Pattern Validation", box=box.SIMPLE)
        pat_table.add_column("Pattern", style="cyan")
        pat_table.add_column("Trades", justify="right")
        pat_table.add_column("Win%", justify="right")
        pat_table.add_column("Avg Ret", justify="right")
        pat_table.add_column("vs Base", justify="right")
        pat_table.add_column("Without Win%", justify="right")
        for pat, stats in sorted(result.pattern_breakdown.items()):
            delta = stats["vs_base"]
            delta_color = "green" if delta >= 5 else "red" if delta <= -5 else "yellow"
            wr_color = "green" if stats["win_rate"] >= 55 else "red" if stats["win_rate"] < 40 else "yellow"
            pat_table.add_row(
                pat.replace("_", " ").title(),
                str(stats["trades"]),
                f"[{wr_color}]{stats['win_rate']:.1f}%[/{wr_color}]",
                f"{stats['avg_return']:+.2f}%",
                f"[{delta_color}]{delta:+.1f}pp[/{delta_color}]",
                f"{stats['without_win_rate']:.1f}%",
            )
        pat_table.add_row("[dim]— no pattern —[/dim]", str(result.total_trades - sum(s["trades"] for s in result.pattern_breakdown.values())), f"[dim]{base_wr:.1f}%[/dim]", "", "[dim]baseline[/dim]", "")
        console.print(pat_table)

    console.print(f"\n[dim]Full trade log: btst outcomes --source simulation[/dim]")


@cli.command()
@click.argument('symbol')
@click.option('--mode', '-m', default=None, type=click.Choice(['btst', 'swing', 'long', 'auto']), help='Mode: btst (1-5d), swing (7-15d), long (20-30d), auto (best tier). Default: profile default_scan_mode.')
@click.option('--holding-days', '-d', default=None, type=int, help='Holding period in days (1-30)')
@click.option('--exact-days', 'exact_days', is_flag=True, help='Use exactly the specified holding days (disables smart-days)')
def explain(symbol: str, mode: Optional[str], holding_days: Optional[int], exact_days: bool):
    """Explain a signal in plain English using Groq LLM.

    Examples:
      btst explain INFY
      btst explain TCS --mode swing --holding-days 10
    """
    from src.analysis.llm_explainer import explain as llm_explain

    if mode is None:
        from src.storage.profile import UserProfile
        mode = UserProfile().get_default_scan_mode()

    symbol = utils.validate_symbol(symbol)
    holding_days = max(1, min(holding_days or config.DEFAULT_HOLDING_PERIOD, 30))

    screener = BTSTScreener(holding_days=holding_days, mode=mode)

    with console.status(f"[dim]Analysing {symbol.replace('.NS', '').replace('.BO', '')}...[/dim]"):
        analysis = screener.analyze_stock(symbol, exact_days=exact_days)

    if "error" in analysis:
        console.print(f"[red]{analysis['error']}[/red]")
        return

    signal = analysis.get("signal")
    if not signal:
        console.print(f"[dim]No signal for {symbol.replace('.NS', '').replace('.BO', '')}[/dim]")
        return

    # Summary header line
    regime = signal.market_regime or {}
    regime_name = regime.get("regime", "unknown").upper()
    sig_color = {"BUY": "green", "WATCH": "yellow", "AVOID": "red"}.get(signal.signal_type, "dim")
    console.print(
        f"\n[bold]{symbol.replace('.NS','').replace('.BO','')}[/bold]  "
        f"[{sig_color}]{signal.signal_type}[/{sig_color}]  "
        f"[bold]{signal.confidence}/100[/bold]  "
        f"[dim]{mode} · {signal.holding_period_days}d · {regime_name}[/dim]\n"
    )

    llm_explain(signal, mode, console)
