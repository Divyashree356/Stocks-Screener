"""Paper trading simulator — replays historical OHLCV with real delivery data.

Generates signals day-by-day using the same scoring as the live screener,
simulates entry/exit with realistic portfolio constraints, and stores every
closed trade in signal_records (source='simulation') for outcome correlation.
"""

import json
import logging
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Dict, List, Optional

import pandas as pd
import yfinance as yf
from rich.progress import BarColumn, Progress, SpinnerColumn, TaskProgressColumn, TextColumn

from src.core import indicators
from src.core.indicators import calculate_adx
from src.core.scoring import (
    calculate_delivery_score,
    calculate_momentum_score,
    calculate_pattern_score,
    calculate_period_rsi,
    calculate_technical_score,
    calculate_volume_accumulation_score,
    calculate_volume_spike_score,
    holding_tier,
)
from src.core.models import Stock
from src.core.indicators.volatility import detect_consolidation_breakout
from src.data.delivery_history import get_historical_delivery, get_delivery_zscore_as_of
from src.data.breadth_history import store_breadth, get_historical_breadth_penalty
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

# Same max-score as backtester (delivery included when available)
_SIM_MAX_SCORE_NO_DELIVERY = (config.VOLUME_WEIGHT // 2) + 10 + config.MOMENTUM_WEIGHT + config.TECHNICAL_WEIGHT + config.PATTERN_WEIGHT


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
    position_value: float = 0.0
    sl_grace_days: int = 3  # SL ignored during first N days — allow recovery
    extensions: int = 0     # number of times hold was extended past original exit
    highest_price: float = 0.0  # peak price seen during hold (for trailing stop)
    peak_return_pct: float = 0.0  # max favorable excursion % seen during hold
    grace_extended: bool = False  # grace period extension applied once already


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


class PaperTrader:
    """Replay historical OHLCV to generate simulated trades with component scores."""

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
    ):
        self.mode = mode
        self.max_positions = max_positions
        self.min_confidence = min_confidence
        self.sideways_adj = sideways_adj  # None = use tier defaults
        self.bear_adj = bear_adj
        self.adaptive_holding = adaptive_holding  # Option B: 15d bull, 10d sideways/bear
        self.lower_ext_gates = lower_ext_gates    # kept for CLI compat, no longer affects logic
        self.sl_grace_days = sl_grace_days if sl_grace_days is not None else config.SL_GRACE_DAYS
        self._closed_trades: List[dict] = []
        self._recently_stopped: Dict[str, date] = {}  # symbol → SL exit date; skip re-entry for 5d
        self._stock_meta: Dict[str, dict] = {}
        self._capital: float = 0.0
        self._position_size: float = 0.0
        self._rejections: Dict[str, int] = {}  # symbol → {sector, industry}

    def run(
        self,
        symbols: List[str],
        holding_days: int,
        start_date: date,
        end_date: date,
        capital: float,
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
            all_data = self._fetch_data(symbols, start_date)
            progress.update(t_data, completed=True)

            trading_days = self._trading_days(all_data, symbols, start_date, end_date)

            t_breadth = progress.add_task("Computing historical breadth...", total=None)
            self._precompute_breadth(all_data, symbols, trading_days)
            progress.update(t_breadth, completed=True)

            t_replay = progress.add_task(f"Replaying {len(trading_days)} days...", total=len(trading_days))
            open_positions: List[_OpenPosition] = []
            max_deployed = capital * config.MAX_CAPITAL_DEPLOYED_PCT / 100

            for i, day in enumerate(trading_days):
                nifty_regime = self._regime(all_data, day)
                open_positions = self._close_expired(open_positions, all_data, day, nifty_regime)
                vix = self._get_vix(all_data, day)
                vix_high = vix is not None and vix > config.VIX_HALVE_POSITION_THRESHOLD
                deployed = sum(p.position_value for p in open_positions)
                if deployed < max_deployed:
                    held_syms = {p.symbol for p in open_positions}
                    for sym in symbols:
                        deployed = sum(p.position_value for p in open_positions)
                        if sym in held_syms:
                            continue
                        if sym in self._recently_stopped and day < self._recently_stopped[sym] + timedelta(days=5):
                            continue
                        if deployed >= max_deployed:
                            break
                        pos = self._try_open(sym, day, holding_days, all_data, nifty_regime, sizer, deployed, max_deployed, vix_high=vix_high)
                        if pos:
                            open_positions.append(pos)
                            held_syms.add(sym)
                progress.update(t_replay, completed=i + 1)

            # Force-close any still-open positions at last available price
            if trading_days:
                last_day = trading_days[-1]
                for pos in open_positions:
                    self._force_close(pos, all_data, last_day)

        self._persist_trades()
        return self._build_result()

    # ── per-day helpers ────────────────────────────────────────────────────────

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

        # Option B: regime-adaptive holding — bull=15d, sideways/bear=10d
        if self.adaptive_holding:
            holding_days = 15 if regime == "bull" else 10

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
        delivery_pct = get_historical_delivery(clean_sym, day)
        delivery_zscore = get_delivery_zscore_as_of(clean_sym, day)
        tier = holding_tier(holding_days)
        support, resistance = indicators.calculate_swing_support_resistance(df)
        rsi_period = 14 if tier == "short" else (21 if tier == "medium" else 28)
        close = df["Close"]
        period_rsi = calculate_period_rsi(close, rsi_period) if len(close) >= rsi_period + 5 else None

        eff_mode = self.mode
        if eff_mode == "auto":
            eff_mode = "btst" if tier == "short" else ("swing" if tier == "medium" else "long")

        # Partial candle guard (same as live screener)
        avg_vol = df["Volume"].rolling(20).mean().iloc[-1]
        is_partial = latest["Volume"] < avg_vol * 0.3 and len(df) > 1
        completed_row = df.iloc[-2] if is_partial else latest
        completed_df = df.iloc[:-1] if is_partial else df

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

        if eff_mode == "swing":
            from src.core.scoring_swing import (
                calculate_swing_volume_score,
                calculate_swing_momentum_score,
                calculate_swing_technical_score,
                calculate_swing_pattern_score,
            )
            volume_score, delivery_available, _ = calculate_swing_volume_score(
                stock, completed_row, df, delivery_pct=delivery_pct, delivery_zscore=delivery_zscore
            )
            momentum_score = calculate_swing_momentum_score(stock, latest, df, rs_value=rs_value, consolidation_breakout=is_cb)
            technical_score = calculate_swing_technical_score(latest, support, resistance, period_rsi, df=df)
            pattern_score, _cp, _pat = calculate_swing_pattern_score(stock, completed_row, support, resistance, df=completed_df)
            raw = volume_score + momentum_score + technical_score + pattern_score
            confidence = min(raw, 100)
        elif eff_mode == "long":
            from src.core.scoring_long import (
                calculate_long_volume_score,
                calculate_long_momentum_score,
                calculate_long_technical_score,
            )
            delivery_available = delivery_pct is not None
            volume_score = calculate_long_volume_score(stock, completed_row, df)
            momentum_score = calculate_long_momentum_score(stock, latest, df, period_rsi, rs_value=rs_value)
            technical_score = calculate_long_technical_score(latest, df)
            pattern_score = 0
            raw = volume_score + momentum_score + technical_score
            _long_max = config.LONG_VOLUME_WEIGHT + config.LONG_MOMENTUM_WEIGHT + config.LONG_TECHNICAL_WEIGHT
            confidence = min(round(raw * 100 / _long_max), 100) if _long_max > 0 else 0
        else:
            # btst
            vol_spike_score = calculate_volume_spike_score(stock, completed_row)
            accum_score = calculate_volume_accumulation_score(df, tier)
            delivery_score, delivery_available = calculate_delivery_score(delivery_pct, symbol, delivery_zscore=delivery_zscore)
            volume_score = min(vol_spike_score + accum_score + delivery_score, config.VOLUME_WEIGHT)
            momentum_score = calculate_momentum_score(stock, latest, df, tier, rs_value=rs_value, consolidation_breakout=is_cb)
            technical_score = calculate_technical_score(latest, support, resistance, tier, period_rsi, df=df)
            pattern_score, _cp, _pat = calculate_pattern_score(stock, completed_row, support, resistance, df=completed_df, tier=tier)
            raw = volume_score + momentum_score + technical_score + pattern_score
            max_score = 100 if delivery_available else _SIM_MAX_SCORE_NO_DELIVERY
            confidence = min(round(raw * 100 / max_score), 100) if max_score > 0 else 0

        # ATR volatility penalty (same as live screener)
        _sl_large = config.MAX_STOP_LOSS_LARGE_CAP_LONG if eff_mode == "long" else config.MAX_STOP_LOSS_LARGE_CAP
        _sl_midsmall = config.MAX_STOP_LOSS_MIDSMALL_CAP_LONG if eff_mode == "long" else config.MAX_STOP_LOSS_MIDSMALL_CAP
        risk = indicators.get_dynamic_target(
            historical_df=df, holding_days=holding_days, atr_period=14,
            multiplier_per_day=config.ATR_TARGET_MULTIPLIER,
            max_target_large_cap=config.MAX_TARGET_LARGE_CAP,
            max_target_midsmall_cap=config.MAX_TARGET_MIDSMALL_CAP,
            atr_stop_loss_multiplier=config.ATR_STOP_LOSS_MULTIPLIER,
            max_stop_loss_large_cap=_sl_large,
            max_stop_loss_midsmall_cap=_sl_midsmall,
        )
        if risk is None:
            _reject("invalid_rr:target_lte_sl")
            return None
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
        meta = self._stock_meta.get(symbol, {})
        sector_adj = self._sector_adjustment(all_data, meta.get("sector"), meta.get("industry"), day)
        confidence = max(0, confidence + sector_adj)

        # Market breadth penalty (same as live screener)
        breadth_penalty, _breadth_reason = get_historical_breadth_penalty(day)
        confidence = max(0, confidence - breadth_penalty)

        # Signal type gate — mirrors _determine_signal_type (regime + RS gate)
        signal_type = self._signal_type(confidence, regime, eff_mode, tier, delivery_available, rs_value, price_change, self.min_confidence)
        if signal_type not in ("BUY", "WATCH"):
            _reject(f"signal_gate:{signal_type.lower()}:{regime}")
            return None

        raw_target = risk.get("target_price")
        raw_sl = risk.get("stop_loss_price")
        target = float(raw_target) if raw_target is not None and pd.notna(raw_target) else current_price * 1.04
        stop_loss = float(raw_sl) if raw_sl is not None and pd.notna(raw_sl) else current_price * 0.98

        # R:R gate
        risk_reward = risk.get("risk_reward", 0) or 0
        if risk_reward < config.MIN_RISK_REWARD:
            _reject(f"rr_gate:{risk_reward:.1f}")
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

        return _OpenPosition(
            trade_id=str(uuid.uuid4()),
            symbol=symbol,
            signal_date=day,
            entry_price=current_price,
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
            sl_grace_days=self.sl_grace_days,
            highest_price=current_price,
        )

    def _close_expired(
        self, positions: List[_OpenPosition], all_data: pd.DataFrame, day: date, regime: str = "unknown"
    ) -> List[_OpenPosition]:
        remaining = []
        for pos in positions:
            sym_row = self._day_row(all_data, pos.symbol, day)
            if sym_row is None:
                remaining.append(pos)
                continue

            day_high = float(sym_row.get("High", pos.entry_price))
            day_low = float(sym_row.get("Low", pos.entry_price))
            day_close = float(sym_row.get("Close", pos.entry_price))

            # Update peak favorable excursion
            day_return = (day_high - pos.entry_price) / pos.entry_price * 100
            if day_return > pos.peak_return_pct:
                pos.peak_return_pct = round(day_return, 2)

            exit_price = None
            exit_reason = None

            days_held = (day - pos.signal_date).days
            in_grace = days_held <= pos.sl_grace_days

            if day_low <= pos.stop_loss and not in_grace:
                exit_price = pos.stop_loss
                exit_reason = "hit_stoploss"
            elif day_low <= pos.stop_loss and in_grace and not pos.grace_extended:
                # SL hit during grace — extend exit_date once only
                pos.exit_date = pos.exit_date + timedelta(days=pos.sl_grace_days)
                pos.grace_extended = True
            elif day_high >= pos.target_price:
                exit_price = pos.target_price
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
        sym_row = self._day_row(all_data, pos.symbol, day)
        close = float(sym_row.get("Close", pos.entry_price)) if sym_row is not None else pos.entry_price
        ret = (close - pos.entry_price) / pos.entry_price * 100
        self._record_closed(pos, day, close, "expired", ret)

    def _record_closed(
        self, pos: _OpenPosition, exit_date: date, exit_price: float, exit_reason: str, ret_pct: float
    ) -> None:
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
            }),
            "delivery_percent": pos.delivery_pct,
            "delivery_available": int(pos.delivery_pct is not None),
            "market_regime": pos.market_regime,
            "source": "simulation",
            "status": exit_reason,
            "exit_price": exit_price,
            "exit_date": exit_date.isoformat(),
            "actual_return_pct": round(ret_pct, 4),
            "outcome": outcome,
            "resolution_date": exit_date.isoformat(),
            "position_value": pos.position_value,
            "extensions": pos.extensions,
        })

    # ── data helpers ───────────────────────────────────────────────────────────

    def _fetch_stock_meta(self, symbols: List[str]) -> Dict[str, dict]:
        """Fetch sector/industry for each symbol from yfinance (parallel)."""
        def _one(sym):
            try:
                info = yf.Ticker(sym).info
                return sym, {"sector": info.get("sector"), "industry": info.get("industry")}
            except Exception:
                return sym, {"sector": None, "industry": None}

        with ThreadPoolExecutor(max_workers=10) as ex:
            return dict(ex.map(_one, symbols))

    def _fetch_data(self, symbols: List[str], start_date: date) -> pd.DataFrame:
        download_syms = list(symbols) + [NIFTY_TICKER, VIX_TICKER] + _ALL_SECTOR_TICKERS
        # Fetch 1y to get enough history for indicators even at start_date
        return yf.download(
            download_syms,
            period="1y",
            interval="1d",
            group_by="ticker",
            auto_adjust=True,
            progress=False,
        )

    def _trading_days(
        self, all_data: pd.DataFrame, symbols: List[str], start: date, end: date
    ) -> List[date]:
        if isinstance(all_data.columns, pd.MultiIndex):
            valid = next((s for s in symbols if s in all_data.columns), None)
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
        try:
            if isinstance(all_data.columns, pd.MultiIndex) and VIX_TICKER in all_data.columns:
                vix_df = all_data[VIX_TICKER]
                rows = vix_df[vix_df.index.date == day].dropna(subset=["Close"])
                if not rows.empty:
                    return float(rows["Close"].iloc[0])
        except Exception:
            pass
        return None

    def _regime(self, all_data: pd.DataFrame, day: date) -> str:
        try:
            if isinstance(all_data.columns, pd.MultiIndex) and NIFTY_TICKER in all_data.columns:
                nifty = all_data[NIFTY_TICKER]
            else:
                return "unknown"
            sliced = nifty[nifty.index.date <= day].dropna(subset=["Close"])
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

    def _precompute_breadth(
        self, all_data: pd.DataFrame, symbols: List[str], trading_days: List[date]
    ) -> None:
        """Compute % of Nifty50 stocks above SMA20 per trading day and bulk-store.

        Pre-computes SMA20 series once per symbol (O(N)), then looks up by date.
        Uses shift(1) so day D uses D-1 close — no look-ahead.
        Batch-inserts all days in one DB transaction.
        """
        tracked = [s for s in symbols if isinstance(all_data.columns, pd.MultiIndex) and s in all_data.columns]
        if not tracked:
            return

        # Pre-compute above_sma20 boolean series per symbol (shift=1 → no look-ahead)
        above_map: Dict[str, pd.Series] = {}
        for sym in tracked:
            try:
                df = all_data[sym] if isinstance(all_data.columns, pd.MultiIndex) else all_data
                close = df["Close"].dropna()
                sma20 = close.rolling(20).mean()
                above_map[sym] = (close > sma20).shift(1)  # D uses D-1 value
            except Exception:
                continue

        rows = []
        for day in trading_days:
            above = 0
            total = 0
            for sym, series in above_map.items():
                try:
                    mask = series.index.date == day
                    if not mask.any():
                        continue
                    val = series[mask].iloc[0]
                    if pd.isna(val):
                        continue
                    total += 1
                    if bool(val):
                        above += 1
                except Exception:
                    continue
            if total > 0:
                rows.append((day.isoformat(), round(above / total * 100, 1)))

        if rows:
            from src.storage.database import get_db
            conn = get_db()
            with conn:
                conn.executemany(
                    "INSERT OR IGNORE INTO breadth_history (date, pct_above_sma20) VALUES (?, ?)",
                    rows,
                )
            conn.close()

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
            elif regime == "bull" and rs_value < config.RS_BULL_DRAG_THRESHOLD:
                if confidence >= threshold:
                    return "WATCH"

        if confidence >= threshold:
            return "BUY" if regime == "bull" else "WATCH"
        elif change_pct < -2:
            return "AVOID"
        return "HOLD"

    def _calc_regime(self, df: pd.DataFrame) -> str:
        if len(df) < 50:
            return "unknown"
        close = df["Close"]
        current = close.iloc[-1]
        ema50 = close.ewm(span=50, adjust=False).mean().iloc[-1]
        adx_series = calculate_adx(df, period=14)
        adx = adx_series.iloc[-1] if len(adx_series) > 0 else 0
        if len(df) >= 200:
            ema200 = close.ewm(span=200, adjust=False).mean().iloc[-1]
            if current > ema50 and current > ema200 and adx > 25:
                return "bull"
            elif current < ema50 and current < ema200 and adx > 20:
                return "bear"
            return "sideways"
        else:
            if current > ema50 and adx > 25:
                return "bull"
            elif current < ema50 and adx > 20:
                return "bear"
            return "sideways"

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
                        INSERT OR IGNORE INTO signal_records (
                            id, symbol, signal_date, entry_price, target_price, stop_loss,
                            holding_days, confidence_score, component_scores,
                            delivery_percent, delivery_available, market_regime, source,
                            status, exit_price, exit_date, actual_return_pct, outcome, resolution_date
                        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """, (
                        t["id"], t["symbol"], t["signal_date"],
                        t["entry_price"], t["target_price"], t["stop_loss"],
                        t["holding_days"], t["confidence_score"], t["component_scores"],
                        t["delivery_percent"], t["delivery_available"], t["market_regime"],
                        t["source"], t["status"], t["exit_price"], t["exit_date"],
                        t["actual_return_pct"], t["outcome"], t["resolution_date"],
                    ))
        finally:
            conn.close()

    def _build_result(self) -> SimulationResult:
        if not self._closed_trades:
            return SimulationResult()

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

        # Component correlation: avg score for wins vs losses
        for component in ("volume", "momentum", "technical", "pattern"):
            def _avg(group):
                vals = []
                for t in group:
                    try:
                        scores = json.loads(t["component_scores"]) if isinstance(t["component_scores"], str) else t["component_scores"]
                        vals.append(scores.get(component, 0))
                    except Exception:
                        pass
                return sum(vals) / len(vals) if vals else 0.0

            result.component_avgs[component] = {
                "wins": _avg(wins),
                "losses": _avg(losses),
            }

        return result
