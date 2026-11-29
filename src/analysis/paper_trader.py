"""Paper trading simulator — replays historical OHLCV with real delivery data.

Generates signals day-by-day using the same scoring as the live screener,
simulates entry/exit with realistic portfolio constraints, and stores every
closed trade in signal_records (source='simulation') for outcome correlation.
"""

import hashlib
import time
import json
import logging
import math
import pickle  # noqa: S403 — used only for local sim cache files, never for untrusted data
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional

import pandas as pd
import yfinance as yf
from rich.progress import BarColumn, Progress, SpinnerColumn, TaskProgressColumn, TextColumn

_CACHE_DIR = Path("data/cache/sim")
_CACHE_TTL_HOURS = 168  # 7 days — historical data never changes
_SIG_CACHE_DIR = Path("data/cache/sim/signals")

from src.core import indicators
from src.core.indicators import calculate_adx
from src.core.scoring import (
    score_btst,
    MomentumBreakdown,
    TechnicalBreakdown,
    calculate_period_rsi,
    holding_tier,
)
from src.core.models import Stock
from src.core.scoring_long import long_large_cap_gate
from src.core.indicators.volatility import detect_consolidation_breakout, detect_ascending_flag
from src.data.delivery_history import get_historical_delivery, get_delivery_zscore_as_of
from src.data.stock_fetcher import blank_fake_bars
from src.market.breadth import breadth_series, breadth_penalty, nifty50_symbols
from src.market.sector_strength import SECTOR_INDEX_MAP, INDUSTRY_INDEX_MAP, PENALTY_WEAK_SECTOR, BONUS_STRONG_SECTOR
from src.trading.position_sizer import PositionSizer
import config

_RS_LOOKBACK = {
    "btst": config.RS_LOOKBACK_BTST,
    "swing": config.RS_LOOKBACK_SWING,
    "long": config.RS_LOOKBACK_LONG,
}

# All unique sector index tickers to pre-fetch
_ALL_SECTOR_TICKERS = list({t for t in list(SECTOR_INDEX_MAP.values()) + list(INDUSTRY_INDEX_MAP.values()) if t})

logger = logging.getLogger(__name__)

NIFTY_TICKER = "^NSEI"
VIX_TICKER = "^INDIAVIX"

# Bump when sim flow changes what gets stored in the signal cache (not scoring —
# that's SCORING_VERSION). 1 = P1-2: market_cap computed for all modes.
_SIM_FLOW_VERSION = 4  # 2 = P1-4: no low-volume partial-candle drop; 3 = P1-6: entry at D open; 4 = P4-4d fake bars


def _sim_market_cap(meta: dict, price: float) -> Optional[int]:
    """Market cap = shares × price (same formula as live scan). None if shares unknown."""
    shares = (meta or {}).get("shares_outstanding")
    return int(shares * price) if shares else None


def _target_cap_category(mktcap: Optional[float]) -> str:
    """Category for target/SL caps — exact mirror of live screener.py (None → mid_cap)."""
    return "large_cap" if (mktcap or 0) >= 2e12 else "mid_cap"


# ── P1-6: real fills. Signal decided at D-1 close, bought at D OPEN (gap risk). ──
# Stop/target stay the rupee levels the signal printed (what the user places live).
_NEAR_STOP_FALLBACK_PCT = 1.0  # same as live screener when ATR missing
_UNSET = object()  # P1-7: grace_disaster_pct default = config.SL_GRACE_HARD_BREACH; None = off


def _valid_px(x) -> bool:
    try:
        return x is not None and not math.isnan(float(x)) and float(x) > 0
    except (TypeError, ValueError):
        return False


def _valid_bar(row) -> bool:
    """Row has real High/Low/Close (not a missing/blanked bar). NaN rows used to fall
    through every comparison and exit at a NaN close — a fake loss (review fix #1)."""
    if row is None:
        return False
    try:
        return all(pd.notna(row.get(k)) for k in ("High", "Low", "Close"))
    except Exception:
        return False


def _entry_fill(day_open, fallback_close: float, stop: float, target: float) -> tuple:
    """(entry_price | None, tag). Mirrors the user's morning check: open <= stop or
    open >= target → skip. Missing open → D-1 close (counted as 'open_missing')."""
    if not _valid_px(day_open):
        return fallback_close, "open_missing"
    o = float(day_open)
    if o <= stop:
        return None, "gap:below_stop"
    if o >= target:
        return None, "gap:above_target"
    return o, "open"


def _stop_exit_price(day_open, stop: float) -> float:
    """Gap down through the stop fills at the (worse) open, not the stop."""
    return min(float(day_open), stop) if _valid_px(day_open) else stop


def _target_exit_price(day_open, target: float) -> float:
    """Gap up through the target fills at the (better) open."""
    return max(float(day_open), target) if _valid_px(day_open) else target


def _near_stop(entry: float, stop: float, atr, mult: float = 1.0) -> bool:
    """Entry within mult×ATR of the stop (mult=1 = live near-stop warning rule)."""
    gap = entry - stop
    if _valid_px(atr):
        return gap < float(atr) * mult
    return gap / entry * 100 < _NEAR_STOP_FALLBACK_PCT * mult


def _near_stop_gate(entry: float, stop: float, atr, gate_atr: float) -> Optional[str]:
    """P5-10: rejection reason when the gate is on and entry is within gate_atr×ATR of stop."""
    if gate_atr and gate_atr > 0 and _near_stop(entry, stop, atr, mult=gate_atr):
        return "swing:reject:near_stop"
    return None


@dataclass
class _OpenPosition:
    trade_id: str
    symbol: str
    signal_date: date
    entry_price: float
    target_price: float
    stop_loss: float
    holding_days: int
    exit_date: date  # latest allowed exit date
    confidence_score: int
    volume_score: int
    momentum_score: int
    technical_score: int
    pattern_score: int
    market_regime: str
    delivery_pct: Optional[float]
    # volume sub-scores
    spike_score: int = 0
    accum_score: int = 0
    delivery_score: int = 0
    # technical sub-scores
    rsi_score: int = 0
    macd_score: int = 0
    sma50_score: int = 0       # sma50_pos_pts — price position vs SMA50
    sma50_slope_score: int = 0 # sma50_slope_pts — SMA50 direction (rising/flat)
    sma200_score: int = 0      # sma200_pts — SMA200 slope
    range_pos_score: int = 0   # range_pos_pct — position in S/R band (log only)
    # momentum sub-scores
    price_score: int = 0
    breakout_score: int = 0
    rs_score: int = 0
    cb_score: int = 0
    rs_delta_score: int = 0
    position_value: float = 0.0
    mode: str = "btst"
    long_patterns: str = ""  # comma-separated detected pattern names (long mode only)
    sl_grace_days: int = 3  # SL ignored during first N days — allow recovery
    extensions: int = 0     # number of times hold was extended past original exit
    highest_price: float = 0.0  # peak price seen during hold (for trailing stop)
    peak_return_pct: float = 0.0  # max favorable excursion % seen during hold
    grace_extended: bool = False  # grace period extension applied once already
    entry_dip_pct: float = 0.0  # % below 60d high at entry (diagnostic — knife vs shallow pullback)
    near_stop_open: bool = False  # P1-6: bought within 1×ATR of stop (measure only, not a gate)
    entry_fill: str = "open"      # P1-6: "open" | "open_missing" (fell back to D-1 close)
    grace_disaster: bool = False  # P1-7: closed by the disaster stop during grace


@dataclass
class SimulationResult:
    total_trades: int = 0
    wins: int = 0
    losses: int = 0
    win_rate: float = 0.0
    avg_return_pct: float = 0.0
    avg_win_pct: float = 0.0
    avg_loss_pct: float = 0.0
    total_pnl_amount: float = 0.0
    ending_capital: float = 0.0
    starting_capital: float = 0.0
    avg_position_size: float = 0.0
    total_extensions: int = 0
    component_avgs: Dict[str, Dict[str, float]] = field(default_factory=dict)
    rejections: Dict[str, int] = field(default_factory=dict)
    pattern_breakdown: Dict[str, Dict] = field(default_factory=dict)
    gap_stats: Dict[str, Dict] = field(default_factory=dict)  # P1-6 near-stop vs normal split


