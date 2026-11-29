"""BTST Stock Screener - Signal generation engine."""

import logging
from typing import List, Dict, Optional
from datetime import datetime, timedelta, date
import pandas as pd

from src.core.models import Stock, BTSTSignal
from src.data.client import StockClient
from src.data import DeliveryFetcher
from src.data.futures_fetcher import FuturesFetcher
from src.analysis.market_regime import RegimeDetector
from src.market.breadth import MarketBreadth
from src.market.sector_strength import SectorStrength
from src.core import indicators
from src.core.indicators.volatility import detect_consolidation_breakout, detect_ascending_flag
from src.core.scoring import (
    holding_tier,
    calculate_period_rsi,
    calculate_volume_accumulation_score,
    score_btst,
)
import config

logger = logging.getLogger(__name__)


def _build_stock_from_ohlcv(sym: str, history: "pd.DataFrame", meta: Optional[dict]) -> Optional[Stock]:
    try:
        if history is None or history.empty or len(history) < 2:
            return None
        last = history.iloc[-1]
        prev = history.iloc[-2]
        price = float(last["Close"])
        prev_close = float(prev["Close"])
        if not price or not prev_close or pd.isna(price) or pd.isna(prev_close):
            return None
        vol = int(last["Volume"])
        avg_vol = int(history["Volume"].tail(20).mean()) if len(history) >= 20 else vol
        shares = meta.get("shares_outstanding") if meta else None
        market_cap = int(shares * price) if shares else None
        exchange = "NSE" if sym.endswith(".NS") else "BSE"
        change = price - prev_close
        return Stock(
            symbol=sym,
            company_name=(meta.get("long_name") or sym) if meta else sym,
            exchange=exchange,
            current_price=price,
            previous_close=prev_close,
            open_price=float(last.get("Open", price)),
            day_high=float(last.get("High", price)),
            day_low=float(last.get("Low", price)),
            change=change,
            change_percent=(change / prev_close * 100) if prev_close else 0,
            volume=vol,
            avg_volume_20d=avg_vol if avg_vol > 0 else None,
            volume_spike=(vol / avg_vol) if avg_vol > 0 else None,
            market_cap=market_cap,
            sector=meta.get("sector") if meta else None,
            industry=meta.get("industry") if meta else None,
            timestamp=datetime.now(),
        )
    except Exception as e:
        logger.debug(f"Stock build error {sym}: {e}")
        return None


_RS_LOOKBACK = {
    "btst": config.RS_LOOKBACK_BTST,
    "swing": config.RS_LOOKBACK_SWING,
    "long": config.RS_LOOKBACK_LONG,
}




def _detect_partial_candle(df: pd.DataFrame, now_ist=None) -> bool:
    """Is the last bar of `df` today's still-forming candle?

    Only when the normal session is open AND the last bar is dated today (IST).
    P1-4: the old low-volume guess (< 60% of 20d avg → "partial") was removed — when
    the market is closed every bar is finished; the guess dropped ~21% of real bars
    (quiet days) and scored on the day before. See _volume_may_be_updating for the
    just-after-close info line.
    """
    return _has_forming_bar(df, now_ist)


def _volume_may_be_updating(df: pd.DataFrame, now_ist=None) -> bool:
    """Info only: 15:30–16:00 IST, last bar dated today, volume < threshold × 20d avg →
    yfinance may still be filling today's volume. Never used to drop a bar."""
    if df is None or len(df) < 2:
        return False
    from datetime import time as _t
    from src.market.market_hours import get_current_ist_time
    now_ist = now_ist or get_current_ist_time()
    if _bar_date(df.index[-1]) != now_ist.date() or not (_t(15, 30) <= now_ist.time() < _t(16, 0)):
        return False
    avg = df["Volume"].rolling(20).mean().iloc[-1]
    if pd.isna(avg) or avg <= 0:
        return False
    return bool(df["Volume"].iloc[-1] < avg * config.PARTIAL_CANDLE_VOLUME_THRESHOLD)


def _bar_date(ts) -> date:
    """IST calendar date of a bar timestamp (tz-aware → IST; naive = already local)."""
    from src.market.market_hours import IST
    t = pd.Timestamp(ts)
    return (t.tz_convert(IST) if t.tzinfo else t).date()


def _has_forming_bar(df: pd.DataFrame, now_ist=None) -> bool:
    """Normal session open AND last bar is dated today → today's bar is still forming."""
    if df is None or len(df) <= 1:
        return False
    from src.market.market_hours import get_current_ist_time, is_market_open_simple
    now_ist = now_ist or get_current_ist_time()
    return is_market_open_simple(now_ist) and _bar_date(df.index[-1]) == now_ist.date()


def _stock_from_finished_bar(stock, finished_df: pd.DataFrame):
    """Copy of `stock` with price/range/volume fields taken from the last FINISHED bar.

    Mirrors how the sim builds its Stock (paper_trader.py ~310) so finished-bar
    scoring sees exactly what the sim sees. Sector/industry/market cap kept.
    """
    import copy
    last, prev = finished_df.iloc[-1], finished_df.iloc[-2]
    price, prev_close = float(last["Close"]), float(prev["Close"])
    avg20 = finished_df["Volume"].rolling(20).mean().iloc[-1]
    avg20 = None if pd.isna(avg20) or avg20 <= 0 else float(avg20)
    vol = float(last["Volume"]) if not pd.isna(last["Volume"]) else 0.0
    out = copy.copy(stock)
    updates = dict(
        current_price=price,
        previous_close=prev_close,
        open_price=float(last.get("Open", price)),
        day_high=float(last.get("High", price)),
        day_low=float(last.get("Low", price)),
        change=price - prev_close,
        change_percent=(price - prev_close) / prev_close * 100 if prev_close else 0.0,
        volume=int(vol),
        avg_volume_20d=int(avg20) if avg20 else None,
        volume_spike=(vol / avg20) if avg20 else None,
    )
    for k, v in updates.items():
        setattr(out, k, v)
    return out


# Live-bar warning thresholds (display only — never block a signal)
_DOWN_TODAY_WARN_PCT = -3.0
_NEAR_STOP_FALLBACK_PCT = 1.0  # used only when ATR missing: live price < 1% above stop → noise warning


def _merge_dual_bar(finished_sig, live_sig, live_stock, finished_df: pd.DataFrame):
    """Combine the finished-bar signal (tested → decides BUY) with today's live bar.

    Rules (P0-5, docs/flow-changelog.md):
      - signal_type/confidence come ONLY from the finished bar. Today's move never
        blocks or creates a BUY.
      - entry + current price = live price; R:R recomputed from live entry against
        the finished bar's stop/target levels.
      - live bar passes BUY but finished doesn't → forming=True (shown as FORMING).
      - today's move → warning lines only (down big, below SMA50, past stop/target).
    """
    if finished_sig is None and live_sig is None:
        return None

    scored_date = _bar_date(finished_df.index[-1]).isoformat()
    live_price = round(float(live_stock.current_price), 2)

    if finished_sig is None:
        # Finished bar gave no viable trade (e.g. target too small) — surface the live
        # view for visibility, but it is not a tested BUY.
        out = live_sig.model_copy(deep=True)
        out.forming = out.signal_type == "BUY"
        out.forming_confidence = live_sig.confidence
        if out.signal_type == "BUY":
            out.signal_type = "WATCH"
        out.scored_bar_date = None
        out.reasoning = list(out.reasoning) + [
            "No viable setup on the finished bar — this view is from today's live bar only (untested)"
        ]
        if out.forming:
            out.reasoning.append(
                f"FORMING: passes BUY on today's live bar (conf {live_sig.confidence}) — confirm after 3:30pm close"
            )
        return out

    out = finished_sig.model_copy(deep=True)
    out.scored_bar_date = scored_date
    out.forming_confidence = live_sig.confidence if live_sig is not None else None
    reasons = list(out.reasoning)
    reasons.append(f"Scored on finished bar {scored_date} (today's bar still forming)")

    # Live entry; stop/target levels stay from the finished-bar setup.
    # risk_reward_ratio stays the TESTED (finished-bar) value — recomputing it from the
    # live price against a stop that's now very close gave fake huge R:R (ABB 1:19.8,
    # stop 0.5% away). Live R:R shown as info; near-stop → noise warning. Never blocks.
    out.current_price = live_price
    out.suggested_entry = live_price
    sl, tgt = out.suggested_stop_loss, out.suggested_target
    if sl is not None and tgt is not None and sl < live_price < tgt:
        live_rr = (tgt - live_price) / (live_price - sl)
        reasons.append(f"R:R at live price ₹{live_price:.2f}: 1:{live_rr:.2f} (tested R:R uses finished bar)")
        gap = live_price - sl
        atr = out.atr_value
        near = gap < atr if atr else gap / live_price < _NEAR_STOP_FALLBACK_PCT / 100
        if near:
            gap_txt = f"{gap / atr:.1f}×ATR" if atr else f"{gap / live_price * 100:.1f}%"
            reasons.append(
                f"⚠ Live price only ₹{gap:.2f} ({gap_txt}) above stop ₹{sl:.2f} — "
                "normal daily noise can hit it; live R:R not reliable"
            )
    else:
        if sl is not None and live_price <= sl:
            reasons.append(f"⚠ Live price ₹{live_price:.2f} at/below stop ₹{sl:.2f} today — setup broken intraday")
        elif tgt is not None and live_price >= tgt:
            reasons.append(f"⚠ Live price ₹{live_price:.2f} at/above target ₹{tgt:.2f} today — move already done")

    chg = getattr(live_stock, "change_percent", None)
    if chg is not None and chg <= _DOWN_TODAY_WARN_PCT:
        reasons.append(f"⚠ Down {chg:.1f}% today (live)")
    sma50 = finished_df["Close"].rolling(50).mean().iloc[-1] if len(finished_df) >= 50 else None
    if sma50 is not None and not pd.isna(sma50) and live_price < float(sma50) <= float(finished_df["Close"].iloc[-1]):
        reasons.append(f"⚠ Broke below SMA50 (₹{float(sma50):.2f}) today (live)")

    if out.signal_type != "BUY" and live_sig is not None and live_sig.signal_type == "BUY":
        out.forming = True
        reasons.append(
            f"FORMING: passes BUY on today's live bar (conf {live_sig.confidence}) — confirm after 3:30pm close"
        )
    out.reasoning = reasons
    return out


