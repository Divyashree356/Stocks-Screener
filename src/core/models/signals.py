"""Signal-related data models - BTSTSignal, SignalRecord."""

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

    # Dual-bar scoring (P0-5, see docs/flow-changelog.md). During market hours the
    # score comes from the last FINISHED daily bar; today's live bar only feeds entry,
    # warnings, and the FORMING flag.
    scored_bar_date: Optional[str] = Field(None, description="Date (YYYY-MM-DD) of the daily bar the score was computed on")
    forming: bool = Field(default=False, description="True when only today's live (unfinished) bar passes BUY — confirm after close")
    forming_confidence: Optional[int] = Field(None, description="Confidence on today's live bar (set when a forming bar exists)")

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

    # Scoring version that generated this signal (for clean version-filtered analysis)
    scoring_version: Optional[int] = Field(default=None, description="config.SCORING_VERSION at signal time")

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