class PaperTrader:
    """Replay historical OHLCV to generate simulated trades with component scores."""

    # Ascending-flag confidence bonus by mode + regime (mirrors BTSTScreener)
    _FLAG_REGIME_BONUS = {
        "btst":  {"bull": 3, "sideways": 1, "bear": 0, "unknown": 0},
        "swing": {"bull": 2, "sideways": 1, "bear": 0, "unknown": 0},
    }

    def __init__(
        self,
        mode: str = "btst",
        max_positions: int = 10,
        min_confidence: int = 75,
        sideways_adj: int = None,
        bear_adj: int = None,
        adaptive_holding: bool = False,
        lower_ext_gates: bool = False,
        sl_grace_days: int = None,
        use_cache: bool = True,
        grace_disaster_pct=_UNSET,
    ):
        self.mode = mode
        self.max_positions = max_positions
        self.min_confidence = min_confidence
        self.sideways_adj = sideways_adj  # None = use tier defaults
        self.bear_adj = bear_adj
        self.adaptive_holding = adaptive_holding  # Option B: 15d bull, 10d sideways/bear
        self.lower_ext_gates = lower_ext_gates    # kept for CLI compat, no longer affects logic
        self.sl_grace_days = sl_grace_days if sl_grace_days is not None else config.SL_GRACE_DAYS
        self.use_cache = use_cache
        # P1-7: during grace, sell if price falls this % below the stop (a broker order
        # placed day 1 at stop×(1−pct)). Mirrors live tracker SL_GRACE_HARD_BREACH. None = off.
        self.grace_disaster_pct = (config.SL_GRACE_HARD_BREACH * 100
                                   if grace_disaster_pct is _UNSET else grace_disaster_pct)
        self._closed_trades: List[dict] = []
        self._recently_stopped: Dict[str, date] = {}  # symbol → SL exit date; skip re-entry for 5d
        self._stock_meta: Dict[str, dict] = {}
        self._capital: float = 0.0
        self._position_size: float = 0.0
        self._rejections: Dict[str, int] = {}  # symbol → {sector, industry}
        self._rejections_info: Dict[str, int] = {}  # P1-6 counters that are not rejections
        self._ind_cache: Dict[str, pd.DataFrame] = {}
        self._sig_cache: Dict[str, dict] = {}
        # P1-5: breadth = current Nifty50 names, computed in memory per run (no DB)
        self._breadth_syms: List[str] = []
        self._breadth_by_day: Dict[date, float] = {}
        self._sig_cache_file: Optional[Path] = None
        self._sig_cache_dirty: bool = False

    def run(
        self,
        symbols: List[str],
        holding_days: int,
        start_date: date,
        end_date: date,
        capital: float,
        fetch_period: str = "1y",
    ) -> SimulationResult:
        self._capital = capital
        self._position_size = 0.0  # will track avg
        self._recently_stopped = {}  # reset each run — prevents stale cooldowns across sweep calls
        sizer = PositionSizer(total_capital=capital)

        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            TaskProgressColumn(),
        ) as progress:
            t_meta = progress.add_task("Fetching stock sector metadata...", total=None)
            self._stock_meta = self._fetch_stock_meta(symbols)
            progress.update(t_meta, completed=True)

            t_data = progress.add_task("Fetching historical data...", total=None)
            self._breadth_syms = nifty50_symbols()
            all_data = self._fetch_data(symbols, start_date, fetch_period, extra=self._breadth_syms)
            all_data = blank_fake_bars(all_data)  # P4-4d: holiday placeholder bars → NaN
            progress.update(t_data, completed=True)

            t_ind = progress.add_task("Pre-computing indicators...", total=None)
            self._precompute_indicators(symbols, all_data)
            progress.update(t_ind, completed=True)

            # --no-cache must mean fresh scoring too — sig cache keyed on config hash,
            # not on warmup/data shape, so stale entries survive data changes otherwise.
            if self.use_cache:
                self._load_sig_cache(symbols, fetch_period)

            trading_days = self._trading_days(all_data, symbols, start_date, end_date)

            t_breadth = progress.add_task("Computing historical breadth...", total=None)
            self._precompute_breadth(all_data, trading_days)
            progress.update(t_breadth, completed=True)

            t_replay = progress.add_task(f"Replaying {len(trading_days)} days...", total=len(trading_days))
            open_positions: List[_OpenPosition] = []
            max_deployed = capital * config.MAX_CAPITAL_DEPLOYED_PCT / 100

            for i, day in enumerate(trading_days):
                # Exits fill at D's close → D's regime is fair. Entries are decided at
                # D-1 close → regime/VIX must exclude D (P1-1, no look-ahead).
                exit_regime = self._regime(all_data, day)
                open_positions = self._close_expired(open_positions, all_data, day, exit_regime)
                nifty_regime = self._regime(all_data, day, include_today=False)
                vix = self._get_vix(all_data, day)
                vix_high = vix is not None and vix > config.VIX_HALVE_POSITION_THRESHOLD
                deployed = sum(p.position_value for p in open_positions)
                new_today: List[_OpenPosition] = []
                if deployed < max_deployed:
                    held_syms = {p.symbol for p in open_positions}
                    for sym in symbols:
                        deployed = sum(p.position_value for p in open_positions)
                        if sym in held_syms:
                            continue
                        if self._in_cooldown(sym, day):
                            continue
                        if deployed >= max_deployed:
                            break
                        pos = self._try_open(sym, day, holding_days, all_data, nifty_regime, sizer, deployed, max_deployed, vix_high=vix_high)
                        if pos:
                            open_positions.append(pos)
                            held_syms.add(sym)
                            new_today.append(pos)
                # P1-6: bought at D's open → D's own high/low can already hit target/stop
                open_positions = self._close_same_day(new_today, open_positions, all_data, day, exit_regime)
                progress.update(t_replay, completed=i + 1)

            # Force-close any still-open positions at last available price
            if trading_days:
                last_day = trading_days[-1]
                for pos in open_positions:
                    self._force_close(pos, all_data, last_day)

        self._persist_trades()
        self._flush_sig_cache()
        return self._build_result()

    # ── per-day helpers ────────────────────────────────────────────────────────

    def _close_same_day(self, new_today, open_positions, all_data, day, regime):
        """P1-6: bought at D's open → D's own bar can already hit target/stop. Returns the
        open-position list without the ones that closed today."""
        if not new_today:
            return open_positions
        kept = self._close_expired(new_today, all_data, day, regime)
        gone = {id(p) for p in new_today} - {id(p) for p in kept}
        return [p for p in open_positions if id(p) not in gone]

    def _in_cooldown(self, symbol: str, day: date) -> bool:
        """Stopped out within SL_REENTRY_COOLDOWN_DAYS (config, same as live) → skip re-entry."""
        stopped = self._recently_stopped.get(symbol)
        return stopped is not None and day < stopped + timedelta(days=config.SL_REENTRY_COOLDOWN_DAYS)

    def _try_open(
        self, symbol: str, day: date, holding_days: int,
        all_data: pd.DataFrame, regime: str,
        sizer: "PositionSizer" = None,
        deployed: float = 0.0,
        max_deployed: float = float("inf"),
        vix_high: bool = False,
    ) -> Optional[_OpenPosition]:
        if self.mode == "auto":
            candidates = []
            for hd in [1, 3, 5, 7, 10, 15, 20, 25, 30]:
                pos = self._try_open_tier(symbol, day, hd, all_data, regime, sizer, deployed, max_deployed, track_rejections=False, vix_high=vix_high)
                if pos is not None:
                    candidates.append(pos)
            if not candidates:
                self._rejections["signal_gate:no_tier_passed"] = self._rejections.get("signal_gate:no_tier_passed", 0) + 1
                return None
            return max(candidates, key=lambda p: p.confidence_score)
        return self._try_open_tier(symbol, day, holding_days, all_data, regime, sizer, deployed, max_deployed, vix_high=vix_high)

    def _try_open_tier(
        self, symbol: str, day: date, holding_days: int,
        all_data: pd.DataFrame, regime: str,
        sizer: "PositionSizer" = None,
        deployed: float = 0.0,
        max_deployed: float = float("inf"),
        track_rejections: bool = True,
        vix_high: bool = False,
    ) -> Optional[_OpenPosition]:
        def _reject(reason: str):
            if track_rejections:
                self._rejections[reason] = self._rejections.get(reason, 0) + 1

        # Option B: regime-adaptive holding — bull=15d, sideways=10d, bear=7d
        if self.adaptive_holding:
            holding_days = 15 if regime == "bull" else (7 if regime == "bear" else 10)

        if symbol in self._ind_cache:
            _full_ind = self._ind_cache[symbol]
            df = _full_ind[_full_ind.index.date < day]
            if len(df) < 30:
                _reject("insufficient_data")
                return None
        else:
            sym_data = self._sym_slice(all_data, symbol, day)
            if sym_data is None or len(sym_data) < 30:
                _reject("insufficient_data")
                return None
            df = indicators.calculate_all_indicators(sym_data)
        latest = df.iloc[-1]
        prev = df.iloc[-2] if len(df) > 1 else latest

        prev_close = float(prev["Close"])
        current_price = float(latest["Close"])
        price_change = (current_price - prev_close) / prev_close * 100 if prev_close > 0 else 0

        vol_raw = latest.get("Volume")
        if vol_raw is None or pd.isna(vol_raw):
            _reject("no_volume_data")
            return None

        avg_vol_raw = df["Volume"].rolling(20).mean().iloc[-1]
        vol_spike_raw = latest.get("Volume_Spike")
        stock = Stock(
            symbol=symbol,
            company_name=symbol,
            current_price=current_price,
            previous_close=prev_close,
            open_price=float(latest["Open"]),
            day_high=float(latest["High"]),
            day_low=float(latest["Low"]),
            change=current_price - prev_close,
            change_percent=price_change,
            volume=int(vol_raw),
            avg_volume_20d=int(avg_vol_raw) if avg_vol_raw is not None and not pd.isna(avg_vol_raw) else None,
            volume_spike=float(vol_spike_raw) if vol_spike_raw is not None and not pd.isna(vol_spike_raw) else None,
        )

        clean_sym = symbol.replace(".NS", "").replace(".BO", "")
        # Use previous trading day's delivery — today's data not available at scan time
        prev_trading_day = df.index[-1].date()
        delivery_pct = get_historical_delivery(clean_sym, prev_trading_day)
        delivery_zscore = get_delivery_zscore_as_of(clean_sym, prev_trading_day)
        tier = holding_tier(holding_days)
        support, resistance = indicators.calculate_swing_support_resistance(df)
        rsi_period = 14 if tier == "short" else (14 if tier == "medium" else 21)
        close = df["Close"]
        period_rsi = calculate_period_rsi(close, rsi_period) if len(close) >= rsi_period + 5 else None

        eff_mode = self.mode
        if eff_mode == "auto":
            eff_mode = "btst" if tier == "short" else ("swing" if tier == "medium" else "long")

        # P1-4: history has no forming bars — the last bar (D-1) is always finished.
        # (Old low-volume guess dropped ~21% of real bars and scored on D-2.)
        completed_row = latest
        completed_df = df

        # Consolidation breakout (same as live screener — fed into momentum)
        is_cb, _cb_ratio = detect_consolidation_breakout(df)

        # RS vs Nifty
        rs_value = None
        rs_lookback = _RS_LOOKBACK.get(eff_mode, config.RS_LOOKBACK_SWING)
        nifty_slice = self._nifty_slice(all_data, day)
        if nifty_slice is not None and len(df) >= rs_lookback + 1:
            df_tz = df.copy()
            if df_tz.index.tz is not None:
                df_tz.index = df_tz.index.tz_localize(None)
            nifty_tail = nifty_slice[nifty_slice.index.isin(df_tz.index)].tail(rs_lookback + 1)
            stock_tail = df_tz[df_tz.index.isin(nifty_tail.index)].tail(rs_lookback + 1)
            if len(nifty_tail) >= rs_lookback and len(stock_tail) >= rs_lookback:
                rs_result = indicators.calculate_relative_strength(stock_tail, nifty_tail, period=rs_lookback)
                if "error" not in rs_result:
                    rs_value = round(rs_result["stock_return_pct"] - rs_result["benchmark_return_pct"], 2)

        # RS delta 1d: stock's 1d change minus Nifty's 1d change (BTST only, mirrors screener)
        rs_delta_1d = None
        if nifty_slice is not None and len(nifty_slice) >= 2:
            try:
                nifty_chg_1d = (
                    float(nifty_slice['Close'].iloc[-1]) - float(nifty_slice['Close'].iloc[-2])
                ) / float(nifty_slice['Close'].iloc[-2]) * 100
                rs_delta_1d = round(price_change - nifty_chg_1d, 2)
            except Exception:
                pass

        # Sub-score defaults (populated per mode below)
        _long_patterns_str = ""
        vol_spike_score = accum_score = delivery_score = 0
        from src.core.scoring import TechnicalBreakdown
        from src.core.scoring_swing import SwingTechnicalBreakdown, SwingMomentumBreakdown
        from src.core.scoring_long import LongTechnicalBreakdown, LongMomentumBreakdown
        _tech = TechnicalBreakdown(0, 0, 0, 0, 0, 0)
        _mom = MomentumBreakdown(0, 0, 0, 0, 0, 0)
        _stech = SwingTechnicalBreakdown(0, 0, 0, 0, 0, 0, 0)
        _smom = SwingMomentumBreakdown(0, 0, 0, 0, 0, 0, "breakout")
        _ltech = LongTechnicalBreakdown(0, 0, 0)
        _lmom = LongMomentumBreakdown(0, 0, 0, 0, 0)

        meta = self._stock_meta.get(symbol, {})
        # P1-2: all modes (was long-only → swing/btst always got large-cap caps, unlike live)
        _mktcap = _sim_market_cap(meta, current_price)

        _sig_key = f"{symbol}|{day.isoformat()}|{holding_days}"
        _cached_sig = self._sig_cache.get(_sig_key)

        if _cached_sig is not None:
            # Restore from signal cache — skip expensive scoring
            volume_score        = _cached_sig["volume_score"]
            momentum_score      = _cached_sig["momentum_score"]
            technical_score     = _cached_sig["technical_score"]
            pattern_score       = _cached_sig["pattern_score"]
            confidence          = _cached_sig["confidence_raw"]
            eff_mode            = _cached_sig["eff_mode"]
            delivery_available  = _cached_sig["delivery_available"]
            delivery_pct        = _cached_sig["delivery_pct"]
            rs_value            = _cached_sig["rs_value"]
            rs_delta_1d         = _cached_sig["rs_delta_1d"]
            _mktcap             = _cached_sig["market_cap"]
            _mcap_cat           = _cached_sig["market_cap_category"]
            _long_patterns_str  = _cached_sig["long_patterns"]
            current_price       = _cached_sig["entry_price"]
            price_change        = _cached_sig["price_change_pct"]
            vol_spike_score     = _cached_sig.get("spike_score", 0)
            accum_score         = _cached_sig.get("accum_score", 0)
            delivery_score      = _cached_sig.get("delivery_score", 0)
            # Technical sub-scores (fallback to old keys for backward compat with pre-v23 caches)
            _rsi_s         = _cached_sig.get("rsi_score", 0)
            _macd_s        = _cached_sig.get("macd_score", 0)
            _sma50_s       = _cached_sig.get("sma50_score") or _cached_sig.get("bb_score", 0)
            _sma50slope_s  = _cached_sig.get("sma50_slope_score", 0)
            _sma200_s      = _cached_sig.get("sma200_score") or _cached_sig.get("sr_score", 0)
            _rangepos_s    = _cached_sig.get("range_pos_score") or _cached_sig.get("vwap_score", 0)
            # Momentum sub-scores
            _price_s    = _cached_sig.get("price_score", 0)
            _brkout_s   = _cached_sig.get("breakout_score", 0)
            _rs_s       = _cached_sig.get("rs_score", 0)
            _cb_s       = _cached_sig.get("cb_score", 0)
            _rsdelta_s  = _cached_sig.get("rs_delta_score", 0)
            # Recompute SL/target from cached ATR values (applies current SL_FLOOR config)
            risk = self._sl_target_from_cache(_cached_sig, holding_days)
            if risk is None:
                _reject("invalid_rr:target_lte_sl")
                return None
            # ADX value for swing gate (cached)
            _adx_val_cached = _cached_sig.get("adx_value")
        else:
            # --- Full scoring path ---
            if eff_mode == "swing":
                from src.core.scoring_swing import (
                    calculate_swing_volume_score,
                    calculate_swing_momentum_score,
                    calculate_swing_technical_score,
                    calculate_swing_pattern_score,
                )
                _svol = calculate_swing_volume_score(
                    stock, completed_row, df, delivery_pct=delivery_pct, delivery_zscore=delivery_zscore
                )
                volume_score, delivery_available = _svol.total, _svol.delivery_available
                vol_spike_score = _svol.spike_score
                accum_score = _svol.accum_score
                delivery_score = _svol.delivery_score
                _smom = calculate_swing_momentum_score(stock, completed_row, df, rs_value=rs_value, consolidation_breakout=is_cb, regime=regime)
                momentum_score = _smom.total
                _stech = calculate_swing_technical_score(completed_row, support, resistance, period_rsi, df=df)
                technical_score = _stech.total
                pattern_score, _cp, _pat = calculate_swing_pattern_score(stock, completed_row, support, resistance, df=completed_df)
                raw = volume_score + momentum_score + technical_score + pattern_score
                confidence = min(raw, 100)
            elif eff_mode == "long":
                # Market cap filter: small caps excluded; mid caps require flat base
                if _mktcap is not None:
                    if _mktcap < 20e9:
                        _reject("long:reject:small_cap")
                        return None
                    pass  # mid caps scored normally; flat base gives bonus below

                from src.core.scoring_long import (
                    calculate_long_volume_score,
                    calculate_long_momentum_score,
                    calculate_long_technical_score,
                )
                from src.core.patterns_long import (
                    detect_flat_base,
                    detect_vcp,
                    detect_ascending_triangle,
                    detect_cup_handle,
                )
                from src.data.delivery_history import get_delivery_trend_score_as_of
                delivery_available = delivery_pct is not None
                _delivery_trend = get_delivery_trend_score_as_of(symbol, day)
                _lvol = calculate_long_volume_score(stock, completed_row, df, delivery_trend_score=_delivery_trend, delivery_zscore=delivery_zscore)
                volume_score = _lvol.total
                accum_score = _lvol.accum_pts
                delivery_score = _lvol.delivery_pts
                _lmom = calculate_long_momentum_score(stock, completed_row, df, period_rsi, rs_value=rs_value, regime=regime)
                momentum_score = _lmom.total
                _ltech = calculate_long_technical_score(completed_row, df)
                technical_score = _ltech.total
                pattern_score = 0
                raw = volume_score + momentum_score + technical_score
                _long_max = config.LONG_VOLUME_WEIGHT + config.LONG_MOMENTUM_WEIGHT + config.LONG_TECHNICAL_WEIGHT
                confidence = min(round(raw * 100 / _long_max), 100) if _long_max > 0 else 0

                # Pattern detection — bonuses/penalties applied to confidence
                _detected = []
                try:
                    if detect_flat_base(completed_df)[0]:                          _detected.append("flat_base")
                    if detect_vcp(completed_df)[0]:                                _detected.append("vcp")
                    if detect_ascending_triangle(completed_df)[0]:                 _detected.append("ascending_triangle")
                    if detect_cup_handle(completed_df, regime=regime)[0]:          _detected.append("cup_handle")
                except Exception:
                    pass
                _long_patterns_str = ",".join(_detected)
                if "vcp" in _detected:
                    confidence = max(0, confidence - 8)
                if "ascending_triangle" in _detected:
                    confidence = max(0, confidence - 8)  # consistently -21pp WR across all runs
                if "flat_base" in _detected:
                    confidence = min(100, confidence + config.LONG_FLAT_BASE_BONUS)
            else:
                # btst — same pipeline as live screener (futures_premium unavailable historically)
                _r = score_btst(
                    stock, df, completed_row, completed_df, tier,
                    delivery_pct, delivery_zscore, rs_value, rs_delta_1d,
                    None, is_cb, support, resistance, period_rsi, regime, symbol,
                )
                vol_spike_score = _r.vol.spike_score
                accum_score = _r.vol.accum_score
                delivery_score = _r.vol.delivery_score
                volume_score = _r.vol.total
                _mom = _r.mom
                momentum_score = _r.mom.total
                _tech = _r.tech
                technical_score = _r.tech.total
                pattern_score = _r.pattern_score
                delivery_available = _r.delivery_available
                confidence = _r.confidence

            # ATR volatility penalty and risk computation (fresh scoring path)
            _sl_large_f = config.MAX_STOP_LOSS_LARGE_CAP_LONG if eff_mode == "long" else config.MAX_STOP_LOSS_LARGE_CAP
            _sl_midsmall_f = config.MAX_STOP_LOSS_MIDSMALL_CAP_LONG if eff_mode == "long" else config.MAX_STOP_LOSS_MIDSMALL_CAP
            _sl_mult_f = config.ATR_STOP_LOSS_MULTIPLIER_LONG if eff_mode == "long" else config.ATR_STOP_LOSS_MULTIPLIER
            # Bug 9 fix: mirror live — pass market_cap_category so mid/small-caps
            # get wider caps. _mktcap computed for all modes (P1-2).
            _mcap_cat_t = _target_cap_category(_mktcap)
            risk = indicators.get_dynamic_target(
                historical_df=df, holding_days=holding_days, atr_period=14,
                multiplier_per_day=config.ATR_TARGET_MULTIPLIER,
                max_target_large_cap=config.MAX_TARGET_LARGE_CAP,
                max_target_midsmall_cap=config.MAX_TARGET_MIDSMALL_CAP,
                market_cap_category=_mcap_cat_t,
                atr_stop_loss_multiplier=_sl_mult_f,
                max_stop_loss_large_cap=_sl_large_f,
                max_stop_loss_midsmall_cap=_sl_midsmall_f,
                support_level=round(support, 2) if support else None,
                pullback_mode=(config.SWING_PULLBACK_ENABLED and eff_mode == "swing"),
            )
            if risk is None:
                _reject("invalid_rr:target_lte_sl")
                return None

            # Store scored signal to cache for future runs
            _daily_mv = risk.get("daily_move_pct", 0) or 0
            _adx_raw_c = latest.get("ADX")
            _adx_val_c = float(_adx_raw_c) if _adx_raw_c is not None and not pd.isna(_adx_raw_c) else None
            _mcap_cat_c = "large_cap" if (_mktcap is None or _mktcap >= 2e12) else ("mid_cap" if _mktcap >= 20e9 else "small_cap")
            self._put_sig_entry(_sig_key, {
                "volume_score": volume_score,
                "momentum_score": momentum_score,
                "technical_score": technical_score,
                "pattern_score": pattern_score,
                "confidence_raw": confidence,
                "eff_mode": eff_mode,
                "delivery_available": delivery_available,
                "delivery_pct": delivery_pct,
                "rs_value": rs_value,
                "rs_delta_1d": rs_delta_1d,
                "market_cap": _mktcap,
                "market_cap_category": _mcap_cat_c,
                "long_patterns": _long_patterns_str,
                "entry_price": current_price,
                "price_change_pct": price_change,
                "daily_move_pct": _daily_mv,
                # Pullback SL is anchored to SMA50 (not derivable from daily_move_pct
                # alone) — cache it so the cached-path recompute matches the fresh path.
                "pullback_sl_pct": (
                    risk.get("stop_loss_pct")
                    if (config.SWING_PULLBACK_ENABLED and eff_mode == "swing")
                    else None
                ),
                "support_level": round(support, 2) if support else None,
                "adx_value": _adx_val_c,
                # sub-scores
                "spike_score": vol_spike_score,
                "accum_score": accum_score,
                "delivery_score": delivery_score,
                "rsi_score": (
                    _tech.rsi_score if eff_mode == "btst"
                    else _stech.rsi_pts if eff_mode == "swing"
                    else _ltech.sma200_pts if eff_mode == "long" else 0
                ),
                "macd_score": (
                    _tech.macd_score if eff_mode == "btst"
                    else _stech.macd_pts if eff_mode == "swing"
                    else _ltech.sma50_pts if eff_mode == "long" else 0
                ),
                "sma50_score": (
                    _tech.bb_score if eff_mode == "btst"
                    else _stech.sma50_pos_pts if eff_mode == "swing" else 0
                ),
                "sma50_slope_score": (
                    0 if eff_mode == "btst"
                    else _stech.sma50_slope_pts if eff_mode == "swing" else 0
                ),
                "sma200_score": (
                    _tech.sr_score if eff_mode == "btst"
                    else _stech.sma200_pts if eff_mode == "swing" else 0
                ),
                "range_pos_score": (
                    _tech.vwap_score if eff_mode == "btst"
                    else _stech.range_pos_pct if eff_mode == "swing" else 0
                ),
                "price_score": (
                    _mom.price_score if eff_mode == "btst"
                    else _smom.atr_pts if eff_mode == "swing"
                    else _lmom.rsi_pts if eff_mode == "long" else 0
                ),
                "breakout_score": (
                    _mom.breakout_score if eff_mode == "btst"
                    else _smom.trend5d_pts if eff_mode == "swing"
                    else _lmom.ret60d_pts if eff_mode == "long" else 0
                ),
                "rs_score": (
                    _mom.rs_score if eff_mode == "btst"
                    else _smom.high60_pts if eff_mode == "swing"
                    else _lmom.prox52w_pts if eff_mode == "long" else 0
                ),
                "cb_score": (
                    _mom.cb_score if eff_mode == "btst"
                    else _smom.cb_pts if eff_mode == "swing"
                    else _lmom.rs_pts if eff_mode == "long" else 0
                ),
                "rs_delta_score": (
                    _mom.rs_delta_score if eff_mode == "btst"
                    else _smom.rs_pts if eff_mode == "swing" else 0
                ),
            })

        # ATR volatility penalty (same as live screener)
        # risk is already computed above (either from cache or fresh scoring path)
        daily_move_pct = risk.get("daily_move_pct", 0) or 0
        if daily_move_pct > 0:
            if tier == "short":
                warn_t, heavy_t = config.ATR_VOLATILITY_WARN_SHORT, config.ATR_VOLATILITY_HEAVY_SHORT
            elif tier == "medium":
                warn_t, heavy_t = config.ATR_VOLATILITY_WARN_MED, config.ATR_VOLATILITY_HEAVY_MED
            else:
                warn_t, heavy_t = config.ATR_VOLATILITY_WARN_LONG, config.ATR_VOLATILITY_HEAVY_LONG
            if daily_move_pct > heavy_t:
                confidence -= 10
            elif daily_move_pct > warn_t:
                confidence -= 5
        confidence = max(0, confidence)

        # Sector strength adjustment (same as live screener)
        sector_adj = self._sector_adjustment(all_data, meta.get("sector"), meta.get("industry"), day)
        confidence = max(0, confidence + sector_adj)

        # Market breadth penalty (same as live screener)
        _breadth_pen, _breadth_reason = breadth_penalty(self._breadth_by_day.get(day))
        confidence = max(0, confidence - _breadth_pen)

        # --- Confidence adjustments applied BEFORE signal_type (mirrors live screener order) ---
        # Task 1 gate alignment: live applies ascending-flag bonus + R:R penalty before
        # _determine_signal_type, then ADX/VIX/distribution/sector/large-cap gates AFTER it.
        # Sim previously applied those gates before signal_type and hard-rejected on R:R.

        # A1. Ascending flag bonus — regime-weighted (btst/swing; bull=full, sideways=partial, bear=0)
        if eff_mode in ("btst", "swing"):
            if eff_mode == "btst":
                _is_flag, _ = detect_ascending_flag(
                    completed_df, pole_bars=5, flag_bars=2,
                    min_pole_pct=6.0, max_retrace_ratio=0.20, vol_ratio=0.70, pole_slides=3,
                )
            else:  # swing
                _is_flag, _ = detect_ascending_flag(
                    completed_df, pole_bars=10, flag_bars=5,
                    min_pole_pct=5.0, max_retrace_ratio=0.33, vol_ratio=0.80,
                )
            if _is_flag:
                _flag_bonus = self._FLAG_REGIME_BONUS.get(eff_mode, {}).get(regime, 0)
                if _flag_bonus > 0:
                    confidence = min(100, confidence + _flag_bonus)

        # A2. R:R penalty — proportional (mirrors live), NOT hard reject. Lets RS/quality
        # compensate; genuinely bad setups still fall below threshold naturally.
        _rr = risk.get("risk_reward", 0) or 0
        _rr_floor = (
            config.MIN_RISK_REWARD_SWING if eff_mode == "swing"
            else config.MIN_RISK_REWARD_LONG if eff_mode == "long"
            else config.MIN_RISK_REWARD
        )
        if _rr < _rr_floor:
            _rr_penalty = min(round((_rr_floor - _rr) * 10), 15)
            if _rr_penalty > 0:
                confidence = max(0, confidence - _rr_penalty)

        # Signal type gate — mirrors _determine_signal_type (regime + RS gate)
        signal_type = self._signal_type(confidence, regime, eff_mode, tier, delivery_available, rs_value, price_change, self.min_confidence)
        if signal_type not in ("BUY", "WATCH"):
            _reject(f"signal_gate:{signal_type.lower()}:{regime}")
            if eff_mode == "long" and regime == "bull":
                if _cached_sig is not None:
                    _adx_val = _adx_val_cached
                else:
                    _adx_raw = latest.get("ADX")
                    _adx_val = float(_adx_raw) if _adx_raw is not None and not pd.isna(_adx_raw) else None
                if _adx_val is not None and _adx_val < 20:
                    _reject("long:bull_reject:adx_lt20")
                elif technical_score == 0:
                    _reject("long:bull_reject:tech_zero_other")
                elif momentum_score < int(config.LONG_MOMENTUM_WEIGHT * 0.50):
                    _reject("long:bull_reject:weak_momentum")
                elif volume_score < int(config.LONG_VOLUME_WEIGHT * 0.50):
                    _reject("long:bull_reject:weak_volume")
                else:
                    _reject("long:bull_reject:borderline")
                logger.debug(
                    "LONG bull reject %s %s | V=%d M=%d T=%d conf=%d adx=%.1f",
                    symbol, day, volume_score, momentum_score, technical_score,
                    confidence, _adx_val or 0,
                )
            return None

        # --- Gates applied AFTER signal_type (mirror live screener order) ---
        # Live order: earnings(skip — no historical source) → ADX → VIX → FII(skip — no
        # historical FII data) → distribution → sector-sideways → long large-cap.

        # Pullback falling-knife guard (mirrors screener.py) — shared helper, no drift.
        # Only when pullback entry enabled; rejects dips where the uptrend isn't intact.
        if config.SWING_PULLBACK_ENABLED and eff_mode == "swing":
            from src.core.scoring_swing import pullback_uptrend_guard
            _pb_ok, _pb_reason = pullback_uptrend_guard(df, current_price, rs_value)
            if not _pb_ok:
                _reject("swing:reject:pullback_guard")
                return None

        # Swing ADX floor (mirrors screener.py)
        if eff_mode == "swing":
            if _cached_sig is not None:
                _adx_val = _adx_val_cached
            else:
                _adx_raw = latest.get("ADX")
                _adx_val = float(_adx_raw) if _adx_raw is not None and not pd.isna(_adx_raw) else None
            if _adx_val is None or _adx_val < config.SWING_ADX_FLOOR:
                _reject("swing:reject:adx_below_floor")
                return None

        # Swing VIX gate (mirrors screener.py) — high fear spikes SL hit rate on 7-15d holds
        if eff_mode == "swing":
            _vix = self._get_vix(all_data, day)
            if _vix is not None:
                if _vix > config.VIX_HIGH:
                    _reject("swing:reject:vix_high")
                    return None
                elif _vix > config.VIX_LONG_GATE:
                    confidence -= 10

        # Swing distribution pattern hard gate (mirrors screener.py)
        if eff_mode == "swing":
            from src.core.scoring_swing import detect_swing_distribution_pattern
            _is_dist, _dist_pattern = detect_swing_distribution_pattern(
                completed_df, current_price, resistance or 0.0
            )
            if _is_dist:
                _pat_key = (_dist_pattern or "unknown").lower().replace(" ", "_")
                _reject(f"swing:reject:distribution:{_pat_key}")
                return None

        # Swing sector-momentum gate in sideways (mirrors screener.py)
        if eff_mode == "swing" and regime == "sideways" and sector_adj < 0:
            _reject("swing:reject:sector_weak:sideways")
            return None

        # Large-cap long confidence gate (mirrors screener.py)
        if eff_mode == "long":
            _mcap_cat = "large_cap" if (_mktcap is None or _mktcap >= 2e12) else ("mid_cap" if _mktcap >= 20e9 else "small_cap")
            if long_large_cap_gate(confidence, _mcap_cat):
                _reject("long:reject:large_cap_low_confidence")
                return None

        raw_target = risk.get("target_price")
        raw_sl = risk.get("stop_loss_price")
        target = float(raw_target) if raw_target is not None and pd.notna(raw_target) else current_price * 1.04
        stop_loss = float(raw_sl) if raw_sl is not None and pd.notna(raw_sl) else current_price * 0.98
        risk_reward = risk.get("risk_reward", 0) or 0  # stored on the position; R:R now penalised pre-signal_type (A2)

        # P1-6: signal levels come from D-1 close; the real buy is D's open.
        _signal_close = current_price
        _drow = self._day_row(all_data, symbol, day)
        if not _valid_bar(_drow):  # stock didn't trade on D → can't buy (review fix #1)
            _reject("no_bar_on_entry_day")
            return None
        current_price, _fill = _entry_fill(
            _drow.get("Open") if _drow is not None else None, _signal_close, stop_loss, target)
        if current_price is None:
            _reject(_fill)
            return None
        if _fill == "open_missing":
            self._rejections_info["open_missing"] = self._rejections_info.get("open_missing", 0) + 1
        _near = _near_stop(current_price, stop_loss, latest.get("ATR"))
        if eff_mode == "swing":
            _gate = _near_stop_gate(current_price, stop_loss, latest.get("ATR"), config.NEAR_STOP_GATE_ATR)
            if _gate:
                _reject(_gate)
                return None

        # Position sizing — confidence-aware, risk-based
        position_value = self._capital / self.max_positions  # fallback if no sizer
        if sizer is not None:
            sl_pct = abs(current_price - stop_loss) / current_price * 100
            sizing = sizer.calculate_position(symbol, current_price, sl_pct, confidence)
            position_value = sizing.position_value
        if vix_high:
            position_value *= 0.5  # halve bet size when market is fearful
        # Reject if this single position would breach deployed cap
        if deployed + position_value > max_deployed:
            _reject("capital_cap")
            return None

        # Resolve sub-scores regardless of whether we came from cache or fresh scoring
        if _cached_sig is not None:
            _rsi_score_out         = _rsi_s
            _macd_score_out        = _macd_s
            _sma50_score_out       = _sma50_s
            _sma50_slope_score_out = _sma50slope_s
            _sma200_score_out      = _sma200_s
            _rangepos_score_out    = _rangepos_s
            _price_score_out    = _price_s
            _brkout_score_out   = _brkout_s
            _rs_score_out       = _rs_s
            _cb_score_out       = _cb_s
            _rsdelta_score_out  = _rsdelta_s
        else:
            _rsi_score_out = (
                _tech.rsi_score if eff_mode == "btst"
                else _stech.rsi_pts if eff_mode == "swing"
                else _ltech.sma200_pts if eff_mode == "long" else 0
            )
            _macd_score_out = (
                _tech.macd_score if eff_mode == "btst"
                else _stech.macd_pts if eff_mode == "swing"
                else _ltech.sma50_pts if eff_mode == "long" else 0
            )
            _sma50_score_out = (
                _tech.bb_score if eff_mode == "btst"
                else _stech.sma50_pos_pts if eff_mode == "swing" else 0
            )
            _sma50_slope_score_out = (
                0 if eff_mode == "btst"
                else _stech.sma50_slope_pts if eff_mode == "swing" else 0
            )
            _sma200_score_out = (
                _tech.sr_score if eff_mode == "btst"
                else _stech.sma200_pts if eff_mode == "swing" else 0
            )
            _rangepos_score_out = (
                _tech.vwap_score if eff_mode == "btst"
                else _stech.range_pos_pct if eff_mode == "swing" else 0
            )
            _price_score_out = (
                _mom.price_score if eff_mode == "btst"
                else _smom.atr_pts if eff_mode == "swing"
                else _lmom.rsi_pts if eff_mode == "long" else 0
            )
            _brkout_score_out = (
                _mom.breakout_score if eff_mode == "btst"
                else _smom.trend5d_pts if eff_mode == "swing"
                else _lmom.ret60d_pts if eff_mode == "long" else 0
            )
            _rs_score_out = (
                _mom.rs_score if eff_mode == "btst"
                else _smom.high60_pts if eff_mode == "swing"
                else _lmom.prox52w_pts if eff_mode == "long" else 0
            )
            _cb_score_out = (
                _mom.cb_score if eff_mode == "btst"
                else _smom.cb_pts if eff_mode == "swing"
                else _lmom.rs_pts if eff_mode == "long" else 0
            )
            _rsdelta_score_out = (
                _mom.rs_delta_score if eff_mode == "btst"
                else _smom.rs_pts if eff_mode == "swing" else 0
            )

        _high60 = float(df["Close"].tail(60).max())
        _entry_dip = round((_high60 - _signal_close) / _high60 * 100, 2) if _high60 > 0 else 0.0  # setup depth at signal

        return _OpenPosition(
            trade_id=str(uuid.uuid4()),
            symbol=symbol,
            signal_date=day,
            entry_price=current_price,
            entry_dip_pct=_entry_dip,
            near_stop_open=_near,
            entry_fill=_fill,
            target_price=target,
            stop_loss=stop_loss,
            holding_days=holding_days,
            exit_date=day + timedelta(days=holding_days + 5),  # +5 buffer for non-trading days
            confidence_score=confidence,
            volume_score=volume_score,
            momentum_score=momentum_score,
            technical_score=technical_score,
            pattern_score=pattern_score,
            market_regime=regime,
            delivery_pct=delivery_pct,
            position_value=position_value,
            mode=eff_mode,
            long_patterns=_long_patterns_str if eff_mode == "long" else "",
            sl_grace_days=self.sl_grace_days,
            highest_price=current_price,
            spike_score=vol_spike_score if eff_mode in ("btst", "swing") else 0,
            accum_score=accum_score if eff_mode in ("btst", "long", "swing") else 0,
            delivery_score=delivery_score if eff_mode in ("btst", "long", "swing") else 0,
            rsi_score=_rsi_score_out,
            macd_score=_macd_score_out,
            sma50_score=_sma50_score_out,
            sma50_slope_score=_sma50_slope_score_out,
            sma200_score=_sma200_score_out,
            range_pos_score=_rangepos_score_out,
            price_score=_price_score_out,
            breakout_score=_brkout_score_out,
            rs_score=_rs_score_out,
            cb_score=_cb_score_out,
            rs_delta_score=_rsdelta_score_out,
        )

    def _close_expired(
        self, positions: List[_OpenPosition], all_data: pd.DataFrame, day: date, regime: str = "unknown"
    ) -> List[_OpenPosition]:
        remaining = []
        for pos in positions:
            sym_row = self._day_row(all_data, pos.symbol, day)
            if not _valid_bar(sym_row):  # no real bar today → keep, retry next day
                remaining.append(pos)
                continue

            day_high = float(sym_row.get("High", pos.entry_price))
            day_low = float(sym_row.get("Low", pos.entry_price))
            day_close = float(sym_row.get("Close", pos.entry_price))
            day_open = sym_row.get("Open")

            # Update peak favorable excursion
            day_return = (day_high - pos.entry_price) / pos.entry_price * 100
            if day_return > pos.peak_return_pct:
                pos.peak_return_pct = round(day_return, 2)

            exit_price = None
            exit_reason = None

            days_held = (day - pos.signal_date).days
            in_grace = days_held <= pos.sl_grace_days

            if day_low <= pos.stop_loss and not in_grace:
                exit_price = _stop_exit_price(day_open, pos.stop_loss)
                exit_reason = "hit_stoploss"
            elif (in_grace and self.grace_disaster_pct is not None
                  and day_low <= pos.stop_loss * (1 - self.grace_disaster_pct / 100)):
                exit_price = _stop_exit_price(day_open, pos.stop_loss * (1 - self.grace_disaster_pct / 100))
                exit_reason = "hit_stoploss"
                pos.grace_disaster = True
            elif day_low <= pos.stop_loss and in_grace and not pos.grace_extended:
                # SL hit during grace — extend exit_date once only
                pos.exit_date = pos.exit_date + timedelta(days=pos.sl_grace_days)
                pos.grace_extended = True
            elif day_high >= pos.target_price:
                exit_price = _target_exit_price(day_open, pos.target_price)
                exit_reason = "hit_target"
            elif (days_held >= config.REGIME_EXIT_MIN_DAYS
                  and regime in ("sideways", "bear")
                  and pos.peak_return_pct < config.REGIME_EXIT_FLOAT_BAND
                  and abs((day_close - pos.entry_price) / pos.entry_price * 100) <= config.REGIME_EXIT_FLOAT_BAND):
                exit_price = day_close
                exit_reason = "regime_exit"
            elif day >= pos.exit_date:
                # Try dynamic extension before time-exit
                if self._should_extend(pos, all_data, day, regime):
                    ext_days = 5 if regime in ("bear", "sideways") else 3
                    pos.exit_date += timedelta(days=ext_days)
                    pos.extensions += 1
                else:
                    exit_price = day_close
                    exit_reason = "expired"

            if exit_price is not None:
                ret = (exit_price - pos.entry_price) / pos.entry_price * 100
                self._record_closed(pos, day, exit_price, exit_reason, ret)
            else:
                remaining.append(pos)

        return remaining

    def _should_extend(self, pos: _OpenPosition, all_data: pd.DataFrame, day: date, regime: str) -> bool:
        """Hold extension — disabled. Swing trades mean-revert after 15d; extensions consistently hurt P&L."""
        return False

    def _force_close(self, pos: _OpenPosition, all_data: pd.DataFrame, day: date) -> None:
        close = self._last_valid_close(all_data, pos.symbol, day)
        if close is None:
            close = pos.entry_price
        ret = (close - pos.entry_price) / pos.entry_price * 100
        self._record_closed(pos, day, close, "expired", ret)

    def _last_valid_close(self, all_data: pd.DataFrame, symbol: str, day: date) -> Optional[float]:
        """Last non-NaN close on or before `day` (review fix #1)."""
        try:
            df = all_data[symbol] if isinstance(all_data.columns, pd.MultiIndex) else all_data
            c = df.loc[df.index.date <= day, "Close"].dropna()
            return float(c.iloc[-1]) if len(c) else None
        except Exception:
            return None

    def _record_closed(
        self, pos: _OpenPosition, exit_date: date, exit_price: float, exit_reason: str, ret_pct: float
    ) -> None:
        trade_value = pos.position_value if pos.position_value > 0 else config.BACKTEST_ASSUMED_TRADE_VALUE
        brokerage = max(trade_value * config.BROKERAGE_PCT, config.BROKERAGE_MIN_RS)
        cost_pct = ((brokerage * 2 + trade_value * config.STT_PCT + trade_value * config.SLIPPAGE_PCT * 2) / trade_value) * 100
        ret_pct = ret_pct - cost_pct
        outcome = "win" if ret_pct > 0 else ("breakeven" if ret_pct == 0 else "loss")
        if exit_reason == "hit_stoploss":
            self._recently_stopped[pos.symbol] = exit_date
        self._closed_trades.append({
            "id": pos.trade_id,
            "symbol": pos.symbol,
            "signal_date": pos.signal_date.isoformat(),
            "entry_price": pos.entry_price,
            "target_price": pos.target_price,
            "stop_loss": pos.stop_loss,
            "holding_days": pos.holding_days,
            "confidence_score": pos.confidence_score,
            "component_scores": json.dumps({
                "volume": pos.volume_score,
                "momentum": pos.momentum_score,
                "technical": pos.technical_score,
                "pattern": pos.pattern_score,
                "spike_score": pos.spike_score,
                "accum_score": pos.accum_score,
                "delivery_score": pos.delivery_score,
                "rsi_score": pos.rsi_score,
                "macd_score": pos.macd_score,
                "sma50_score": pos.sma50_score,
                "sma50_slope_score": pos.sma50_slope_score,
                "sma200_score": pos.sma200_score,
                "range_pos_score": pos.range_pos_score,
                "price_score": pos.price_score,
                "breakout_score": pos.breakout_score,
                "rs_score": pos.rs_score,
                "cb_score": pos.cb_score,
                "rs_delta_score": pos.rs_delta_score,
            }),
            "delivery_percent": pos.delivery_pct,
            "delivery_available": int(pos.delivery_pct is not None),
            "market_regime": pos.market_regime,
            "mode": pos.mode,
            "long_patterns": pos.long_patterns,
            "source": "simulation",
            "scoring_version": config.SCORING_VERSION,
            "status": exit_reason,
            "exit_price": exit_price,
            "exit_date": exit_date.isoformat(),
            "actual_return_pct": round(ret_pct, 4),
            "outcome": outcome,
            "resolution_date": exit_date.isoformat(),
            "position_value": pos.position_value,
            "extensions": pos.extensions,
            "entry_dip_pct": pos.entry_dip_pct,
            "peak_return_pct": pos.peak_return_pct,
            "near_stop_open": pos.near_stop_open,
            "entry_fill": pos.entry_fill,
            "grace_disaster": pos.grace_disaster,
            "rs_score": pos.rs_score,
        })

    # ── data helpers ───────────────────────────────────────────────────────────

    # ── cache helpers ──────────────────────────────────────────────────────────

    def _cache_key(self, symbols: List[str]) -> str:
        raw = ",".join(sorted(symbols))
        return hashlib.md5(raw.encode()).hexdigest()[:16]

    def _cache_valid(self, path: Path) -> bool:
        if not path.exists():
            return False
        age_h = (datetime.now().timestamp() - path.stat().st_mtime) / 3600
        return age_h < _CACHE_TTL_HOURS

    def _precompute_indicators(self, symbols: List[str], all_data: pd.DataFrame) -> None:
        self._ind_cache: Dict[str, pd.DataFrame] = {}
        for sym in symbols:
            try:
                if isinstance(all_data.columns, pd.MultiIndex):
                    if sym not in all_data.columns:
                        continue
                    sym_df = all_data[sym].dropna(subset=["Close"])
                else:
                    sym_df = all_data.dropna(subset=["Close"])
                if len(sym_df) >= 30:
                    self._ind_cache[sym] = indicators.calculate_all_indicators(sym_df)
            except Exception:
                pass

    def _scoring_config_hash(self) -> str:
        vals = [
            getattr(config, k, 0) for k in [
                "SCORING_VERSION",  # bump in config.py whenever scoring_*.py logic changes
                "VOLUME_WEIGHT", "MOMENTUM_WEIGHT", "TECHNICAL_WEIGHT", "PATTERN_WEIGHT",
                "SWING_VOLUME_WEIGHT", "SWING_MOMENTUM_WEIGHT", "SWING_TECHNICAL_WEIGHT", "SWING_PATTERN_WEIGHT",
                "LONG_VOLUME_WEIGHT", "LONG_MOMENTUM_WEIGHT", "LONG_TECHNICAL_WEIGHT", "LONG_FLAT_BASE_BONUS",
                "RS_LOOKBACK_BTST", "RS_LOOKBACK_SWING", "RS_LOOKBACK_LONG",
                "ATR_STOP_LOSS_MULTIPLIER", "ATR_TARGET_MULTIPLIER",
                # pullback-entry (ROADMAP 6d) — flag + thresholds MUST be in the cache key,
                # else flag-flip A/B collides with stale cache (the trap hit 2026-06-05).
                "SWING_PULLBACK_ENABLED", "SWING_PULLBACK_MA_ATR_MULT",
                "SWING_PULLBACK_EXTENDED_ATR", "SWING_PULLBACK_RSI_LOW", "SWING_PULLBACK_RSI_HIGH",
                "SWING_PULLBACK_MAX_DEPTH_PCT", "SWING_PULLBACK_SL_BUFFER_PCT",
            ]
        ]
        vals.append(("_SIM_FLOW_VERSION", _SIM_FLOW_VERSION))  # module-level sim flow version
        return hashlib.md5(str(vals).encode()).hexdigest()[:8]

    def _load_sig_cache(self, symbols: List[str], fetch_period: str) -> None:
        _SIG_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        sym_key = self._cache_key(symbols)
        score_key = self._scoring_config_hash()
        fname = f"sig_{sym_key}_{fetch_period}_{self.mode}_{score_key}.pkl"
        self._sig_cache_file = _SIG_CACHE_DIR / fname
        if self._sig_cache_file.exists():
            try:
                with self._sig_cache_file.open("rb") as f:
                    self._sig_cache = pickle.load(f)  # noqa: S301
                logger.debug("signal cache loaded: %d entries from %s", len(self._sig_cache), fname)
            except Exception:
                self._sig_cache = {}
        else:
            self._sig_cache = {}
        self._sig_cache_dirty = False

    def _flush_sig_cache(self) -> None:
        if not self._sig_cache_dirty or self._sig_cache_file is None:
            return
        try:
            _SIG_CACHE_DIR.mkdir(parents=True, exist_ok=True)
            with self._sig_cache_file.open("wb") as f:
                pickle.dump(self._sig_cache, f, protocol=pickle.HIGHEST_PROTOCOL)
            logger.debug("signal cache saved: %d entries", len(self._sig_cache))
        except Exception as e:
            logger.warning("failed to save signal cache: %s", e)

    def _put_sig_entry(self, key: str, entry: dict) -> None:
        self._sig_cache[key] = entry
        self._sig_cache_dirty = True

    def _sl_target_from_cache(self, entry: dict, holding_days: int) -> Optional[dict]:
        """Recompute SL/target from cached ATR values (keep in sync with signals.get_dynamic_target)."""
        daily_move_pct = entry.get("daily_move_pct", 0)
        entry_price = entry.get("entry_price", 0)
        eff_mode = entry.get("eff_mode", "btst")
        mcap_cat = entry.get("market_cap_category", "large_cap")
        support_level = entry.get("support_level")

        if entry_price <= 0 or daily_move_pct <= 0:
            return None

        tier = "short" if holding_days <= 5 else ("mid" if holding_days <= 15 else "long")

        if eff_mode == "long":
            atr_cap = config.MAX_STOP_LOSS_LARGE_CAP_LONG if mcap_cat == "large_cap" else config.MAX_STOP_LOSS_MIDSMALL_CAP_LONG
        else:
            atr_cap = config.MAX_STOP_LOSS_LARGE_CAP if mcap_cat == "large_cap" else config.MAX_STOP_LOSS_MIDSMALL_CAP

        _sl_mult = config.ATR_STOP_LOSS_MULTIPLIER_LONG if eff_mode == "long" else config.ATR_STOP_LOSS_MULTIPLIER
        raw_sl_pct = daily_move_pct * _sl_mult

        _pct_floor = 0.0
        if tier == "long":
            _pct_floor = getattr(config, "SL_FLOOR_LONG_TIER", 0.0)
        elif tier == "mid":
            _pct_floor = getattr(config, "SL_FLOOR_MID_TIER", 0.0)
        sl_floor = max(daily_move_pct * 1.0, _pct_floor)
        stop_loss_pct = max(min(raw_sl_pct, atr_cap), sl_floor)

        # Pullback SL (piece 4): SMA50-anchored stop cached at scoring time. Use it
        # directly and skip the support-anchor widening (would undo the tight stop).
        pullback_sl_pct = entry.get("pullback_sl_pct")
        if pullback_sl_pct and pullback_sl_pct > 0:
            stop_loss_pct = pullback_sl_pct
        elif support_level and 0 < support_level < entry_price:
            buf = getattr(config, "SUPPORT_SL_BUFFER_PCT", 0.3)
            max_mult = getattr(config, "SUPPORT_SL_MAX_MULTIPLIER", 1.5)
            support_sl_pct = (entry_price - support_level) / entry_price * 100 + buf
            if stop_loss_pct < support_sl_pct <= atr_cap * max_mult:
                stop_loss_pct = support_sl_pct

        _mult = getattr(config, "ATR_TARGET_MULTIPLIER", 0.3)
        if mcap_cat == "large_cap":
            _tcap = {"short": getattr(config, "MAX_TARGET_LARGE_CAP_SHORT", 4.0),
                     "mid":   getattr(config, "MAX_TARGET_LARGE_CAP_MID",   8.0),
                     "long":  getattr(config, "MAX_TARGET_LARGE_CAP_LONG",  15.0)}[tier]
        else:
            _tcap = {"short": getattr(config, "MAX_TARGET_MIDSMALL_CAP_SHORT", 6.0),
                     "mid":   getattr(config, "MAX_TARGET_MIDSMALL_CAP_MID",   12.0),
                     "long":  getattr(config, "MAX_TARGET_MIDSMALL_CAP_LONG",  20.0)}[tier]
        target_pct = min(daily_move_pct * holding_days * _mult, _tcap)

        if target_pct < stop_loss_pct * 1.3:
            target_pct = min(stop_loss_pct * 1.3, _tcap)
        if target_pct <= stop_loss_pct:
            return None

        stop_loss_price = entry_price * (1 - stop_loss_pct / 100)
        target_price = entry_price * (1 + target_pct / 100)
        risk_r = entry_price - stop_loss_price
        reward_r = target_price - entry_price
        rr = reward_r / risk_r if risk_r > 0 else 0

        return {
            "target_pct": round(target_pct, 2),
            "stop_loss_pct": round(stop_loss_pct, 2),
            "entry": round(entry_price, 2),
            "target_price": round(target_price, 2),
            "stop_loss_price": round(stop_loss_price, 2),
            "risk_reward": round(rr, 2),
            "daily_move_pct": round(daily_move_pct, 2),
        }

    def _fetch_stock_meta(self, symbols: List[str]) -> Dict[str, dict]:
        """Fetch sector/industry for each symbol from yfinance (parallel). Cached 24h."""
        _CACHE_DIR.mkdir(parents=True, exist_ok=True)
        key = self._cache_key(symbols)
        meta_path = _CACHE_DIR / f"meta_{key}.json"

        if self.use_cache and self._cache_valid(meta_path):
            logger.debug("sim meta cache hit: %s", meta_path)
            with meta_path.open() as f:
                return json.load(f)

        def _one(sym):
            try:
                info = yf.Ticker(sym).info
                return sym, {
                    "sector": info.get("sector"),
                    "industry": info.get("industry"),
                    "shares_outstanding": info.get("sharesOutstanding") or info.get("impliedSharesOutstanding"),
                }
            except Exception:
                return sym, {"sector": None, "industry": None, "shares_outstanding": None}

        with ThreadPoolExecutor(max_workers=10) as ex:
            result = dict(ex.map(_one, symbols))

        with meta_path.open("w") as f:
            json.dump(result, f)
        return result

    def _fetch_data(
        self, symbols: List[str], start_date: date, fetch_period: str = "1y", extra: List[str] = (),
    ) -> pd.DataFrame:
        """Bulk OHLCV fetch via yfinance. Cached to JSON for 24h.
        extra: additional tickers needed for context only (e.g. Nifty50 for breadth)."""
        extra = [x for x in extra if x not in set(symbols)]
        _CACHE_DIR.mkdir(parents=True, exist_ok=True)
        # Swing needs 400-bar warmup too: SMA200 slope (technical, 8pts) + the pullback
        # uptrend guard both require 220+ bars. 90 starved TRAIN → 0 trades early (mirror
        # of the live piece-1 fix that bumped swing OHLCV fetch 3mo → 1y).
        warmup_days = 400 if self.mode in ("long", "auto", "swing") else 90
        key = self._cache_key(list(symbols) + list(extra) + [NIFTY_TICKER, VIX_TICKER] + _ALL_SECTOR_TICKERS + [fetch_period, self.mode, f"w{warmup_days}"])
        data_path = _CACHE_DIR / f"ohlcv_{key}.json"

        if self.use_cache and self._cache_valid(data_path):
            logger.debug("sim ohlcv cache hit: %s", data_path)
            loaded = pd.read_json(data_path, orient="split")
            loaded.index = pd.to_datetime(loaded.index)
            if loaded.columns.str.contains("__").any():
                loaded.columns = pd.MultiIndex.from_tuples(
                    [tuple(c.split("__", 1)) for c in loaded.columns]
                )
            # Validate: Nifty must have non-empty Close data — guard against partial downloads
            nifty_ok = (
                isinstance(loaded.columns, pd.MultiIndex)
                and NIFTY_TICKER in loaded.columns
                and not loaded[NIFTY_TICKER]["Close"].dropna().empty
            )
            if nifty_ok:
                return loaded
            logger.warning("sim ohlcv cache corrupted (Nifty has no data), re-downloading: %s", data_path)
            data_path.unlink(missing_ok=True)

        download_syms = list(symbols) + list(extra) + [NIFTY_TICKER, VIX_TICKER] + _ALL_SECTOR_TICKERS
        warmup_start = start_date - timedelta(days=warmup_days)
        df = pd.DataFrame()
        for attempt in range(1, 4):
            df = yf.download(
                download_syms,
                start=warmup_start.strftime("%Y-%m-%d"),
                end=date.today().strftime("%Y-%m-%d"),
                interval="1d",
                group_by="ticker",
                auto_adjust=True,
                progress=False,
            )
            nifty_valid = (
                isinstance(df.columns, pd.MultiIndex)
                and NIFTY_TICKER in df.columns
                and not df[NIFTY_TICKER]["Close"].dropna().empty
            )
            if nifty_valid:
                break
            if attempt < 3:
                logger.warning("yfinance returned partial data (attempt %d/3), retrying in %ds", attempt, attempt * 5)
                time.sleep(attempt * 5)
        else:
            logger.warning("yfinance returned partial data after 3 attempts, proceeding without cache")
            return df

        flat = df.copy()
        if isinstance(flat.columns, pd.MultiIndex):
            flat.columns = ["__".join(col).strip() for col in flat.columns]
        flat.to_json(data_path, orient="split", date_format="iso")
        return df

    def _trading_days(
        self, all_data: pd.DataFrame, symbols: List[str], start: date, end: date
    ) -> List[date]:
        if isinstance(all_data.columns, pd.MultiIndex):
            # Prefer Nifty (always downloaded) so a single NaN-heavy symbol doesn't give 0 days
            anchors = [NIFTY_TICKER] + list(symbols)
            valid = next(
                (s for s in anchors if s in all_data.columns and not all_data[s]["Close"].dropna().empty),
                None,
            )
            if not valid:
                return []
            dates = all_data[valid].dropna(subset=["Close"]).index
        else:
            dates = all_data.dropna(subset=["Close"]).index
        return [d.date() for d in dates if start <= d.date() <= end]

    def _sym_slice(self, all_data: pd.DataFrame, symbol: str, up_to: date) -> Optional[pd.DataFrame]:
        try:
            if isinstance(all_data.columns, pd.MultiIndex):
                if symbol not in all_data.columns:
                    return None
                df = all_data[symbol]
            else:
                df = all_data
            sliced = df[df.index.date < up_to]  # strict < to avoid look-ahead
            return sliced.dropna(subset=["Close"]) if not sliced.empty else None
        except Exception:
            return None

    def _day_row(self, all_data: pd.DataFrame, symbol: str, day: date) -> Optional[pd.Series]:
        try:
            if isinstance(all_data.columns, pd.MultiIndex):
                df = all_data[symbol]
            else:
                df = all_data
            rows = df[df.index.date == day]
            return rows.iloc[0] if not rows.empty else None
        except Exception:
            return None

    def _get_vix(self, all_data: pd.DataFrame, day: date) -> Optional[float]:
        """Last VIX close strictly before `day` (entry decided at D-1 close — no look-ahead)."""
        try:
            if isinstance(all_data.columns, pd.MultiIndex) and VIX_TICKER in all_data.columns:
                vix_df = all_data[VIX_TICKER]
                rows = vix_df[vix_df.index.date < day].dropna(subset=["Close"])
                if not rows.empty:
                    return float(rows["Close"].iloc[-1])
        except Exception:
            pass
        return None

    def _regime(self, all_data: pd.DataFrame, day: date, include_today: bool = True) -> str:
        """Nifty regime as of `day`.

        include_today=True  → uses D's close (exits: decided/filled at D's close).
        include_today=False → bars before D only (entries: decided at D-1 close).
        """
        try:
            if isinstance(all_data.columns, pd.MultiIndex) and NIFTY_TICKER in all_data.columns:
                nifty = all_data[NIFTY_TICKER]
            else:
                return "unknown"
            dates = nifty.index.date
            mask = dates <= day if include_today else dates < day
            sliced = nifty[mask].dropna(subset=["Close"])
            return self._calc_regime(sliced)
        except Exception:
            return "unknown"

    def _sector_adjustment(
        self, all_data: pd.DataFrame, sector: Optional[str], industry: Optional[str], up_to: date
    ) -> int:
        """Return sector strength confidence adjustment (+3 strong, -5 weak, 0 neutral/unknown)."""
        if industry and industry in INDUSTRY_INDEX_MAP:
            ticker = INDUSTRY_INDEX_MAP[industry]
        elif sector:
            ticker = SECTOR_INDEX_MAP.get(sector)
        else:
            return 0
        if not ticker:
            return 0
        try:
            if isinstance(all_data.columns, pd.MultiIndex) and ticker in all_data.columns:
                df = all_data[ticker]
            else:
                return 0
            sliced = df[df.index.date < up_to].dropna(how="all")
            if len(sliced) < 21:
                return 0
            close = sliced["Close"].dropna()
            if len(close) < 21:
                return 0
            current = float(close.iloc[-1])
            sma20 = float(close.rolling(20).mean().iloc[-1])
            if pd.isna(sma20) or current < sma20:
                return -PENALTY_WEAK_SECTOR
            if len(close) >= 51:
                sma50 = float(close.rolling(50).mean().iloc[-1])
                if not pd.isna(sma50) and current > sma50:
                    return BONUS_STRONG_SECTOR
            return 0
        except Exception:
            return 0

    def _nifty_slice(self, all_data: pd.DataFrame, up_to: date) -> Optional[pd.DataFrame]:
        try:
            if isinstance(all_data.columns, pd.MultiIndex) and NIFTY_TICKER in all_data.columns:
                nifty = all_data[NIFTY_TICKER]
            else:
                return None
            sliced = nifty[nifty.index.date < up_to].dropna(how="all")
            if sliced.index.tz is not None:
                sliced = sliced.copy()
                sliced.index = sliced.index.tz_localize(None)
            return sliced if not sliced.empty else None
        except Exception:
            return None

    def _precompute_breadth(self, all_data: pd.DataFrame, trading_days: List[date]) -> None:
        """Breadth per trading day → self._breadth_by_day (in memory, no DB).

        Same rule as live (src.market.breadth): % of CURRENT Nifty50 names above SMA20.
        Day D uses the breadth of the last bar before D (entry decided at D-1 close).
        P1-5: was the sim's own universe + DB 'INSERT OR IGNORE' (first run won forever).
        Known bias: today's constituents applied to past dates (survivorship, small).
        """
        self._breadth_by_day = {}
        if not isinstance(all_data.columns, pd.MultiIndex):
            return
        cols = [s for s in self._breadth_syms if s in all_data.columns.get_level_values(0)]
        if not cols:
            return
        closes = pd.DataFrame({s: all_data[s]["Close"] for s in cols})
        series = breadth_series(closes)
        if series.empty:
            return
        dates = series.index.date
        import bisect
        for day in trading_days:
            k = bisect.bisect_left(dates, day) - 1  # last bar strictly before `day`
            if k >= 0:
                self._breadth_by_day[day] = float(series.iloc[k])

    def _signal_type(
        self, confidence: int, regime: str, mode: str, tier: str,
        delivery_available: bool, rs_value: Optional[float], change_pct: float,
        base_threshold: int = None,
    ) -> str:
        """Mirror BTSTScreener._determine_signal_type — regime threshold + RS gate."""
        base = base_threshold if base_threshold is not None else config.MIN_CONFIDENCE_THRESHOLD
        if tier == "short":
            _bear_adj, _sideways_adj = 10, 12
        elif tier == "medium":
            _bear_adj, _sideways_adj = 18, 8
        else:
            _bear_adj, _sideways_adj = config.REGIME_BEAR_ADJUSTMENT, config.REGIME_SIDEWAYS_ADJUSTMENT
        # Allow CLI overrides for tuning experiments
        if self.sideways_adj is not None:
            _sideways_adj = self.sideways_adj
        if self.bear_adj is not None:
            _bear_adj = self.bear_adj
        bear_adj, sideways_adj = _bear_adj, _sideways_adj

        if regime in ("bear", "unknown"):
            threshold = base + bear_adj
        elif regime == "sideways":
            threshold = base + sideways_adj
        else:
            if mode == "swing":
                threshold = config.MIN_CONFIDENCE_SWING
            elif mode == "long":
                threshold = config.MIN_CONFIDENCE_LONG
            else:
                threshold = config.MIN_CONFIDENCE_BULL

        if not delivery_available and regime == "bull" and mode == "btst":
            max_achievable = 100 - config.VOLUME_WEIGHT // 2
            threshold = int(threshold * max_achievable / 100)

        # RS gate
        if rs_value is not None:
            if regime in ("sideways", "bear", "unknown"):
                buy_conf = config.RS_BUY_CONFIDENCE_SIDEWAYS if regime == "sideways" else config.RS_BUY_CONFIDENCE_BEAR
                watch_conf = config.RS_WATCH_CONFIDENCE_SIDEWAYS if regime == "sideways" else config.RS_WATCH_CONFIDENCE_BEAR
                if rs_value >= config.RS_STRONG_THRESHOLD and confidence >= buy_conf:
                    return "BUY"
                elif rs_value >= config.RS_WEAK_THRESHOLD and confidence >= watch_conf:
                    return "WATCH"
                elif rs_value < config.RS_WEAK_THRESHOLD:
                    pass  # fall through to threshold logic
            elif regime == "bull" and rs_value < config.RS_WEAK_THRESHOLD:
                # Underperforming Nifty in bull — downgrade to WATCH (v28: tightened from -3% drag to 0%)
                if confidence >= threshold:
                    return "WATCH"

        if confidence >= threshold:
            return "BUY" if regime == "bull" else "WATCH"
        elif change_pct < -2:
            return "AVOID"
        return "HOLD"

    def _calc_regime(self, df: pd.DataFrame) -> str:
        """Shared rule with live (P1-3) — see market_regime.classify_regime."""
        from src.analysis.market_regime import classify_regime
        return classify_regime(df)["regime"]

    # ── persistence + result ───────────────────────────────────────────────────

    def _persist_trades(self) -> None:
        if not self._closed_trades:
            return
        from src.storage.database import get_db
        conn = get_db()
        try:
            with conn:
                for t in self._closed_trades:
                    conn.execute("""
                        INSERT OR REPLACE INTO signal_records (
                            id, symbol, signal_date, entry_price, target_price, stop_loss,
                            holding_days, confidence_score, component_scores,
                            delivery_percent, delivery_available, market_regime, mode, long_patterns, source,
                            status, exit_price, exit_date, actual_return_pct, outcome, resolution_date,
                            scoring_version
                        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """, (
                        t["id"], t["symbol"], t["signal_date"],
                        t["entry_price"], t["target_price"], t["stop_loss"],
                        t["holding_days"], t["confidence_score"], t["component_scores"],
                        t["delivery_percent"], t["delivery_available"], t["market_regime"],
                        t["mode"], t["long_patterns"], t["source"], t["status"], t["exit_price"], t["exit_date"],
                        t["actual_return_pct"], t["outcome"], t["resolution_date"],
                        t.get("scoring_version"),
                    ))
        finally:
            conn.close()

    def _gap_stats(self) -> Dict[str, Dict]:
        """P1-6 measure: trades bought within 1×ATR of stop vs the rest (not a gate)."""
        out: Dict[str, Dict] = {}
        for key, flag in (("near_stop", True), ("normal", False)):
            grp = [t for t in self._closed_trades if bool(t.get("near_stop_open")) is flag]
            n = len(grp)
            w = sum(1 for t in grp if t["outcome"] == "win")
            out[key] = {
                "trades": n, "wins": w,
                "win_rate": round(w / n * 100, 1) if n else 0.0,
                "avg_return_pct": round(sum(t["actual_return_pct"] for t in grp) / n, 2) if n else 0.0,
                "pnl": round(sum(t["actual_return_pct"] / 100 * t.get("position_value", 0) for t in grp), 0),
            }
        out["open_missing"] = {"count": self._rejections_info.get("open_missing", 0)}
        return out

    def _build_result(self) -> SimulationResult:
        if not self._closed_trades:
            empty = SimulationResult()
            empty.rejections = dict(sorted(self._rejections.items(), key=lambda x: -x[1]))
            return empty

        wins = [t for t in self._closed_trades if t["outcome"] == "win"]
        losses = [t for t in self._closed_trades if t["outcome"] == "loss"]
        total = len(self._closed_trades)
        all_returns = [t["actual_return_pct"] for t in self._closed_trades]

        total_pnl = sum(t["actual_return_pct"] / 100 * t.get("position_value", self._capital / self.max_positions) for t in self._closed_trades)
        avg_pos = sum(t.get("position_value", 0) for t in self._closed_trades) / total if total else 0

        total_ext = sum(t.get("extensions", 0) for t in self._closed_trades)
        result = SimulationResult(
            total_trades=total,
            wins=len(wins),
            losses=len(losses),
            win_rate=len(wins) / total * 100 if total else 0,
            avg_return_pct=sum(all_returns) / total if total else 0,
            avg_win_pct=sum(t["actual_return_pct"] for t in wins) / len(wins) if wins else 0,
            avg_loss_pct=sum(t["actual_return_pct"] for t in losses) / len(losses) if losses else 0,
            total_pnl_amount=round(total_pnl, 2),
            ending_capital=round(self._capital + total_pnl, 2),
            starting_capital=self._capital,
            avg_position_size=round(avg_pos, 0),
            total_extensions=total_ext,
        )

        result.rejections = dict(sorted(self._rejections.items(), key=lambda x: -x[1]))
        result.gap_stats = self._gap_stats()

        # Component correlation: avg score for wins vs losses
        all_components = [
            "volume", "momentum", "technical", "pattern",
            "spike_score", "accum_score", "delivery_score",
            "rsi_score", "macd_score", "sma50_score", "sma50_slope_score", "sma200_score", "range_pos_score",
            "price_score", "breakout_score", "rs_score", "cb_score", "rs_delta_score",
        ]
        for component in all_components:
            def _avg(group, comp=component):
                vals = []
                for t in group:
                    try:
                        scores = json.loads(t["component_scores"]) if isinstance(t["component_scores"], str) else t["component_scores"]
                        vals.append(scores.get(comp, 0))
                    except Exception:
                        pass
                return sum(vals) / len(vals) if vals else 0.0

            result.component_avgs[component] = {
                "wins": _avg(wins),
                "losses": _avg(losses),
            }

        # Pattern breakdown (long mode only — other modes have empty long_patterns)
        all_patterns: set[str] = set()
        for t in self._closed_trades:
            if t.get("long_patterns"):
                all_patterns.update(p for p in t["long_patterns"].split(",") if p)

        if all_patterns:
            base_wr = result.win_rate
            for pat in sorted(all_patterns):
                with_pat = [t for t in self._closed_trades if pat in (t.get("long_patterns") or "").split(",")]
                without_pat = [t for t in self._closed_trades if pat not in (t.get("long_patterns") or "").split(",")]
                w_wins = [t for t in with_pat if t["outcome"] == "win"]
                w_wr = len(w_wins) / len(with_pat) * 100 if with_pat else 0.0
                w_avg = sum(t["actual_return_pct"] for t in with_pat) / len(with_pat) if with_pat else 0.0
                wo_wr = len([t for t in without_pat if t["outcome"] == "win"]) / len(without_pat) * 100 if without_pat else 0.0
                result.pattern_breakdown[pat] = {
                    "trades": len(with_pat),
                    "win_rate": round(w_wr, 1),
                    "avg_return": round(w_avg, 2),
                    "vs_base": round(w_wr - base_wr, 1),
                    "without_win_rate": round(wo_wr, 1),
                }

        return result
