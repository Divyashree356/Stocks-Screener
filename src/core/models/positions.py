"""Position-related data models - Position, Portfolio, PositionSizing, RecoveryAssessment."""

from datetime import date, datetime
from typing import Dict, List, Optional
from pydantic import BaseModel, Field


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
    sector: Optional[str] = Field(None, description="Sector (from broker CSV or yfinance)")

    # Dynamic fields (updated daily)
    current_price: float = Field(default=0.0, description="Latest market price")
    current_pnl_pct: float = Field(default=0.0, description="Current P&L %")
    peak_return_pct: float = Field(default=0.0, description="Highest unrealised return % seen during hold")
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

    # Signal component scores at entry (stored when position is opened via screener)
    volume_score: Optional[int] = Field(None, description="Volume component score at entry (0-35)")
    momentum_score: Optional[int] = Field(None, description="Momentum component score at entry (0-25)")
    technical_score: Optional[int] = Field(None, description="Technical component score at entry (0-28)")
    pattern_score: Optional[int] = Field(None, description="Pattern component score at entry (0-12)")

    # Averaging history
    avg_count: int = Field(default=0, description="Number of times averaged")
    avg_history: List[Dict] = Field(default_factory=list, description="List of {date, price, shares}")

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


class RecoveryAssessment(BaseModel):
    """Position recovery assessment result."""

    symbol: str = Field(..., description="Stock symbol")
    current_loss_pct: float = Field(..., description="Current unrealised loss %")
    bear_type: str = Field(..., description="sustained, correction, news_driven, mild_dip — context only")
    recovery_score: int = Field(..., ge=0, le=100, description="Recovery likelihood 0-100")
    recommendation: str = Field(..., description="HOLD, AVERAGE, WAIT, or EXIT")
    action_reason: str = Field(..., description="Plain English explanation")
    hard_exit_price: float = Field(..., description="Exit everything if price breaks this")
    average_price: Optional[float] = Field(None, description="Suggested averaging price if AVERAGE")
    days_remaining: int = Field(..., description="Days left in holding window")
    score_breakdown: Dict[str, int] = Field(default_factory=dict, description="Per-factor scores for transparency")
    fundamentals_score: Optional[int] = Field(None, description="Fundamentals quality 0-5")
    fundamentals_detail: str = Field(default="", description="PE✓ D/E✓ etc.")
    benchmark_name: str = Field(default="Nifty 50", description="Benchmark used for RS comparison")

    def __str__(self) -> str:
        return f"{self.symbol}: {self.recommendation} (score {self.recovery_score}/100, loss {self.current_loss_pct:+.2f}%)"