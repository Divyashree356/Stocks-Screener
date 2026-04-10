"""Market-related data models - Stock, StockList, SearchResult."""

from datetime import datetime
from typing import List, Optional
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
        return [
            s
            for s in self.stocks
            if hasattr(s, "confidence") and s.confidence >= min_confidence
        ]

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