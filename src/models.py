"""Data models for the BTST Stock Screener."""

from datetime import date, datetime
from typing import Dict, List, Optional
from pydantic import BaseModel, Field


class Stock(BaseModel):
    """Stock data model."""
    
    symbol: str = Field(..., description="Stock symbol with exchange suffix")
    company_name: str = Field(..., description="Company name")
    exchange: str = Field(default="NSE", description="Exchange (NSE/BSE)")
    
    # Price data
    current_price: float = Field(..., description="Current market price")
    previous_close: float = Field(..., description="Previous day's close")
    open_price: float = Field(..., description="Day's opening price")
    day_high: float = Field(..., description="Day's high price")
    day_low: float = Field(..., description="Day's low price")
    
    # Change metrics
    change: float = Field(..., description="Absolute price change")
    change_percent: float = Field(..., description="Percentage price change")
    
    # Volume data
    volume: int = Field(..., description="Current day's volume")
    avg_volume_20d: Optional[int] = Field(None, description="20-day average volume")
    volume_spike: Optional[float] = Field(None, description="Volume ratio to average")
    
    # Fundamentals
    market_cap: Optional[float] = Field(None, description="Market capitalization")
    pe_ratio: Optional[float] = Field(None, description="Price-to-earnings ratio")
    sector: Optional[str] = Field(None, description="Industry sector")
    industry: Optional[str] = Field(None, description="Industry classification")
    
    # Timestamp
    timestamp: datetime = Field(default_factory=datetime.now)
    
    @property
    def is_gain(self) -> bool:
        """Check if stock is gaining."""
        return self.change > 0
    
    def __str__(self) -> str:
        return f"{self.symbol}: ₹{self.current_price:.2f} ({self.change_percent:+.2f}%)"


class BTSTSignal(BaseModel):
    """Trading signal model with variable holding period."""
    
    symbol: str = Field(..., description="Stock symbol")
    signal_type: str = Field(..., description="Signal type: BUY, SELL, HOLD")
    confidence: int = Field(..., ge=0, le=100, description="Confidence score 0-100")
    
    # Signal component scores (volume 30, technical 25, momentum 25, pattern 20)
    volume_score: int = Field(default=0, ge=0, le=30)
    momentum_score: int = Field(default=0, ge=0, le=25)
    technical_score: int = Field(default=0, ge=0, le=25)
    pattern_score: int = Field(default=0, ge=0, le=20)
    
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
    
    # Delivery % data
    delivery_percent: Optional[float] = Field(None, description="Raw delivery % value")
    delivery_score: int = Field(default=0, ge=0, le=15, description="Delivery % score (0-15 pts)")
    delivery_available: bool = Field(default=False, description="Whether delivery data was fetched successfully")
    
    # Close position in day's range
    close_position: Optional[float] = Field(None, description="Where price closed in day's range (0.0=low, 1.0=high)")
    
    # Market cap classification
    market_cap_category: str = Field(default="large_cap", description="large_cap, mid_cap, or small_cap")
    
    # Market regime at signal time
    market_regime: Optional[Dict] = Field(default=None, description="Market regime dict with regime, confidence_adjustment, etc.")
    
    # Timestamp
    timestamp: datetime = Field(default_factory=datetime.now)
    
    def __str__(self) -> str:
        return f"{self.symbol}: {self.signal_type} ({self.confidence}/100)"
    
    @property
    def is_strong_signal(self) -> bool:
        """Check if signal confidence is above threshold."""
        from config import MIN_CONFIDENCE_THRESHOLD
        return self.confidence >= MIN_CONFIDENCE_THRESHOLD


