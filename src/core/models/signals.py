"""Signal-related data models - BTSTSignal, SignalRecord, BacktestSignal, BacktestRun."""

from datetime import date, datetime
from typing import Dict, List, Optional
from pydantic import BaseModel, Field


class BTSTSignal(BaseModel):
    """Trading signal model with variable holding period."""

    symbol: str = Field(..., description="Stock symbol")
    signal_type: str = Field(..., description="Signal type: BUY, SELL, HOLD")
    confidence: int = Field(..., ge=0, le=100, description="Confidence score 0-100")

    # Signal component scores (upper bounds vary by mode — le=100 covers all modes)
    volume_score: int = Field(default=0, ge=0, le=100)
    momentum_score: int = Field(default=0, ge=0, le=100)
    technical_score: int = Field(default=0, ge=0, le=100)
    pattern_score: int = Field(default=0, ge=0, le=100)
    fundamentals_score: Optional[int] = Field(default=None, ge=0, le=100)

    # Reasoning
    reasoning: List[str] = Field(default_factory=list, description="Why this signal")

    # Risk metrics
    current_price: float = Field(..., description="Current market price")
    suggested_entry: Optional[float] = Field(None, description="Suggested entry price")
    suggested_stop_loss: Optional[float] = Field(None, description="Suggested stop loss")
    suggested_target: Optional[float] = Field(None, description="Suggested target price")
    risk_reward_ratio: Optional[float] = Field(None, description="Risk/Reward ratio")

    # Technical indicators
    rsi: Optional[float] = Field(None, description="RSI value")
    macd: Optional[float] = Field(None, description="MACD value")

    # Holding period
    holding_period_days: int = Field(default=1, description="Expected holding period in days")
    expected_exit_date: Optional[datetime] = Field(None, description="Suggested exit date")

    # Volume sub-component scores (for accuracy tracker correlation)
    volume_spike_score: int = Field(default=0, ge=0, le=100)
    volume_accum_score: int = Field(default=0, ge=0, le=100)

    # Delivery % data
    delivery_percent: Optional[float] = Field(None, description="Raw delivery % value")
    delivery_score: int = Field(default=0, ge=0, le=17, description="Delivery % score (0 to VOLUME_WEIGHT//2 pts)")
    delivery_available: bool = Field(default=False, description="Whether delivery data was fetched successfully")

    # Close position in day's range
    close_position: Optional[float] = Field(None, description="Where price closed in day's range (0.0=low, 1.0=high)")

    # Market cap classification
    market_cap_category: str = Field(default="large_cap", description="large_cap, mid_cap, or small_cap")

    # Smart-days: optimal holding period detected by algo (may differ from holding_period_days)
    suggested_holding_days: Optional[int] = Field(None, description="Algo-recommended holding period (smart-days mode)")

    # Relative Strength vs Nifty
    rs_value: Optional[float] = Field(None, description="RS outperformance vs Nifty (%): stock_return - nifty_return")
    rs_lookback_days: Optional[int] = Field(None, description="Lookback window used for RS calculation")

    # Delivery z-score (Phase 6)
    delivery_zscore: Optional[float] = Field(None, description="Z-score of delivery % vs per-stock 60d rolling baseline")

    # Futures premium — BTST only (Phase 9)
    futures_premium: Optional[float] = Field(None, description="Front-month futures premium over spot (%), BTST mode only")

    # Market regime at signal time
    market_regime: Optional[Dict] = Field(default=None, description="Market regime dict with regime, confidence_adjustment, etc.")

    # Earnings proximity (enriches LLM payload)
    earnings_days_away: Optional[int] = Field(None, description="Days until next earnings (negative = past)")

    # Market structure context (enriches LLM payload)
    support_level: Optional[float] = Field(None, description="Key support level")
    resistance_level: Optional[float] = Field(None, description="Key resistance level")
    adx: Optional[float] = Field(None, description="ADX trend strength (14-period)")
    week_52_high: Optional[float] = Field(None, description="52-week high")
    week_52_low: Optional[float] = Field(None, description="52-week low")
    sector: Optional[str] = Field(None, description="Stock sector")
    atr_value: Optional[float] = Field(None, description="ATR in rupees (14-period)")

    # Scan mode that generated this signal
    mode: str = Field(default="btst", description="btst, swing, long, or auto")

    # Timestamp
    timestamp: datetime = Field(default_factory=datetime.now)

    def __str__(self) -> str:
        return f"{self.symbol}: {self.signal_type} ({self.confidence}/100)"

    @property
    def is_strong_signal(self) -> bool:
        """Check if signal confidence is above threshold."""
        from config import MIN_CONFIDENCE_THRESHOLD
        return self.confidence >= MIN_CONFIDENCE_THRESHOLD


