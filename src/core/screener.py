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
from src.core.indicators.volatility import detect_consolidation_breakout
from src.core.scoring import (
    holding_tier,
    calculate_period_rsi,
    calculate_volume_spike_score,
    calculate_volume_accumulation_score,
    calculate_delivery_score,
    calculate_momentum_score,
    calculate_technical_score,
    calculate_pattern_score,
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
        # Store current market regime
        self.current_regime: dict = None
        # Mode-specific smart tiers (override class-level default)
        if mode == "swing":
            self._smart_tiers = [7, 10, 15]
        elif mode == "long":
            self._smart_tiers = [20, 25, 30]
        elif mode == "auto":
            self._smart_tiers = [1, 3, 5, 7, 10, 15, 20, 25, 30]
        else:  # btst (default)
            self._smart_tiers = [1, 3, 5]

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

        # Long/auto mode needs SMA200 — requires 1y of data (200+ candles)
        fetch_period = "1y" if self.mode in ("long", "auto") else "3mo"
        history = self.client.fetch_history(symbol, period=fetch_period)
        if history.empty:
            return None

        delivery_pct = self.delivery_fetcher.get_delivery_percent(symbol)
        earnings_date = self.client.fetch_earnings_date(symbol)

        if self.mode in ("long", "auto"):
            from src.analysis.fundamentals_fetcher import fetch_fundamentals
            fundamentals_result = fetch_fundamentals(symbol)
        else:
            from src.analysis.fundamentals_fetcher import load_from_cache_only
            fundamentals_result = load_from_cache_only(symbol)

        if exact_days:
            return self._generate_signal_from_df(stock, history, self.holding_days, delivery_pct, earnings_date, fundamentals_result)
        return self._best_tier_signal(stock, history, delivery_pct, earnings_date, self.holding_days, fundamentals_result)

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
            delivery_pct = self.delivery_fetcher.get_delivery_percent(symbol)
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

        if exact_days:
            return self._generate_signal_from_df(stock, df, holding_days, delivery_pct, earnings_date, fundamentals_result)

        return self._best_tier_signal(stock, df, delivery_pct, earnings_date, holding_days, fundamentals_result)

    def _best_tier_signal(
        self,
        stock: Stock,
        df: pd.DataFrame,
        delivery_pct: Optional[float],
        earnings_date,
        requested_days: int,
        fundamentals_result=None,
    ) -> BTSTSignal:
        """Score tier representatives, return the best viable signal.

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

        candidates = []
        for days in allowed_tiers:
            sig = self._generate_signal_from_df(
                stock, df, days, delivery_pct, earnings_date, fundamentals_result,
                precomputed_df=pre_df,
                precomputed_support=pre_support,
                precomputed_resistance=pre_resistance,
                precomputed_rsi=_tier_rsi[holding_tier(days)],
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
            return self._generate_signal_from_df(
                stock, df, clamped_days, delivery_pct, earnings_date, fundamentals_result,
                precomputed_df=pre_df,
                precomputed_support=pre_support,
                precomputed_resistance=pre_resistance,
                precomputed_rsi=_tier_rsi[holding_tier(clamped_days)],
            )

        def _score(item):
            sig, _ = item
            regime_name = regime
            tier = holding_tier(sig.holding_period_days)
            # Reconstruct effective threshold for this tier (mirrors _determine_signal_type)
            if tier == "short":
                bear_adj, sideways_adj = 10, 12
            elif tier == "medium":
                bear_adj, sideways_adj = 18, 8
            else:
                bear_adj, sideways_adj = config.REGIME_BEAR_ADJUSTMENT, config.REGIME_SIDEWAYS_ADJUSTMENT

            if regime_name in ["bear", "unknown"]:
                threshold = config.MIN_CONFIDENCE_THRESHOLD + bear_adj
            elif regime_name == "sideways":
                threshold = config.MIN_CONFIDENCE_THRESHOLD + sideways_adj
            else:  # bull
                _eff = self._effective_mode(sig.holding_period_days) if self.mode == "auto" else self.mode
                if _eff == "swing":
                    threshold = config.MIN_CONFIDENCE_SWING
                elif _eff == "long":
                    threshold = config.MIN_CONFIDENCE_LONG
                else:
                    threshold = config.MIN_CONFIDENCE_BULL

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
            rsi_period = 14
        elif tier == "medium":
            rsi_period = 21
        else:
            rsi_period = 28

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

        # --- Relative Strength vs Nifty ---
        rs_value = None
        rs_lookback = _RS_LOOKBACK.get(eff_mode, config.RS_LOOKBACK_SWING)
        regime = self.get_market_regime()
        nifty_history = regime.get("nifty_history")
        if nifty_history is not None and not nifty_history.empty and len(df) >= rs_lookback + 1:
            # Normalize both indexes to tz-naive before alignment
            df_idx = df.copy()
            if df_idx.index.tz is not None:
                df_idx.index = df_idx.index.tz_localize(None)
            # Align dates: only use trading days present in both series
            nifty_tail = nifty_history[nifty_history.index.isin(df_idx.index)].tail(rs_lookback + 1)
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

        # --- Delivery Z-Score (passive accumulation; bootstrap handled by analyze_stock) ---
        delivery_zscore = None
        clean_sym = stock.symbol.replace('.NS', '').replace('.BO', '')
        if delivery_pct is not None:
            try:
                from src.data.delivery_history import record_delivery, get_delivery_zscore
                record_delivery(clean_sym, delivery_pct)
                delivery_zscore = get_delivery_zscore(clean_sym)
            except Exception:
                pass

        avg_vol = df['Volume'].rolling(20).mean().iloc[-1]
        is_partial_candle = latest['Volume'] < avg_vol * 0.3 and len(df) > 1
        completed_row = df.iloc[-2] if is_partial_candle else latest
        completed_df = df.iloc[:-1] if is_partial_candle else df

        # Compute once — passed to scoring AND used for reasoning (avoids double call)
        is_cb, cb_compression_ratio = detect_consolidation_breakout(df)

        if eff_mode == "swing":
            from src.core.scoring_swing import (
                calculate_swing_volume_score,
                calculate_swing_momentum_score,
                calculate_swing_technical_score,
                calculate_swing_pattern_score,
            )
            volume_score, delivery_available, delivery_score = calculate_swing_volume_score(
                stock, completed_row, df, delivery_pct, delivery_zscore=delivery_zscore
            )
            if not delivery_available:
                clean = stock.symbol.replace('.NS', '').replace('.BO', '')
                if clean not in self.delivery_unavailable_symbols:
                    self.delivery_unavailable_symbols.add(clean)
            # Compute separately for reasoning line below (swing volume fn uses same internally)
            accumulation_score = calculate_volume_accumulation_score(df, tier)
            confidence += volume_score

            momentum_score = calculate_swing_momentum_score(stock, completed_row, df, rs_value=rs_value, consolidation_breakout=is_cb)
            confidence += momentum_score

            technical_score = calculate_swing_technical_score(completed_row, support, resistance, period_rsi, df=df)
            confidence += technical_score

            pattern_score, close_pos, detected_pattern = calculate_swing_pattern_score(
                stock, completed_row, support, resistance, df=completed_df
            )
            confidence += pattern_score
        elif eff_mode == "long":
            from src.core.scoring_long import (
                calculate_long_volume_score,
                calculate_long_momentum_score,
                calculate_long_technical_score,
                calculate_long_fundamentals_score,
            )
            delivery_available = delivery_pct is not None
            delivery_score = 0
            accumulation_score = 0   # included inside calculate_long_volume_score
            close_pos = 0.0
            detected_pattern = None

            if not delivery_available:
                clean = stock.symbol.replace('.NS', '').replace('.BO', '')
                if clean not in self.delivery_unavailable_symbols:
                    self.delivery_unavailable_symbols.add(clean)

            volume_score = calculate_long_volume_score(stock, completed_row, df)
            momentum_score = calculate_long_momentum_score(stock, completed_row, df, period_rsi, rs_value=rs_value)
            technical_score = calculate_long_technical_score(completed_row, df)
            fundamentals_score = calculate_long_fundamentals_score(fundamentals_result)
            pattern_score = 0   # replaced by fundamentals in long mode
            confidence += volume_score + momentum_score + technical_score + fundamentals_score
        else:
            # BTST mode: use standard scoring functions
            # 1. Volume Analysis (0-VOLUME_WEIGHT points, split: spike 15 + delivery 15)
            # Use last completed candle for volume and pattern scoring.
            # If the most recent candle has abnormally low volume (< 30% of 20-day avg)
            # it's likely a partial/intraday candle — fall back to the previous completed candle.
            volume_spike_score = calculate_volume_spike_score(stock, completed_row)
            delivery_score, delivery_available = calculate_delivery_score(delivery_pct, stock.symbol, delivery_zscore=delivery_zscore)

            # Track symbols where delivery % is unavailable for CLI warnings
            if not delivery_available:
                clean = stock.symbol.replace('.NS', '').replace('.BO', '')
                if clean not in self.delivery_unavailable_symbols:
                    self.delivery_unavailable_symbols.add(clean)

            accumulation_score = calculate_volume_accumulation_score(df, tier)
            volume_score = min(volume_spike_score + delivery_score + accumulation_score, config.VOLUME_WEIGHT)
            confidence += volume_score

            # 2. Price Momentum (0-MOMENTUM_WEIGHT points)
            futures_premium = self.futures_fetcher.get_futures_premium(stock.symbol)
            momentum_score = calculate_momentum_score(stock, completed_row, df, tier, rs_value=rs_value, futures_premium=futures_premium, consolidation_breakout=is_cb, rs_delta_1d=rs_delta_1d)
            confidence += momentum_score

            # 3. Technical Indicators (0-TECHNICAL_WEIGHT points)
            technical_score = calculate_technical_score(completed_row, support, resistance, tier, period_rsi, df=df, regime=regime.get("regime", "unknown"))
            confidence += technical_score

            # 4. Pattern/Setup Score (0-PATTERN_WEIGHT points)
            pattern_score, close_pos, detected_pattern = calculate_pattern_score(
                stock, completed_row, support, resistance, df=completed_df, tier=tier
            )
            confidence += pattern_score

        # Long mode uses wider SL caps — 2.5% is noise-level for 30d holds
        _sl_large = config.MAX_STOP_LOSS_LARGE_CAP_LONG if eff_mode == "long" else config.MAX_STOP_LOSS_LARGE_CAP
        _sl_midsmall = config.MAX_STOP_LOSS_MIDSMALL_CAP_LONG if eff_mode == "long" else config.MAX_STOP_LOSS_MIDSMALL_CAP

        risk_metrics = indicators.get_dynamic_target(
            historical_df=df,
            holding_days=holding_days,
            atr_period=14,
            multiplier_per_day=config.ATR_TARGET_MULTIPLIER,
            max_target_large_cap=config.MAX_TARGET_LARGE_CAP,
            max_target_midsmall_cap=config.MAX_TARGET_MIDSMALL_CAP,
            atr_stop_loss_multiplier=config.ATR_STOP_LOSS_MULTIPLIER,
            max_stop_loss_large_cap=_sl_large,
            max_stop_loss_midsmall_cap=_sl_midsmall,
            support_level=round(support, 2) if support else None,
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
        if is_cb:
            reasoning.append(f"Consolidation breakout: ATR compressed to {cb_compression_ratio:.0%} of 20d avg — quality squeeze breakout (+{config.CONSOLIDATION_BREAKOUT_BONUS}pts)")

        # Weak fundamentals gap-down risk filter (btst/swing only — long uses full scorer)
        if eff_mode in ("btst", "swing"):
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
        if risk_reward < config.MIN_RISK_REWARD:
            rr_penalty = min(round((config.MIN_RISK_REWARD - risk_reward) * 10), 15)
            if rr_penalty > 0:
                confidence -= rr_penalty
                reasoning.append(f"R:R {risk_reward:.2f} below {config.MIN_RISK_REWARD:.1f} — reduced confidence (-{rr_penalty}pts)")

        # Determine signal type from updated confidence
        signal_type = self._determine_signal_type(confidence, stock, tier=tier, delivery_available=delivery_available, mode=eff_mode, rs_value=rs_value)

        # Force HOLD if earnings fall inside the holding window (done after signal_type
        # so the reasoning line is already appended above)
        if (earnings_days_away is not None
                and 0 <= earnings_days_away <= min(holding_days, 7)
                and signal_type in ("BUY", "WATCH")):
            signal_type = "HOLD"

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

        if accumulation_score >= 6:
            reasoning.append(f"Volume accumulation: up-day volume outpacing down-day ({accumulation_score} pts)")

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
        )

    def _determine_signal_type(
        self,
        confidence: int,
        stock: Stock,
        tier: str = "short",
        delivery_available: bool = False,
        mode: str = None,
        rs_value: Optional[float] = None,
    ) -> str:
        """Determine signal type based on confidence, regime, holding tier, and data availability.

        Two normalizations applied:
        1. Tier-aware regime adjustment — short-term trades are less impacted by bear regime
           than long positional trades.
        2. Delivery normalization — when delivery % is unavailable (max score = 85, not 100),
           scale the threshold proportionally so stocks aren't unfairly penalised for missing data.
        """
        regime_name = self.get_market_regime().get("regime", "unknown")

        # Tier-aware regime adjustments
        if tier == "short":
            bear_adj, sideways_adj = 10, 12
        elif tier == "medium":
            bear_adj, sideways_adj = 18, 8
        else:  # long
            bear_adj, sideways_adj = config.REGIME_BEAR_ADJUSTMENT, config.REGIME_SIDEWAYS_ADJUSTMENT

        if regime_name in ["bear", "unknown"]:
            effective_threshold = config.MIN_CONFIDENCE_THRESHOLD + bear_adj
        elif regime_name == "sideways":
            effective_threshold = config.MIN_CONFIDENCE_THRESHOLD + sideways_adj
        else:  # bull
            _mode = mode or self.mode
            if _mode == "swing":
                effective_threshold = config.MIN_CONFIDENCE_SWING
            elif _mode == "long":
                effective_threshold = config.MIN_CONFIDENCE_LONG
            else:
                effective_threshold = config.MIN_CONFIDENCE_BULL

        # Delivery normalization: only in bull market, BTST mode only.
        # Swing/long scoring max=100 even without delivery — no adjustment needed.
        _mode = mode or self.mode
        if not delivery_available and regime_name == "bull" and _mode == "btst":
            max_achievable = 100 - config.VOLUME_WEIGHT // 2
            effective_threshold = int(effective_threshold * max_achievable / 100)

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
            elif regime_name == "bull" and rs_value < config.RS_BULL_DRAG_THRESHOLD:
                # Dragging stock in strong bull market — downgrade from BUY to WATCH
                if confidence >= effective_threshold:
                    return "WATCH"

        if confidence >= effective_threshold:
            return "BUY" if regime_name == "bull" else "WATCH"
        elif stock.change_percent < -2:
            return "AVOID"
        else:
            return "HOLD"

    def get_market_regime(self) -> dict:
        """Get current market regime with caching."""
        if self.current_regime is None:
            self.current_regime = self.regime_detector.get_regime()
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
        fetch_period = "1y" if self.mode in ("long", "auto") else "3mo"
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
            delivery = self.delivery_fetcher.get_delivery_percent(sym)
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

        # 5. Score each symbol sequentially (pure CPU, no IO)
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

            sig = self._best_tier_signal(stock, history, delivery_pct, earnings_date, self.holding_days, fundamentals_map.get(sym))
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
        fetch_period = "1y" if self.mode in ("long", "auto") else "3mo"
        history = self.client.fetch_history(symbol, period=fetch_period, force_fresh=force_fresh)

        if not stock or history.empty:
            return {"error": f"Could not fetch data for {symbol}"}

        df = indicators.calculate_all_indicators(history)
        support, resistance = indicators.calculate_swing_support_resistance(df)

        avg_volume = df['Volume'].mean()
        avg_close = df['Close'].mean()
        volatility = df['Close'].pct_change().std() * 100

        # Bootstrap delivery history on analyze (one-time per symbol per process)
        try:
            from src.data.delivery_history import (
                get_delivery_zscore, bootstrap_delivery_history, _bootstrap_attempted
            )
            clean = symbol.replace(".NS", "").replace(".BO", "")
            if clean not in _bootstrap_attempted and get_delivery_zscore(clean) is None:
                _bootstrap_attempted.add(clean)
                bootstrap_delivery_history(clean)
        except Exception:
            pass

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