class Position(BaseModel):
    """Tracked portfolio position with daily exit recommendations."""
    
    id: str = Field(..., description="UUID")
    symbol: str = Field(..., description="Stock symbol with .NS suffix")
    entry_price: float = Field(..., description="Entry price")
    entry_date: date = Field(..., description="Date position was opened")
    shares: int = Field(..., description="Number of shares")
    position_value: float = Field(..., description="entry_price × shares")
    hard_stop_price: float = Field(..., description="Original SL (1.5-2.5% below entry)")
    first_target_price: float = Field(..., description="Entry + 4%")
    second_target_price: float = Field(..., description="Entry + 8%")
    confidence_score: int = Field(default=75, description="Signal confidence at entry")
    market_cap_category: str = Field(default="large_cap", description="large_cap, mid_cap, small_cap")
    regime_at_entry: str = Field(default="unknown", description="Market regime at entry")
    
    # Dynamic fields (updated daily)
    current_price: float = Field(default=0.0, description="Latest market price")
    current_pnl_pct: float = Field(default=0.0, description="Current P&L %")
    current_pnl_amount: float = Field(default=0.0, description="Current P&L in ₹")
    days_held: int = Field(default=0, description="Days since entry")
    days_remaining: int = Field(default=30, description="Days left in 30-day window")
    trailing_stop_price: float = Field(default=0.0, description="Current trailing stop")
    trailing_stop_active: bool = Field(default=False, description="Whether trailing stop is active")
    sl_at_breakeven: bool = Field(default=False, description="Whether SL moved to breakeven")
    pyramid_triggered: bool = Field(default=False, description="Whether +4% pyramid was triggered")
    pyramid_date: Optional[date] = Field(None, description="Date pyramid was triggered")
    
    # Status
    status: str = Field(default="open", description="open or closed")
    exit_price: Optional[float] = Field(None, description="Exit price")
    exit_date: Optional[date] = Field(None, description="Exit date")
    exit_reason: Optional[str] = Field(None, description="target, trailing_stop, hard_stop, time, manual")
    final_pnl_pct: Optional[float] = Field(None, description="Final P&L % at close")
    
    # Daily recommendation
    action: str = Field(default="HOLD", description="HOLD, ADD, AVERAGE, EXIT, WATCH")
    action_reason: str = Field(default="", description="Plain English explanation")
    
    @property
    def is_open(self) -> bool:
        """Check if position is still open."""
        return self.status == "open"
    
    @property
    def investment(self) -> float:
        """Calculate total investment."""
        return self.entry_price * self.shares


class Portfolio(BaseModel):
    """Portfolio model."""
    
    positions: List[Position] = Field(default_factory=list)
    
    @property
    def open_positions(self) -> List[Position]:
        """Get all open positions."""
        return [p for p in self.positions if p.is_open]
    
    @property
    def closed_positions(self) -> List[Position]:
        """Get all closed positions."""
        return [p for p in self.positions if not p.is_open]
    
    @property
    def total_invested(self) -> float:
        """Calculate total invested amount."""
        return sum(p.investment for p in self.open_positions)
    
    def add_position(self, position: Position) -> None:
        """Add a new position."""
        self.positions.append(position)
    
    def close_position(self, symbol: str, exit_price: float) -> Optional[Position]:
        """Close a position."""
        for p in self.positions:
            if p.symbol == symbol and p.is_open:
                p.exit_price = exit_price
                p.exit_date = datetime.now()
                return p
        return None
    
    def get_position(self, symbol: str) -> Optional[Position]:
        """Get position by symbol."""
        for p in self.positions:
            if p.symbol == symbol and p.is_open:
                return p
        return None


class StockList(BaseModel):
    """List of stocks."""
    
    stocks: List[Stock] = Field(default_factory=list)
    timestamp: datetime = Field(default_factory=datetime.now)
    
    def __len__(self) -> int:
        return len(self.stocks)
    
    def __iter__(self):
        return iter(self.stocks)
    
    def filter_by_confidence(self, min_confidence: int) -> List[Stock]:
        """Filter stocks by confidence."""
        return [s for s in self.stocks if hasattr(s, 'confidence') and s.confidence >= min_confidence]
    
    def to_dataframe(self):
        """Convert to pandas DataFrame."""
        import pandas as pd
        return pd.DataFrame([s.model_dump() for s in self.stocks])