class BTSTScreener:
    """Stock screening engine with variable holding periods."""

    def __init__(self, holding_days: int = None, period: str = "15d", mode: str = "btst"):
        self.client = StockClient()
        self.holding_days = holding_days or config.DEFAULT_HOLDING_PERIOD
        self.period = period
        self.mode = mode
        self.delivery_fetcher = DeliveryFetcher()
        self.futures_fetcher = FuturesFetcher()
        self.regime_detector = RegimeDetector()
        self.breadth_calculator = MarketBreadth()
        self.sector_strength = SectorStrength()
        # Track symbols where delivery % was unavailable (for CLI warnings)
        self.delivery_unavailable_symbols: set[str] = set()
        # Review fix #3: which date each symbol's delivery came from; set when evening scan
        # had to fall back to an earlier day (today's bhavcopy not published yet).
        self._delivery_dates: dict = {}
        self.delivery_lag_date = None
        # Store current market regime
        self.current_regime: dict = None
        # Mode-specific smart tiers (override class-level default)
        if mode == "swing":
            self._smart_tiers = [config.SWING_HOLD_DAYS]  # P3-2: sim-validated hold only
        elif mode == "long":
            self._smart_tiers = [20, 25, 30]
        elif mode == "auto":
            self._smart_tiers = [1, 3, 5, 7, 10, 15, 20, 25, 30]
        else:  # btst (default)
            self._smart_tiers = [1, 3, 5]

    def _get_delivery(self, symbol: str) -> Optional[float]:
        """Authoritative delivery %: last completed trading day from bhavcopy DB.

        Bhavcopy (one CSV/day, all EQ stocks) is loaded by bulk_refresh_delivery() at
        scan start. Reading from it is deterministic and complete — no per-symbol NSE
        flap. Falls back to live per-symbol fetch only when the DB has no row (brand-new
        listing or a holiday gap before bulk_refresh catches up).
        """
        from src.data.delivery_history import get_latest_bulk_date, get_historical_delivery
        clean = symbol.replace(".NS", "").replace(".BO", "")
        # Review fix #3: delivery dated like the bar being scored (= sim). Evening scan → today's
        # file (refresh loads it after ~18:00); before it's out → latest earlier day, flagged.
        target = self._delivery_target_date()
        if target is not None:
            val = get_historical_delivery(clean, target)
            if val is not None:
                self._delivery_dates[clean] = target
                return val
        bulk_date = get_latest_bulk_date()
        if bulk_date is not None and (target is None or bulk_date <= target):
            val = get_historical_delivery(clean, bulk_date)
            if val is not None:
                self._delivery_dates[clean] = bulk_date
                if target is not None and bulk_date < target:
                    self.delivery_lag_date = bulk_date
                return val
        return self.delivery_fetcher.get_delivery_percent(symbol)  # fallback: live

    def _delivery_target_date(self):
        try:
            from src.market.market_hours import expected_last_bar, get_current_ist_time
            return expected_last_bar(get_current_ist_time())
        except Exception:
            return None

    def set_holding_period(self, days: int):
        """Set the target holding period in days."""
        self.holding_days = max(1, min(days, 30))  # Limit to 1-30 days

    def _effective_mode(self, holding_days: int) -> str:
        """Map holding days to scoring mode. Used when self.mode == 'auto'."""
        if holding_days <= 5:
            return "btst"
        elif holding_days <= 15:
            return "swing"
        else:
            return "long"

    def scan_stock(self, symbol: str, holding_days: int = None, exact_days: bool = False) -> Optional[BTSTSignal]:
        """Scan a single stock and generate trading signal.

        Always fetches 3mo of data for accurate indicator calculation
        (RSI needs 14+ candles with Wilder's smoothing warmup).
        """
        if holding_days:
            self.set_holding_period(holding_days)

        stock = self.client.fetch_stock(symbol)
        if not stock:
            return None

        # Long/auto/swing need SMA200 — requires 1y of data (200+ candles).
        # Swing added (pullback-entry): uptrend guard + SMA200 slope need 220+ bars;
        # 3mo (~63 bars) silently skipped SMA200 in live, diverging from the 1y sim.
        fetch_period = "1y" if self.mode in ("long", "auto", "swing") else "3mo"
        history = self.client.fetch_history(symbol, period=fetch_period)
        if history.empty:
            return None

        delivery_pct = self._get_delivery(symbol)
        earnings_date = self.client.fetch_earnings_date(symbol)

        if self.mode in ("long", "auto"):
            from src.analysis.fundamentals_fetcher import fetch_fundamentals
            fundamentals_result = fetch_fundamentals(symbol)
        else:
            from src.analysis.fundamentals_fetcher import load_from_cache_only
            fundamentals_result = load_from_cache_only(symbol)

        return self._signal_dual_bar(stock, history, delivery_pct, earnings_date, self.holding_days,
                                     fundamentals_result, exact_days=exact_days)

    # Tier representatives for smart-days evaluation
    _SMART_TIERS = [5, 15, 25]
    _MIN_TARGET_PCT = 2.0  # Never suggest a trade with < 2% target

    def calculate_signal_from_df(
        self,
        symbol: str,
        df: pd.DataFrame,
        holding_days: int = 1,
        stock: Stock = None,
        force_fresh: bool = False,
        exact_days: bool = False,
        delivery_pct: Optional[float] = None,
        earnings_date=None,
        fundamentals_result=None,
        _delivery_prefetched: bool = False,
        _earnings_prefetched: bool = False,
        _fundamentals_prefetched: bool = False,
        fii_signal: Optional[dict] = None,
    ) -> Optional[BTSTSignal]:
        """Generate signal from a pre-fetched DataFrame.

        Pass delivery_pct / earnings_date / fundamentals_result (with _*_prefetched=True)
        to skip per-symbol HTTP calls — used by the bulk scan path.
        """
        if df is None or df.empty:
            return None

        if stock is None:
            stock = self.client.fetch_stock(symbol, force_fresh=force_fresh)
            if not stock:
                return None

        if not _delivery_prefetched:
            delivery_pct = self._get_delivery(symbol)
        if not _earnings_prefetched:
            earnings_date = self.client.fetch_earnings_date(symbol)
        if not _fundamentals_prefetched:
            if self.mode in ("long", "auto"):
                from src.analysis.fundamentals_fetcher import fetch_fundamentals
                fundamentals_result = fetch_fundamentals(symbol)
            else:
                from src.analysis.fundamentals_fetcher import load_from_cache_only
                fundamentals_result = load_from_cache_only(symbol)

        if delivery_pct is None:
            clean = symbol.replace(".NS", "").replace(".BO", "")
            if clean not in self.delivery_unavailable_symbols:
                self.delivery_unavailable_symbols.add(clean)

        return self._signal_dual_bar(stock, df, delivery_pct, earnings_date, holding_days,
                                     fundamentals_result, exact_days=exact_days, fii_signal=fii_signal)

    def _signal_dual_bar(
        self,
        stock: Stock,
        df: pd.DataFrame,
        delivery_pct: Optional[float],
        earnings_date,
        holding_days: int,
        fundamentals_result=None,
        exact_days: bool = False,
        fii_signal: Optional[dict] = None,
    ) -> Optional[BTSTSignal]:
        """Entry point for live signals (scan + analyze). P0-5, docs/flow-changelog.md.

        No forming bar (market closed, or no bar for today yet) → old single path.
        Forming bar (9:15–15:30 and last bar dated today) → score twice:
          1. finished bars only (df minus today) + Stock rebuilt from that bar
             → decides BUY/HOLD/WATCH + confidence (what the sim validated)
          2. full df incl. today's live bar → only for the FORMING flag
        then _merge_dual_bar: live entry price, warnings, forming flag.
        """
        def _run(s, d, assume_complete):
            if exact_days:
                return self._generate_signal_from_df(
                    s, d, holding_days, delivery_pct, earnings_date, fundamentals_result,
                    fii_signal=fii_signal, assume_complete=assume_complete,
                )
            return self._best_tier_signal(
                s, d, delivery_pct, earnings_date, holding_days, fundamentals_result,
                fii_signal=fii_signal, assume_complete=assume_complete,
            )

        if not _has_forming_bar(df):
            sig = _run(stock, df, assume_complete=False)
            if sig is not None and len(df):
                sig.scored_bar_date = _bar_date(df.index[-1]).isoformat()
                if _volume_may_be_updating(df):
                    sig.reasoning = list(sig.reasoning) + [
                        "ℹ Today's volume looks low just after close — yfinance may still be updating; re-scan after 4pm"
                    ]
            return sig

        finished_df = df.iloc[:-1]
        if len(finished_df) < 2:
            return _run(stock, df, assume_complete=False)
        finished_stock = _stock_from_finished_bar(stock, finished_df)
        finished_sig = _run(finished_stock, finished_df, assume_complete=True)
        live_sig = _run(stock, df, assume_complete=True)
        return _merge_dual_bar(finished_sig, live_sig, stock, finished_df)

    def _best_tier_signal(
        self,
        stock: Stock,
        df: pd.DataFrame,
        delivery_pct: Optional[float],
        earnings_date,
        requested_days: int,
        fundamentals_result=None,
        fii_signal: Optional[dict] = None,
        assume_complete: bool = False,
    ) -> BTSTSignal:
        """Score tier representatives, return the best viable signal.

        assume_complete=True: treat df's last bar as finished (no partial-candle drop).
        Used by _signal_dual_bar, which has already split finished vs live bars.

        Selection logic:
        1. Filter: min target 2%, regime-aware max tier (bear=15d, sideways=25d, bull=any)
        2. Rank by: (confidence / effective_threshold) * risk_reward  — A2 composite
        3. Fallback: if nothing passes filters, use requested_days
        """
        regime = self.get_market_regime().get("regime", "unknown")

        # Regime-aware max holding days
        if regime == "bear":
            max_days = 15
        elif regime == "sideways":
            max_days = 25
        else:
            max_days = 30

        allowed_tiers = [d for d in self._smart_tiers if d <= max_days]

        # Compute indicators + S/R once — reused across all tier iterations
        pre_df = indicators.calculate_all_indicators(df)
        pre_support, pre_resistance = indicators.calculate_swing_support_resistance(pre_df)

        # Pre-compute RSI for all three periods — avoids 9× EWM on same data in auto mode
        close = pre_df["Close"]
        _rsi_cache = {
            p: (calculate_period_rsi(close, p) if len(close) >= p + 5 else None)
            for p in (14, 21, 28)
        }
        _tier_rsi = {"short": _rsi_cache[14], "medium": _rsi_cache[21], "long": _rsi_cache[28]}

        # Prefetch FII signal once — reused across all tier iterations (skip if caller already fetched)
        _fii_signal: Optional[dict] = fii_signal
        if _fii_signal is None:
            try:
                from src.data.fii_fetcher import store_fii_today, get_fii_signal
                store_fii_today()
                _fii_signal = get_fii_signal(lookback_days=5)
            except Exception:
                pass

        candidates = []
        for days in allowed_tiers:
            sig = self._generate_signal_from_df(
                stock, df, days, delivery_pct, earnings_date, fundamentals_result,
                precomputed_df=pre_df,
                precomputed_support=pre_support,
                precomputed_resistance=pre_resistance,
                precomputed_rsi=_tier_rsi[holding_tier(days)],
                fii_signal=_fii_signal,
                assume_complete=assume_complete,
            )
            if sig is None:
                continue
            # Filter: skip tiers where target is too small to be worth the trade
            target_pct = (sig.suggested_target - sig.suggested_entry) / sig.suggested_entry * 100 if sig.suggested_entry and sig.suggested_target else 0
            if target_pct < self._MIN_TARGET_PCT:
                continue
            candidates.append((sig, target_pct))

        if not candidates:
            # Clamp to nearest valid tier — requested_days may be outside this mode's tiers
            # (e.g. btst mode + --holding-days 7 would use swing-tier days with btst weights)
            clamped_days = min(allowed_tiers, key=lambda d: abs(d - requested_days)) if allowed_tiers else requested_days
            fallback = self._generate_signal_from_df(
                stock, df, clamped_days, delivery_pct, earnings_date, fundamentals_result,
                precomputed_df=pre_df,
                precomputed_support=pre_support,
                precomputed_resistance=pre_resistance,
                precomputed_rsi=_tier_rsi[holding_tier(clamped_days)],
                fii_signal=_fii_signal,
                assume_complete=assume_complete,
            )
            if fallback is None:
                return None
            fallback_target_pct = (
                (fallback.suggested_target - fallback.suggested_entry) / fallback.suggested_entry * 100
                if fallback.suggested_entry and fallback.suggested_target else 0
            )
            return fallback if fallback_target_pct >= self._MIN_TARGET_PCT else None

        def _score(item):
            sig, _ = item
            tier = holding_tier(sig.holding_period_days)
            eff_mode = self._effective_mode(sig.holding_period_days) if self.mode == "auto" else self.mode
            threshold = self._compute_effective_threshold(
                regime, tier, eff_mode, delivery_available=sig.delivery_available
            )
            proximity = sig.confidence / threshold
            rr = sig.risk_reward_ratio or 0
            return proximity * rr

        best_sig, _ = max(candidates, key=_score)
        best_sig.suggested_holding_days = best_sig.holding_period_days
        return best_sig

    def _generate_signal_from_df(
        self,
        stock: Stock,
        history_df: pd.DataFrame,
        holding_days: int = 1,
        delivery_pct: Optional[float] = None,
        earnings_date: Optional[date] = None,
        fundamentals_result=None,
        precomputed_df: Optional[pd.DataFrame] = None,
        precomputed_support: Optional[float] = None,
        precomputed_resistance: Optional[float] = None,
        precomputed_rsi: Optional[float] = None,
        fii_signal: Optional[dict] = None,
        assume_complete: bool = False,
    ) -> BTSTSignal:
        """Generate trading signal from a single DataFrame.

        All indicator calculations and scoring use this ONE DataFrame.
        No internal fetch calls.

        Pass precomputed_df / precomputed_support / precomputed_resistance to skip
        redundant recomputation when called in a tight loop (e.g. _best_tier_signal).
        """
        tier = holding_tier(holding_days)
        eff_mode = self._effective_mode(holding_days) if self.mode == "auto" else self.mode

        # Reuse pre-computed indicators when available (avoids 9× redundant work in auto mode)
        if precomputed_df is not None:
            df = precomputed_df
        else:
            df = indicators.calculate_all_indicators(history_df)

        # Compute holding-period-appropriate RSI
        close = df['Close']
        if tier == "short":
            rsi_period = 14  # RSI-14 acceptable for 1-5d with corrected zones
        elif tier == "medium":
            rsi_period = 14  # RSI-14 is standard for 7-15d swing
        else:
            rsi_period = 21  # RSI-21 less lagged than RSI-28 for 20-30d

        period_rsi = precomputed_rsi if precomputed_rsi is not None else (
            calculate_period_rsi(close, rsi_period) if len(close) >= rsi_period + 5 else None
        )

        latest = df.iloc[-1]
        if precomputed_support is not None:
            support, resistance = precomputed_support, precomputed_resistance
        else:
            support, resistance = indicators.calculate_swing_support_resistance(df)

        # Market structure fields for LLM enrichment (ADX already computed by calculate_all_indicators)
        _adx_raw = df.iloc[-1].get('ADX')
        adx_value = round(float(_adx_raw), 1) if _adx_raw is not None and not pd.isna(_adx_raw) else None
        if len(df) >= 252:
            week_52_high = round(float(df['High'].tail(252).max()), 2)
            week_52_low = round(float(df['Low'].tail(252).min()), 2)
        else:
            week_52_high = None
            week_52_low = None

        # --- Partial-candle detection (computed early: RS must use completed bar) ---
        # Today's intraday bar moves price/volume continuously during the session.
        # Scoring uses the completed candle (yesterday) while today's bar is forming;
        # RS must do the same or its endpoint drifts every fetch → non-deterministic signals.
        is_partial_candle = (not assume_complete) and _detect_partial_candle(df)
        completed_row = df.iloc[-2] if is_partial_candle else latest
        completed_df = df.iloc[:-1] if is_partial_candle else df

        # --- Relative Strength vs Nifty ---
        rs_value = None
        rs_lookback = _RS_LOOKBACK.get(eff_mode, config.RS_LOOKBACK_SWING)
        regime = self.get_market_regime()
        nifty_history = regime.get("nifty_history")
        if nifty_history is not None and not nifty_history.empty and len(completed_df) >= rs_lookback + 1:
            # Normalize both indexes to tz-naive IST trading dates before alignment.
            # yf.download() returns tz-naive local dates; yf.Ticker().history() returns
            # IST midnight. Drop tz WITHOUT converting to UTC first — UTC turns IST
            # midnight into 18:30 of the previous day and shifts every date back one.
            # Use completed_df (drops today's partial bar) so the RS endpoint is a closed
            # candle. Nifty endpoint auto-drops today too: nifty_tail aligns to stock dates
            # via isin(), and today's date is absent from completed_df.
            df_idx = completed_df.copy()
            if df_idx.index.tz is not None:
                df_idx.index = df_idx.index.tz_localize(None)
            df_idx.index = df_idx.index.normalize()  # floor to midnight
            nifty_idx = nifty_history.copy()
            if nifty_idx.index.tz is not None:
                nifty_idx.index = nifty_idx.index.tz_localize(None)
            nifty_idx.index = nifty_idx.index.normalize()
            # Align dates: only use trading days present in both series
            nifty_tail = nifty_idx[nifty_idx.index.isin(df_idx.index)].tail(rs_lookback + 1)
            stock_tail = df_idx[df_idx.index.isin(nifty_tail.index)].tail(rs_lookback + 1)
            if len(nifty_tail) >= rs_lookback and len(stock_tail) >= rs_lookback:
                rs_result = indicators.calculate_relative_strength(stock_tail, nifty_tail, period=rs_lookback)
                if "error" not in rs_result:
                    rs_value = round(rs_result["stock_return_pct"] - rs_result["benchmark_return_pct"], 2)

        # RS delta 1d: today's stock change minus today's Nifty change (BTST only)
        rs_delta_1d = None
        if nifty_history is not None and len(nifty_history) >= 2:
            try:
                nifty_chg_1d = (
                    float(nifty_history['Close'].iloc[-1]) - float(nifty_history['Close'].iloc[-2])
                ) / float(nifty_history['Close'].iloc[-2]) * 100
                rs_delta_1d = round(stock.change_percent - nifty_chg_1d, 2)
            except Exception:
                pass

        confidence = 0
        reasoning = []
        fundamentals_score = None
        futures_premium = None  # populated only in btst mode
        delivery_trend_available = False  # populated only in long mode

        # --- Delivery Z-Score (passive accumulation) ---
        # Score the last COMPLETED trading day's delivery vs the 60 days before it
        # (get_delivery_zscore_as_of — same look-ahead-free path the simulator uses).
        # Baseline history is maintained by bulk_refresh_delivery (bhavcopy); we no
        # longer record_delivery() the live value — that polluted history with
        # intraday partials.
        delivery_zscore = None
        clean_sym = stock.symbol.replace('.NS', '').replace('.BO', '')
        if delivery_pct is not None:
            try:
                from src.data.delivery_history import get_latest_bulk_date, get_delivery_zscore_as_of
                z_date = self._delivery_dates.get(clean_sym) or get_latest_bulk_date()  # same day as delivery_pct
                if z_date is not None:
                    delivery_zscore = get_delivery_zscore_as_of(clean_sym, z_date)
            except Exception:
                pass

        # Compute once — passed to scoring AND used for reasoning (avoids double call)
        is_cb, cb_compression_ratio = detect_consolidation_breakout(df)

        # Ascending flag detection — mode-specific thresholds (researched from Bulkowski + practitioner sources)
        # BTST: high & tight flag (strict retracement 20%, tight volume dry-up 70%)
        # Swing: standard flag (Bulkowski "ideally <33% retracement", 80% volume threshold)
        # Regime bonus applied below after confidence is summed.
        if eff_mode == "btst":
            is_flag, flag_pole_pct = detect_ascending_flag(
                df, pole_bars=5, flag_bars=2,
                min_pole_pct=6.0, max_retrace_ratio=0.20, vol_ratio=0.70,
                pole_slides=3,  # scan 3 pole positions — catches recent catalysts
            )
        elif eff_mode == "swing":
            is_flag, flag_pole_pct = detect_ascending_flag(
                df, pole_bars=10, flag_bars=5,
                min_pole_pct=5.0, max_retrace_ratio=0.33, vol_ratio=0.80,
            )
        else:
            is_flag, flag_pole_pct = False, 0.0

        # --- India VIX gate (long mode only) ---
        # High VIX = elevated fear, sharp reversals likely → 20-30d holds get stopped out
        # Fail-open: if VIX fetch fails, gate is skipped (don't block on data unavailability)
        if eff_mode == "long":
            try:
                from src.data.vix_fetcher import get_india_vix
                vix = get_india_vix()
                if vix is not None and vix > config.VIX_LONG_GATE:
                    reasoning.append(f"India VIX {vix:.1f} above {config.VIX_LONG_GATE} gate — elevated volatility, positional holds risky")
                    return BTSTSignal(
                        symbol=stock.symbol, signal_type="HOLD", confidence=0,
                        volume_score=0, momentum_score=0, technical_score=0,
                        pattern_score=0, reasoning=reasoning,
                        current_price=stock.current_price,
                        suggested_entry=stock.current_price,
                        suggested_target=stock.current_price,
                        suggested_stop_loss=stock.current_price,
                        holding_period_days=holding_days,
                        risk_reward_ratio=0.0, mode=eff_mode,
                        volume_spike_score=0, volume_accum_score=0, delivery_score=0,
                    )
            except Exception:
                pass

        if eff_mode == "swing":
            from src.core.scoring_swing import (
                calculate_swing_volume_score,
                calculate_swing_momentum_score,
                calculate_swing_technical_score,
                calculate_swing_pattern_score,
            )
            _svol = calculate_swing_volume_score(
                stock, completed_row, df, delivery_pct, delivery_zscore=delivery_zscore
            )
            volume_score = _svol.total
            volume_spike_score = _svol.spike_score
            accumulation_score = _svol.accum_score
            delivery_score = _svol.delivery_score
            delivery_available = _svol.delivery_available
            if not delivery_available:
                clean = stock.symbol.replace('.NS', '').replace('.BO', '')
                if clean not in self.delivery_unavailable_symbols:
                    self.delivery_unavailable_symbols.add(clean)
            confidence += volume_score

            _smom = calculate_swing_momentum_score(stock, completed_row, df, rs_value=rs_value, consolidation_breakout=is_cb, regime=regime.get("regime", "unknown"))
            momentum_score = _smom.total
            confidence += momentum_score

            _stech = calculate_swing_technical_score(completed_row, support, resistance, period_rsi, df=df)
            technical_score = _stech.total
            confidence += technical_score

            pattern_score, close_pos, detected_pattern = calculate_swing_pattern_score(
                stock, completed_row, support, resistance, df=completed_df
            )
            confidence += pattern_score
        elif eff_mode == "long":
            # Market cap filter: small caps excluded; mid caps require flat base
            _mktcap = stock.market_cap
            if _mktcap is not None:
                if _mktcap < 20e9:
                    return None  # small cap — skip long mode
                pass  # mid caps scored normally; flat base gives bonus below

            from src.core.scoring_long import (
                calculate_long_volume_score,
                calculate_long_momentum_score,
                calculate_long_technical_score,
                calculate_long_fundamentals_score,
            )
            from src.data.delivery_history import get_delivery_trend_score
            delivery_available = delivery_pct is not None
            delivery_score = 0
            accumulation_score = 0
            volume_spike_score = 0   # long mode has no spike component
            close_pos = 0.0
            detected_pattern = None

            if not delivery_available:
                if clean_sym not in self.delivery_unavailable_symbols:
                    self.delivery_unavailable_symbols.add(clean_sym)

            delivery_trend = get_delivery_trend_score(clean_sym)
            delivery_trend_available = delivery_trend is not None

            _lvol = calculate_long_volume_score(stock, completed_row, df, delivery_trend_score=delivery_trend, delivery_zscore=delivery_zscore)
            volume_score = _lvol.total
            accumulation_score = _lvol.accum_pts
            delivery_score = _lvol.delivery_pts
            _lmom = calculate_long_momentum_score(stock, completed_row, df, period_rsi, rs_value=rs_value, regime=regime.get("regime", "unknown"))
            momentum_score = _lmom.total
            _ltech = calculate_long_technical_score(completed_row, df)
            technical_score = _ltech.total
            pattern_score = 0

            # Fundamentals as binary gate — weak fundamentals (score ≤ 1/5) → reject entry
            # Does not contribute pts; PE/D/E don't change in 20-30d (not a timing signal)
            if fundamentals_result is not None and fundamentals_result.score is not None:
                if fundamentals_result.score <= config.FUNDAMENTALS_WEAK_THRESHOLD:
                    reasoning.append(
                        f"Fundamentals gate: score {fundamentals_result.score}/5 ({fundamentals_result.detail}) — hard exclude"
                    )
                    return BTSTSignal(
                        symbol=stock.symbol, signal_type="HOLD", confidence=0,
                        volume_score=0, momentum_score=0, technical_score=0,
                        pattern_score=0, reasoning=reasoning,
                        current_price=stock.current_price,
                        suggested_entry=stock.current_price,
                        suggested_target=stock.current_price,
                        suggested_stop_loss=stock.current_price,
                        holding_period_days=holding_days,
                        risk_reward_ratio=0.0, mode=eff_mode,
                        volume_spike_score=0, volume_accum_score=0, delivery_score=0,
                    )
            fundamentals_score = calculate_long_fundamentals_score(fundamentals_result)
            _raw = volume_score + momentum_score + technical_score
            # Normalise to 0-100 (max raw = LONG_VOLUME+MOMENTUM+TECHNICAL = 90)
            # Keeps scale consistent with paper_trader and makes pattern adjustments meaningful.
            _long_max = config.LONG_VOLUME_WEIGHT + config.LONG_MOMENTUM_WEIGHT + config.LONG_TECHNICAL_WEIGHT
            confidence += min(round(_raw * 100 / _long_max), 100) if _long_max > 0 else 0

            # Pattern bonuses/penalties — mirror paper_trader exactly
            from src.core.patterns_long import (
                detect_flat_base as _dfb_long,
                detect_ascending_triangle as _dat_long,
                detect_vcp as _dvcp_long,
                detect_cup_handle as _dch_long,
            )
            _regime_str = regime.get("regime", "unknown")
            if _dfb_long(completed_df)[0]:
                confidence = min(confidence + config.LONG_FLAT_BASE_BONUS, 100)
            if _dat_long(completed_df)[0]:
                confidence = max(0, confidence - 8)   # consistently -21pp WR
            if _dvcp_long(completed_df)[0]:
                confidence = max(0, confidence - 8)   # consistently low WR in sim
            _dch_detected, _dch_depth = _dch_long(completed_df, regime=_regime_str)
            if _dch_detected:
                reasoning.append(f"Cup-and-handle detected (depth {_dch_depth:.1f}%) — observation only, no confidence adjustment")
        else:
            # BTST mode: unified scoring pipeline (shared with sim)
            futures_premium = self.futures_fetcher.get_futures_premium(stock.symbol)
            _r = score_btst(
                stock, df, completed_row, completed_df, tier,
                delivery_pct, delivery_zscore, rs_value, rs_delta_1d,
                futures_premium, is_cb, support, resistance, period_rsi,
                regime.get("regime", "unknown"), stock.symbol,
            )
            volume_spike_score = _r.vol.spike_score
            delivery_score = _r.vol.delivery_score
            accumulation_score = _r.vol.accum_score
            volume_score = _r.vol.total
            momentum_score = _r.mom.total
            technical_score = _r.tech.total
            pattern_score = _r.pattern_score
            close_pos = _r.close_pos
            detected_pattern = _r.detected_pattern
            delivery_available = _r.delivery_available
            confidence += _r.confidence

            if not delivery_available:
                clean = stock.symbol.replace('.NS', '').replace('.BO', '')
                if clean not in self.delivery_unavailable_symbols:
                    self.delivery_unavailable_symbols.add(clean)

        # Long mode uses wider SL caps — 2.5% is noise-level for 30d holds
        _sl_large = config.MAX_STOP_LOSS_LARGE_CAP_LONG if eff_mode == "long" else config.MAX_STOP_LOSS_LARGE_CAP
        _sl_midsmall = config.MAX_STOP_LOSS_MIDSMALL_CAP_LONG if eff_mode == "long" else config.MAX_STOP_LOSS_MIDSMALL_CAP
        # Long mode uses 2× ATR SL — sim shows 54% SL hit rate at 1.5×; normal 25d noise exceeds 1.5× ATR
        _sl_mult = config.ATR_STOP_LOSS_MULTIPLIER_LONG if eff_mode == "long" else config.ATR_STOP_LOSS_MULTIPLIER

        # Bug 9 fix: pass market_cap_category so mid/small-caps get their wider
        # target+SL caps. Omitting it defaulted to large_cap → mid/small winners
        # capped short and SLs too tight (stopped on normal mid-cap noise).
        _mcap_cat = "large_cap" if (stock.market_cap or 0) >= 2e12 else "mid_cap"

        risk_metrics = indicators.get_dynamic_target(
            historical_df=df,
            holding_days=holding_days,
            atr_period=14,
            multiplier_per_day=config.ATR_TARGET_MULTIPLIER,
            max_target_large_cap=config.MAX_TARGET_LARGE_CAP,
            max_target_midsmall_cap=config.MAX_TARGET_MIDSMALL_CAP,
            market_cap_category=_mcap_cat,
            atr_stop_loss_multiplier=_sl_mult,
            max_stop_loss_large_cap=_sl_large,
            max_stop_loss_midsmall_cap=_sl_midsmall,
            support_level=round(support, 2) if support else None,
            pullback_mode=(config.SWING_PULLBACK_ENABLED and eff_mode == "swing"),
        )
        if risk_metrics is None:
            return None

        entry = risk_metrics["entry"] or stock.current_price
        stop_loss = risk_metrics["stop_loss_price"] or entry * 0.98
        target = risk_metrics["target_price"] or entry * 1.04
        risk_reward = risk_metrics["risk_reward"]

        # --- ATR Volatility Filter ---
        # Penalise stocks with excessive daily volatility. High ATR% means wide
        # overnight gap risk (BTST) and noisy SL execution. Thresholds widen with
        # holding period since multi-day trades can absorb more daily noise.
        daily_move_pct = risk_metrics.get("daily_move_pct", 0)
        if daily_move_pct > 0:
            if tier == "short":
                warn_threshold  = config.ATR_VOLATILITY_WARN_SHORT
                heavy_threshold = config.ATR_VOLATILITY_HEAVY_SHORT
            elif tier == "medium":
                warn_threshold  = config.ATR_VOLATILITY_WARN_MED
                heavy_threshold = config.ATR_VOLATILITY_HEAVY_MED
            else:  # long
                warn_threshold  = config.ATR_VOLATILITY_WARN_LONG
                heavy_threshold = config.ATR_VOLATILITY_HEAVY_LONG

            if daily_move_pct > heavy_threshold:
                confidence -= 10
                reasoning.append(f"High volatility: ATR {daily_move_pct:.1f}% > {heavy_threshold:.0f}% threshold — risky for {tier}-term hold")
            elif daily_move_pct > warn_threshold:
                confidence -= 5
                reasoning.append(f"Elevated volatility: ATR {daily_move_pct:.1f}% > {warn_threshold:.0f}% — position size carefully")

        # --- Sector Strength Filter ---
        # A BUY in a weak sector is less reliable. Bonus for confirmed strong sector.
        sector_adj, sector_reason = self.sector_strength.get_adjustment(stock.sector, stock.industry)
        if sector_adj != 0:
            confidence += sector_adj
            reasoning.append(sector_reason)

        # --- Market Breadth Gate ---
        # A stock-level BUY signal is less reliable when broad market participation
        # is weak (few stocks above SMA20). This catches distribution phases where
        # a few large-caps hold the index up while the rest deteriorate.
        breadth_penalty, breadth_reason = self.breadth_calculator.get_penalty()
        if breadth_penalty > 0:
            confidence -= breadth_penalty
            reasoning.append(breadth_reason)

        # --- Earnings Filter ---
        # Holding through a results announcement carries unpredictable gap risk.
        # Gate: if earnings fall within the holding period → force HOLD regardless of score.
        # Pre-announcement zone (within 2 extra days): apply -10 confidence penalty.
        earnings_days_away = None
        if earnings_date is not None:
            earnings_days_away = (earnings_date - date.today()).days
            hold_gate = min(holding_days, 7)          # cap at 7 days even for long holds
            pre_zone  = hold_gate + 2                 # 2-day pre-announcement buffer
            if 0 <= earnings_days_away <= hold_gate:
                # Earnings fall inside the holding window — force downgrade after signal calc
                reasoning.append(f"Earnings on {earnings_date.strftime('%d %b')} — holding through results, gap risk")
            elif earnings_days_away <= pre_zone:
                confidence -= 10
                reasoning.append(f"Earnings approaching ({earnings_date.strftime('%d %b')}, {earnings_days_away}d away) — pre-results volatility")

        # Delivery z-score reasoning line
        if delivery_zscore is not None:
            z_label = "above avg" if delivery_zscore > 0 else "below avg"
            reasoning.append(f"Delivery z-score: {delivery_zscore:+.2f} ({z_label} vs 60d baseline)")

        # RS reasoning line
        if rs_value is not None:
            direction = "outperforming" if rs_value >= 0 else "underperforming"
            reasoning.append(f"RS ({rs_lookback}d vs Nifty): {rs_value:+.1f}% — {direction} index")

        # Futures premium reasoning line (BTST only, market hours only)
        if futures_premium is not None:
            if futures_premium > config.FUTURES_PREMIUM_HIGH:
                reasoning.append(f"Futures premium: {futures_premium:+.3f}% — strong bullish overnight expectation (+3pts)")
            elif futures_premium > config.FUTURES_PREMIUM_MID:
                reasoning.append(f"Futures premium: {futures_premium:+.3f}% — mild bullish expectation (+1pt)")
            elif futures_premium < config.FUTURES_DISCOUNT_THRESHOLD:
                reasoning.append(f"Futures discount: {futures_premium:+.3f}% — market expects downside (-3pts)")

        # Consolidation breakout reasoning line (is_cb/cb_compression_ratio computed once above)
        # Swing: CB bonus intentionally removed — expansion ATR universe can't have compression.
        # Show as observation only; bonus only applies in BTST (via score_btst).
        if is_cb:
            _cb_quality = {1: "weak", 2: "good", 3: "strong"}.get(is_cb, "weak")
            if eff_mode == "btst":
                _cb_bonus = config.CONSOLIDATION_BREAKOUT_BONUS if is_cb >= 3 else (max(1, config.CONSOLIDATION_BREAKOUT_BONUS - 1) if is_cb == 2 else max(1, config.CONSOLIDATION_BREAKOUT_BONUS // 3))
                reasoning.append(f"Consolidation breakout ({_cb_quality}): ATR compressed to {cb_compression_ratio:.0%} of 20d avg (+{_cb_bonus}pts)")
            else:
                reasoning.append(f"Consolidation breakout ({_cb_quality}): ATR compressed to {cb_compression_ratio:.0%} of 20d avg (observation only — no bonus in {eff_mode} mode)")

        # Ascending flag bonus — regime-weighted (bull=full, sideways=partial, bear=0)
        if is_flag and eff_mode in ("btst", "swing"):
            _regime_name = regime.get("regime", "unknown")
            flag_bonus = self._FLAG_REGIME_BONUS[eff_mode].get(_regime_name, 0)
            if flag_bonus > 0:
                confidence += flag_bonus
                reasoning.append(
                    f"Ascending flag: {flag_pole_pct:.1f}% pole + tight consolidation + volume dry-up (+{flag_bonus}pts)"
                )

        # Weak fundamentals gap-down risk filter (btst only — long uses full scorer).
        # Swing removed (P3-5, 2026-11-28): scan never fetched fundamentals, analyze applied it only
        # when cached, sim can't (no history) → random + untested. analyze still shows the info line.
        if eff_mode == "btst":
            if (fundamentals_result is not None
                    and fundamentals_result.score is not None
                    and fundamentals_result.score <= config.FUNDAMENTALS_WEAK_THRESHOLD):
                confidence -= config.FUNDAMENTALS_WEAK_PENALTY
                reasoning.append(
                    f"Weak fundamentals ({fundamentals_result.score}/5: {fundamentals_result.detail}) — elevated gap-down risk (-{config.FUNDAMENTALS_WEAK_PENALTY}pts)"
                )

        # R:R penalty — poor risk/reward reduces confidence proportionally instead of
        # hard-blocking the signal. Allows RS gate and other quality signals to compensate;
        # genuinely bad setups still fall below threshold naturally.
        # risk_reward=0 means risk=0 (stop at entry price) — get_dynamic_target returns None
        # before reaching here when target<=SL, so rr=0 is not reachable in practice.
        _rr_floor = (
            config.MIN_RISK_REWARD_SWING if eff_mode == "swing"
            else config.MIN_RISK_REWARD_LONG if eff_mode == "long"
            else config.MIN_RISK_REWARD
        )
        if risk_reward < _rr_floor:
            rr_penalty = min(round((_rr_floor - risk_reward) * 10), 15)
            if rr_penalty > 0:
                confidence -= rr_penalty
                reasoning.append(f"R:R {risk_reward:.2f} below {_rr_floor:.1f} — reduced confidence (-{rr_penalty}pts)")

        # Determine signal type from updated confidence
        signal_type = self._determine_signal_type(confidence, stock, tier=tier, delivery_available=delivery_available, mode=eff_mode, rs_value=rs_value, delivery_trend_available=delivery_trend_available)

        # Force HOLD if earnings fall inside the holding window (done after signal_type
        # so the reasoning line is already appended above)
        if (earnings_days_away is not None
                and 0 <= earnings_days_away <= min(holding_days, 7)
                and signal_type in ("BUY", "WATCH")):
            signal_type = "HOLD"

        # Pullback falling-knife guard (ROADMAP 6d) — only when pullback entry enabled.
        # A pullback BUY is only valid in a genuinely intact uptrend; else the dip is a
        # breakdown. Shared helper = same logic as sim paper_trader (no drift).
        if (config.SWING_PULLBACK_ENABLED and eff_mode == "swing"
                and signal_type in ("BUY", "WATCH")):
            from src.core.scoring_swing import pullback_uptrend_guard
            _pb_ok, _pb_reason = pullback_uptrend_guard(df, stock.current_price, rs_value)
            if not _pb_ok:
                signal_type = "HOLD"
                reasoning.append(_pb_reason)

        # ADX floor for swing — weak trend stocks get stopped out during market corrections
        # regardless of other signal quality (confirmed 2y nifty100 backtest: ADX<30 → 0% WR quick exits)
        if eff_mode == "swing" and signal_type in ("BUY", "WATCH"):
            if adx_value is None or adx_value < config.SWING_ADX_FLOOR:
                signal_type = "HOLD"
                adx_display = f"{adx_value:.1f}" if adx_value is not None else "N/A"
                reasoning.append(
                    f"ADX {adx_display} below {config.SWING_ADX_FLOOR} floor — trend too weak, SL hit risk in corrections"
                )

        # VIX gate for swing — elevated fear = wide gap risk, SL hit rate spikes on 7-15d holds
        # Fail-open: if VIX unavailable, skip gate
        if eff_mode == "swing" and signal_type in ("BUY", "WATCH"):
            try:
                from src.data.vix_fetcher import get_india_vix
                vix = get_india_vix()
                if vix is not None:
                    if vix > config.VIX_HIGH:
                        signal_type = "HOLD"
                        reasoning.append(f"India VIX {vix:.1f} above {config.VIX_HIGH} — high fear, swing holds risky")
                    elif vix > config.VIX_LONG_GATE:
                        confidence -= 10
                        reasoning.append(f"India VIX {vix:.1f} elevated — swing confidence penalty -10")
            except Exception:
                logger.debug("VIX gate skipped (fetch error)", exc_info=True)

        # FII activity gate — sustained FII selling = regime shift risk
        # Separate guard so VIX-HOLD doesn't bleed FII penalty/reasoning into an already-rejected signal
        if eff_mode == "swing" and signal_type in ("BUY", "WATCH"):
            try:
                if fii_signal is not None:
                    fii_sig = fii_signal
                else:
                    from src.data.fii_fetcher import store_fii_today, get_fii_signal
                    store_fii_today()
                    fii_sig = get_fii_signal(lookback_days=5)
                if fii_sig["penalty"] < 0:
                    # Do NOT subtract from confidence here — this runs AFTER signal_type is
                    # locked (line ~792), so the penalty can never demote a BUY/WATCH; it only
                    # made the displayed score disagree with the label (BUY shown below the gate
                    # floor) and slightly skewed allocation. Surface FII selling as a caution
                    # line only. (To make FII actually gate, move this block above
                    # _determine_signal_type — parked: FII has no historical source, can't be
                    # backtested, so changing live gating on it is unvalidated.)
                    streak = fii_sig["consecutive_selling"]
                    net5 = fii_sig.get("net_5d")
                    net5_str = f", 5d net ₹{net5:.0f}cr" if net5 is not None else ""
                    reasoning.append(
                        f"FII selling {streak}d streak{net5_str} — institutional outflow, position with caution"
                    )
            except Exception:
                logger.debug("FII gate skipped (fetch/db error)", exc_info=True)

        # Distribution pattern hard gate for swing — institutional selling at supply zones
        # Evening star / doji at resistance / hanging man after uptrend → force HOLD regardless of score
        if eff_mode == "swing" and signal_type in ("BUY", "WATCH"):
            from src.core.scoring_swing import detect_swing_distribution_pattern
            _is_dist, _dist_pattern = detect_swing_distribution_pattern(
                completed_df, stock.current_price, resistance or 0.0
            )
            if _is_dist:
                signal_type = "HOLD"
                reasoning.append(
                    f"Distribution signal at resistance: {_dist_pattern} — institutions selling into strength"
                )

        # Sector momentum gate for swing in sideways — sector index must be above SMA20.
        # Data-backed: Consumer Cyclical 32% WR, Healthcare 29% WR in sideways — sector weakness
        # predicts failure regardless of individual stock setup quality.
        if eff_mode == "swing" and signal_type in ("BUY", "WATCH"):
            _regime_str = regime.get("regime", "unknown") if isinstance(regime, dict) else str(regime)
            if _regime_str == "sideways" and sector_adj < 0:
                signal_type = "HOLD"
                reasoning.append(
                    f"Sideways: {sector_reason} — sector weak, skip until sector recovers"
                )

        # Large cap threshold for long mode — large caps track index, need stronger conviction
        if eff_mode == "long" and signal_type in ("BUY", "WATCH"):
            from src.core.scoring_long import long_large_cap_gate
            _mcap_cat = (
                "large_cap" if (stock.market_cap or 0) >= 2e12
                else "mid_cap" if (stock.market_cap or 0) >= 20e9
                else "small_cap"
            )
            if long_large_cap_gate(confidence, _mcap_cat):
                signal_type = "HOLD"
                reasoning.append(
                    f"Large cap long requires {config.LONG_MIN_CONFIDENCE_LARGE_CAP}+ confidence (got {confidence}) — index-correlated, needs stronger setup"
                )

        expected_exit = datetime.now() + timedelta(days=holding_days)

        # Use period-appropriate RSI value for output
        rsi_value = period_rsi if period_rsi is not None else latest.get('RSI')

        if holding_days == 1:
            reasoning.append("BTST: Quick momentum play")
        elif holding_days <= 5:
            reasoning.append(f"Short-term swing: {holding_days} days")
        elif holding_days <= 15:
            reasoning.append(f"Medium-term swing: {holding_days} days (RSI{rsi_period}, SMA50 focus)")
        else:
            reasoning.append(f"Positional trade: {holding_days} days (RSI{rsi_period}, trend-following)")

        _vol_reason_score = volume_score if eff_mode == "long" else accumulation_score
        if _vol_reason_score >= 6:
            reasoning.append(f"Volume accumulation: up-day volume outpacing down-day ({_vol_reason_score} pts)")

        if detected_pattern:
            reasoning.append(f"Pattern: {detected_pattern}")

        if risk_metrics["atr"] > 0:
            reasoning.append(f"ATR: ₹{risk_metrics['atr']:.2f} (daily move: {risk_metrics['daily_move_pct']:.1f}%)")
            reasoning.append(f"Target: {risk_metrics['target_pct']:.1f}% | SL: {risk_metrics['stop_loss_pct']:.1f}%")

        _macd_raw = latest.get('MACD')
        _macd_val = None if _macd_raw is None or pd.isna(_macd_raw) else float(_macd_raw)

        return BTSTSignal(
            symbol=stock.symbol,
            signal_type=signal_type,
            confidence=max(0, min(confidence, 100)),
            volume_score=volume_score,
            momentum_score=momentum_score,
            technical_score=technical_score,
            pattern_score=pattern_score,
            fundamentals_score=fundamentals_score,
            reasoning=reasoning,
            current_price=stock.current_price,
            suggested_entry=entry,
            suggested_stop_loss=stop_loss,
            suggested_target=target,
            risk_reward_ratio=risk_reward,
            rsi=rsi_value,
            macd=_macd_val,
            holding_period_days=holding_days,
            expected_exit_date=expected_exit,
            volume_spike_score=volume_spike_score,
            volume_accum_score=accumulation_score,
            delivery_percent=delivery_pct,
            delivery_score=delivery_score,
            delivery_available=delivery_available,
            close_position=close_pos,
            rs_value=rs_value,
            rs_lookback_days=rs_lookback,
            delivery_zscore=delivery_zscore,
            futures_premium=futures_premium,
            market_regime=regime,
            market_cap_category=(
                "large_cap" if (stock.market_cap or 0) >= 2e12
                else "mid_cap" if (stock.market_cap or 0) >= 20e9
                else "small_cap"
            ),
            sector=stock.sector,
            support_level=round(support, 2) if support else None,
            resistance_level=round(resistance, 2) if resistance else None,
            adx=adx_value,
            week_52_high=week_52_high,
            week_52_low=week_52_low,
            earnings_days_away=earnings_days_away,
            atr_value=risk_metrics["atr"] if risk_metrics.get("atr", 0) > 0 else None,
            mode=eff_mode,
        )

    _DELIVERY_NORM_CREDIT = {"bull": 1.0, "sideways": 0.6, "bear": 0.3, "unknown": 0.3}
    _FLAG_REGIME_BONUS = {
        "btst":  {"bull": 3, "sideways": 1, "bear": 0, "unknown": 0},
        "swing": {"bull": 2, "sideways": 1, "bear": 0, "unknown": 0},
    }

    def _compute_effective_threshold(
        self,
        regime_name: str,
        tier: str,
        mode: str,
        delivery_available: bool = True,
        delivery_trend_available: bool = True,
    ) -> int:
        """Single source of truth for BUY/WATCH confidence threshold.

        Used by both _determine_signal_type (signal labelling) and _best_tier_signal
        (_score closure for tier ranking) — keeps threshold logic in one place.

        Applies two adjustments:
        1. Tier-aware regime adjustment — bear hits long holds harder than short.
        2. Delivery normalization (BTST only) — scales threshold when delivery data
           unavailable, weighted by regime (bull=full credit, bear=minimal).
        """
        if tier == "short":
            bear_adj, sideways_adj = 10, 12
        elif tier == "medium":
            bear_adj, sideways_adj = 18, 8
        else:
            bear_adj, sideways_adj = config.REGIME_BEAR_ADJUSTMENT, config.REGIME_SIDEWAYS_ADJUSTMENT

        if regime_name in ("bear", "unknown"):
            threshold = config.MIN_CONFIDENCE_THRESHOLD + bear_adj
        elif regime_name == "sideways":
            threshold = config.MIN_CONFIDENCE_THRESHOLD + sideways_adj
        else:  # bull
            if mode == "swing":
                threshold = config.MIN_CONFIDENCE_SWING
            elif mode == "long":
                threshold = config.MIN_CONFIDENCE_LONG
            else:
                threshold = config.MIN_CONFIDENCE_BULL

        # Delivery normalization: lower threshold when delivery data unavailable.
        # BTST only. Swing removed (P3-3, 2026-11-28): sim never lowered the swing bar,
        # so the old 80→72 drop was untested. Missing delivery = those 10 pts simply missing.
        if not delivery_available and mode == "btst":
            max_achievable = 100 - config.VOLUME_WEIGHT // 2
            full_scaled = int(threshold * max_achievable / 100)
            credit = self._DELIVERY_NORM_CREDIT.get(regime_name, 0.3)
            threshold -= int((threshold - full_scaled) * credit)

        # Long mode: delivery trend contributes 3/15 pts of volume score
        if not delivery_trend_available and mode == "long":
            max_achievable = 97   # 100 - 3 (delivery_trend_max)
            full_scaled = int(threshold * max_achievable / 100)
            credit = self._DELIVERY_NORM_CREDIT.get(regime_name, 0.3)
            threshold -= int((threshold - full_scaled) * credit)

        return threshold

    def _determine_signal_type(
        self,
        confidence: int,
        stock: Stock,
        tier: str = "short",
        delivery_available: bool = False,
        mode: str = None,
        rs_value: Optional[float] = None,
        delivery_trend_available: bool = True,
    ) -> str:
        """Determine signal type based on confidence, regime, holding tier, and data availability."""
        regime_name = self.get_market_regime().get("regime", "unknown")
        _mode = mode or self.mode
        effective_threshold = self._compute_effective_threshold(
            regime_name, tier, _mode, delivery_available, delivery_trend_available
        )

        # RS gate: stock-specific signal overrides regime-only gate
        if rs_value is not None:
            if regime_name in ("sideways", "bear", "unknown"):
                buy_conf   = config.RS_BUY_CONFIDENCE_SIDEWAYS if regime_name == "sideways" else config.RS_BUY_CONFIDENCE_BEAR
                watch_conf = config.RS_WATCH_CONFIDENCE_SIDEWAYS if regime_name == "sideways" else config.RS_WATCH_CONFIDENCE_BEAR
                if rs_value >= config.RS_STRONG_THRESHOLD and confidence >= buy_conf:
                    return "BUY"
                elif rs_value >= config.RS_WEAK_THRESHOLD and confidence >= watch_conf:
                    return "WATCH"
                elif rs_value < config.RS_WEAK_THRESHOLD:
                    # Underperforming index — fall through to existing threshold logic
                    pass
            elif regime_name == "bull" and rs_value < config.RS_WEAK_THRESHOLD:
                # Underperforming Nifty in bull — downgrade to WATCH (v28: tightened from -3% drag to 0%)
                if confidence >= effective_threshold:
                    return "WATCH"

        if confidence >= effective_threshold:
            return "BUY" if regime_name == "bull" else "WATCH"
        elif stock.change_percent < -2:
            return "AVOID"
        else:
            return "HOLD"

    def get_market_regime(self, force_fresh: bool = False) -> dict:
        """Get current market regime with caching.

        Args:
            force_fresh: bypass regime caches (in-mem + disk) and re-fetch
                ^NSEI live. Also re-runs even if already cached on this screener.
        """
        if self.current_regime is None or force_fresh:
            self.current_regime = self.regime_detector.get_regime(force_fresh=force_fresh)
        return self.current_regime

    def scan_watchlist(self, symbols: Optional[List[str]] = None) -> List[BTSTSignal]:
        """Scan watchlist and return all signals.

        Uses parallel fetching:
        1. Bulk OHLCV via yf.download() — one HTTP call for all symbols
        2. Parallel ticker.info + earnings + delivery via ThreadPoolExecutor
        3. Sequential scoring (CPU-bound, no IO)
        """
        from concurrent.futures import ThreadPoolExecutor, as_completed

        if symbols is None:
            symbols = self.client.get_default_watchlist()

        regime = self.get_market_regime()

        # Normalise to .NS suffix
        ns_symbols = [
            s if s.endswith((".NS", ".BO")) or s.startswith("^") else f"{s}.NS"
            for s in symbols
        ]

        # 1. Bulk OHLCV — single HTTP call for all symbols
        fetch_period = "1y" if self.mode in ("long", "auto", "swing") else "3mo"
        bulk_history = self.client.stock_fetcher.fetch_ohlcv_bulk(ns_symbols, period=fetch_period)

        # 2. Bulk static meta from DB cache (sector, industry, shares, earnings)
        #    First run of the day: fetches from API in parallel (25 workers), writes to DB.
        #    All subsequent scans same day: instant DB read, no API calls.
        bulk_meta = self.client.fetch_meta_bulk(ns_symbols)

        # 3. Parallel delivery + fundamentals fetch (merged into one executor)
        # btst/swing: fundamentals are cache-only (no network) — quarterly data, 24h TTL sufficient
        # long/auto: full fetch (needed for long scoring)
        from src.analysis.fundamentals_fetcher import fetch_fundamentals, load_from_cache_only as _fund_from_cache

        _full_fund_fetch = self.mode in ("long", "auto")

        def _fetch_delivery_and_fund(sym):
            clean = sym.replace(".NS", "").replace(".BO", "")
            delivery = self._get_delivery(sym)
            if _full_fund_fetch:
                fund = fetch_fundamentals(clean)
            else:
                fund = _fund_from_cache(clean)  # cache-only, no network
            return sym, delivery, fund

        delivery_map: dict = {}
        fundamentals_map: dict = {}
        with ThreadPoolExecutor(max_workers=15) as executor:
            futures = {executor.submit(_fetch_delivery_and_fund, sym): sym for sym in ns_symbols}
            for future in as_completed(futures):
                try:
                    sym, delivery, fund = future.result()
                    delivery_map[sym] = delivery
                    if fund is not None:
                        fundamentals_map[sym] = fund
                except Exception as e:
                    logger.warning(f"delivery/fund fetch error for {futures[future]}: {e}")

        # 4. Build Stock objects from OHLCV + cached meta (no per-symbol ticker.info call)
        metadata: dict = {}
        for sym in ns_symbols:
            history = bulk_history.get(sym)
            meta = bulk_meta.get(sym)
            stock = _build_stock_from_ohlcv(sym, history, meta)
            if stock is None:
                continue
            earnings_date = None
            if meta and meta.get("earnings_date"):
                try:
                    earnings_date = date.fromisoformat(meta["earnings_date"])
                except Exception:
                    pass
            metadata[sym] = (stock, earnings_date, delivery_map.get(sym))

        # 5. Score each symbol sequentially (pure CPU, no IO). FII fetched/stored ONCE here —
        # without it _best_tier_signal wrote store_fii_today() per stock (×2 in dual-bar).
        _fii = None
        try:
            from src.data.fii_fetcher import store_fii_today, get_fii_signal
            store_fii_today()
            _fii = get_fii_signal(lookback_days=5)
        except Exception:
            pass
        signals = []
        for sym in ns_symbols:
            history = bulk_history.get(sym)
            meta = metadata.get(sym)

            if not meta or history is None or history.empty:
                continue

            stock, earnings_date, delivery_pct = meta

            if delivery_pct is None:
                clean = sym.replace(".NS", "").replace(".BO", "")
                if clean not in self.delivery_unavailable_symbols:
                    self.delivery_unavailable_symbols.add(clean)

            sig = self._signal_dual_bar(stock, history, delivery_pct, earnings_date, self.holding_days,
                                        fundamentals_map.get(sym), fii_signal=_fii)
            if sig:
                sig.market_regime = regime
                signals.append(sig)

        signals.sort(key=lambda x: x.confidence, reverse=True)
        return signals

    def get_buy_candidates(
        self,
        symbols: Optional[List[str]] = None,
        min_confidence: Optional[int] = None
    ) -> List[BTSTSignal]:
        """Get only BUY candidates above threshold."""
        if min_confidence is None:
            min_confidence = config.MIN_CONFIDENCE_THRESHOLD

        # Threshold is applied per-signal inside _determine_signal_type
        # (tier-aware + delivery normalization). Just filter on signal_type here.
        effective_threshold = min_confidence  # kept for the filter below

        signals = self.scan_watchlist(symbols)
        return [s for s in signals if s.signal_type in ("BUY", "WATCH") and s.confidence >= effective_threshold]

    def analyze_stock(self, symbol: str, force_fresh: bool = False, exact_days: bool = False) -> Dict:
        """Deep analysis of a single stock.

        Fetches data ONCE and uses the same DataFrame for both
        display indicators and signal generation.
        """
        stock = self.client.fetch_stock(symbol, force_fresh=force_fresh)
        fetch_period = "1y" if self.mode in ("long", "auto", "swing") else "3mo"
        history = self.client.fetch_history(symbol, period=fetch_period, force_fresh=force_fresh)

        if not stock or history.empty:
            return {"error": f"Could not fetch data for {symbol}"}

        df = indicators.calculate_all_indicators(history)
        support, resistance = indicators.calculate_swing_support_resistance(df)

        avg_volume = df['Volume'].mean()
        avg_close = df['Close'].mean()
        volatility = df['Close'].pct_change().std() * 100

        signal = self.calculate_signal_from_df(
            symbol=symbol,
            df=history,
            holding_days=self.holding_days,
            stock=stock,
            force_fresh=force_fresh,
            exact_days=exact_days,
        )

        return {
            "stock": stock,
            "support": support,
            "resistance": resistance,
            "avg_volume": avg_volume,
            "avg_price": avg_close,
            "volatility": volatility,
            "indicators": df.iloc[-1].to_dict(),
            "signal": signal,
            "df": history,
        }