class SignalRecord(BaseModel):
    """Record of a BTST signal for accuracy tracking."""

    id: str = Field(..., description="Unique identifier (UUID)")
    symbol: str = Field(..., description="Stock symbol")
    signal_date: date = Field(..., description="Date signal was generated")
    entry_price: float = Field(..., description="Entry price")
    target_price: float = Field(..., description="Target price")
    stop_loss: float = Field(..., description="Stop loss price")
    holding_days: int = Field(..., description="Expected holding period")
    confidence_score: int = Field(..., description="Overall confidence (0-100)")
    component_scores: Dict[str, int] = Field(default_factory=dict, description="volume/momentum/technical/pattern scores")

    # Delivery % tracking
    delivery_percent: Optional[float] = Field(None, description="Raw delivery % at signal time")
    delivery_available: bool = Field(default=False, description="Whether delivery data was available")

    # Market regime at signal time
    market_regime: Optional[str] = Field(None, description="bull, sideways, bear, or unknown")

    # Source: 'live' (real trade logged via position-add) or 'simulation' (paper trader replay)
    source: str = Field(default="live", description="live or simulation")

    # Scan mode that generated this signal
    mode: Optional[str] = Field(default=None, description="btst, swing, long, or auto")

    # Fundamentals score at signal time (0-5 scale)
    fundamentals_score: Optional[int] = Field(None, ge=0, le=5)

    # Outcome tracking
    status: str = Field(default="pending", description="pending, hit_target, hit_stoploss, expired")
    exit_price: Optional[float] = Field(None, description="Actual exit price")
    exit_date: Optional[date] = Field(None, description="Actual exit date")
    actual_return_pct: Optional[float] = Field(None, description="Actual return percentage")
    outcome: Optional[str] = Field(None, description="win, loss, breakeven")
    resolution_date: Optional[date] = Field(None, description="Date signal was resolved")

    @property
    def is_resolved(self) -> bool:
        """Check if signal has been resolved."""
        return self.status != "pending"

    @property
    def days_elapsed(self) -> int:
        """Calculate days since signal was generated."""
        return (date.today() - self.signal_date).days

    @property
    def days_remaining(self) -> int:
        """Calculate days remaining in holding period."""
        remaining = self.holding_days - self.days_elapsed
        return max(0, remaining)

    def update_outcome(self, exit_price: float, exit_date: date, status: str) -> None:
        """Record resolved outcome. Caller is responsible for determining exit_price/date/status from OHLC."""
        self.status = status
        self.exit_price = exit_price
        self.exit_date = exit_date
        self.resolution_date = date.today()
        self.actual_return_pct = ((exit_price - self.entry_price) / self.entry_price) * 100

        if status == "hit_target":
            self.outcome = "win"
        elif status == "hit_stoploss":
            self.outcome = "loss" if self.actual_return_pct < 0 else "breakeven"
        else:  # expired
            if self.actual_return_pct > 0.5:
                self.outcome = "win"
            elif self.actual_return_pct < -0.5:
                self.outcome = "loss"
            else:
                self.outcome = "breakeven"


class BacktestSignal(BaseModel):
    """Backtest signal record for historical analysis."""

    id: str = Field(..., description="UUID")
    run_id: str = Field(..., description="Reference to backtest run")
    symbol: str = Field(..., description="Stock symbol")
    signal_date: date = Field(..., description="Date signal was generated")
    holding_days: int = Field(..., description="Expected holding period")
    confidence_score: int = Field(..., description="Overall confidence (0-100)")
    volume_score: int = Field(..., description="Volume component score")
    technical_score: int = Field(..., description="Technical component score")
    momentum_score: int = Field(..., description="Momentum component score")
    pattern_score: int = Field(..., description="Pattern component score")
    market_regime: str = Field(..., description="Market regime at signal time")
    market_cap_category: str = Field(..., description="large_cap, mid_cap, or small_cap")
    entry_price: float = Field(..., description="Entry price")
    target_price: float = Field(..., description="Target price")
    stop_loss: float = Field(..., description="Stop loss price")
    exit_price: Optional[float] = Field(None, description="Actual exit price")
    exit_date: Optional[date] = Field(None, description="Actual exit date")
    actual_return_pct: Optional[float] = Field(None, description="Actual return percentage")
    outcome: Optional[str] = Field(None, description="win, loss, or expired")
    days_to_exit: Optional[int] = Field(None, description="Days taken to exit")
    adx_at_signal: Optional[float] = Field(None, description="ADX at signal time (14-period)")
    atr_pct_at_signal: Optional[float] = Field(None, description="ATR as % of entry price at signal time")

    def __str__(self) -> str:
        return f"{self.symbol}: {self.outcome} ({self.actual_return_pct:+.2f}%)"


class BacktestRun(BaseModel):
    """Backtest run record."""

    id: str = Field(..., description="UUID")
    run_date: datetime = Field(..., description="When backtest was run")
    index_name: str = Field(..., description="Index that was backtested")
    period: str = Field(..., description="Historical period used")
    holding_days: str = Field(..., description="Comma-separated holding periods, e.g. '1,3,5'")
    min_confidence: int = Field(..., description="Minimum confidence threshold used")
    total_signals: int = Field(default=0, description="Total signals generated")
    win_rate: float = Field(default=0.0, description="Percentage of winning trades")
    avg_return_pct: Optional[float] = Field(default=None, description="Average return across all trades")
    avg_loss_pct: Optional[float] = Field(default=None, description="Average loss on losing trades")
    risk_reward_ratio: Optional[float] = Field(default=None, description="Risk/Reward ratio")
    best_holding_days: Optional[int] = Field(None, description="Optimal holding period found")
    notes: Optional[str] = Field(None, description="Additional notes")

    # Variable exit timing stats
    avg_days_to_exit_wins: float = Field(default=0.0, description="Average days to exit for wins")
    avg_days_to_exit_losses: float = Field(default=0.0, description="Average days to exit for losses")
    early_exits: int = Field(default=0, description="Count of exits within < 10 days")
    full_runs: int = Field(default=0, description="Count of exits >= 25 days (near max hold)")

    # Benchmark comparison
    nifty_return_pct: Optional[float] = Field(default=None, description="Nifty % return over backtest period")
    alpha_pct: Optional[float] = Field(default=None, description="Mean trade return minus Nifty equivalent hold (per-trade excess return)")
    sharpe_ratio: Optional[float] = Field(default=None, description="Annualized Sharpe ratio of trade returns")

    def __str__(self) -> str:
        return f"Backtest {self.id[:8]}: {self.index_name} ({self.period}) - Win Rate: {self.win_rate:.1f}%"