class SearchResult(BaseModel):
    """Stock search result."""
    
    symbol: str
    name: str
    exchange: str
    sector: Optional[str] = None
    industry: Optional[str] = None
    match_score: float = Field(default=0.0, description="Search match score")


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
    
    # Outcome tracking
    status: str = Field(default="pending", description="pending, hit_target, hit_stoploss, expired")
    exit_price: Optional[float] = Field(None, description="Actual exit price")
    exit_date: Optional[date] = Field(None, description="Actual exit date")
    actual_return_pct: Optional[float] = Field(None, description="Actual return percentage")
    outcome: Optional[str] = Field(None, description="win, loss, breakeven")
    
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
    
    def update_outcome(self, current_price: float) -> None:
        """Update signal outcome based on current price."""
        # Check if target hit
        if current_price >= self.target_price:
            self.status = "hit_target"
            self.exit_price = current_price
            self.exit_date = date.today()
            self.actual_return_pct = ((current_price - self.entry_price) / self.entry_price) * 100
            self.outcome = "win" if self.actual_return_pct > 0 else "breakeven"
        # Check if stop loss hit
        elif current_price <= self.stop_loss:
            self.status = "hit_stoploss"
            self.exit_price = current_price
            self.exit_date = date.today()
            self.actual_return_pct = ((current_price - self.entry_price) / self.entry_price) * 100
            self.outcome = "loss" if self.actual_return_pct < 0 else "breakeven"
        # Check if expired (holding period exceeded)
        elif self.days_elapsed >= self.holding_days:
            self.status = "expired"
            self.exit_price = current_price
            self.exit_date = date.today()
            self.actual_return_pct = ((current_price - self.entry_price) / self.entry_price) * 100
            if self.actual_return_pct > 0.5:
                self.outcome = "win"
            elif self.actual_return_pct < -0.5:
                self.outcome = "loss"
            else:
                self.outcome = "breakeven"


class PositionSizing(BaseModel):
    """Position sizing calculation result."""
    
    symbol: str = Field(..., description="Stock symbol")
    entry_price: float = Field(..., description="Entry price")
    position_value: float = Field(..., description="Total ₹ to invest")
    shares: int = Field(..., description="Number of shares to buy")
    hard_stop_price: float = Field(..., description="Stop loss price")
    hard_stop_pct: float = Field(..., description="Stop loss %")
    max_loss_amount: float = Field(..., description="Max ₹ loss if SL hit")
    confidence_multiplier: float = Field(..., description="0.5, 0.75, or 1.0")
    is_pyramid: bool = Field(default=False, description="True if this is an add-on")
    pyramid_level: int = Field(default=0, description="1 = first add, 2 = second")
    capital_deployed_pct: float = Field(..., description="% of total capital used")
    breakeven_price: float = Field(..., description="Price needed to breakeven")
    first_target_price: float = Field(..., description="Entry + 4% (pyramid trigger)")
    second_target_price: float = Field(..., description="Entry + 8% (trail trigger)")
    
    def __str__(self) -> str:
        return f"{self.symbol}: {self.shares} shares @ ₹{self.entry_price:.2f} = ₹{self.position_value:,.0f}"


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
    
    def __str__(self) -> str:
        return f"{self.symbol}: {self.outcome} ({self.actual_return_pct:+.2f}%)"


class RecoveryAssessment(BaseModel):
    """Position recovery assessment result."""
    
    symbol: str = Field(..., description="Stock symbol")
    current_loss_pct: float = Field(..., description="Current unrealised loss %")
    bear_type: str = Field(..., description="sustained, correction, news_driven, mild_dip")
    recovery_score: int = Field(..., ge=0, le=100, description="Recovery likelihood 0-100")
    recommendation: str = Field(..., description="HOLD, AVERAGE, or EXIT")
    action_reason: str = Field(..., description="Plain English explanation")
    hard_exit_price: float = Field(..., description="Exit everything if price breaks this")
    average_price: Optional[float] = Field(None, description="Suggested averaging price if AVERAGE")
    days_remaining: int = Field(..., description="Days left in holding window")
    score_breakdown: Dict[str, int] = Field(default_factory=dict, description="Per-factor scores for transparency")
    
    def __str__(self) -> str:
        return f"{self.symbol}: {self.recommendation} (score {self.recovery_score}/100, loss {self.current_loss_pct:+.2f}%)"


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
    avg_return_pct: float = Field(default=0.0, description="Average return across all trades")
    avg_loss_pct: float = Field(default=0.0, description="Average loss on losing trades")
    risk_reward_ratio: float = Field(default=0.0, description="Risk/Reward ratio")
    best_holding_days: Optional[int] = Field(None, description="Optimal holding period found")
    notes: Optional[str] = Field(None, description="Additional notes")
    
    # New fields for variable exit timing stats
    avg_days_to_exit_wins: float = Field(default=0.0, description="Average days to exit for wins")
    avg_days_to_exit_losses: float = Field(default=0.0, description="Average days to exit for losses")
    early_exits: int = Field(default=0, description="Count of exits within < 10 days")
    full_runs: int = Field(default=0, description="Count of exits >= 25 days (near max hold)")
    
    def __str__(self) -> str:
        return f"Backtest {self.id[:8]}: {self.index_name} ({self.period}) - Win Rate: {self.win_rate:.1f}%"
