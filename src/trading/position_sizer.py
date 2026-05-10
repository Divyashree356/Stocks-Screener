"""Capital-aware position sizing engine for BTST Stock Screener."""

import logging
from typing import List, Optional, Tuple

from src.core.models import PositionSizing
import config

logger = logging.getLogger(__name__)


class PositionSizer:
    """Risk-based position sizing with pyramid support.
    
    Calculates how many shares to buy based on:
    - Total trading capital
    - Risk per trade (default 1% of capital)
    - Signal confidence (higher confidence = larger position)
    - Market cap category (affects stop loss caps)
    - Hard position caps (max % per trade, max total deployed)
    """
    
    def __init__(
        self,
        total_capital: float,
        risk_per_trade_pct: float = 1.0
    ):
        """Initialize position sizer.
        
        Args:
            total_capital: Total trading capital in INR
            risk_per_trade_pct: Max % of capital to risk per trade (default 1%)
        """
        self.total_capital = total_capital
        self.risk_per_trade_pct = risk_per_trade_pct
    
    def calculate_position(
        self,
        symbol: str,
        entry_price: float,
        stop_loss_pct: float,
        confidence: int,
        market_cap_category: str = "large_cap",
        vix_multiplier: float = 1.0,
    ) -> PositionSizing:
        """Calculate position size for a trade.
        
        Uses risk-based sizing: position size = (max risk amount / stop loss %) × confidence multiplier
        Then applies hard caps based on config.
        
        Args:
            symbol: Stock symbol
            entry_price: Entry price per share
            stop_loss_pct: Stop loss percentage (e.g., 1.5 for 1.5%)
            confidence: Signal confidence score (0-100)
            market_cap_category: "large_cap", "mid_cap", or "small_cap"
        
        Returns:
            PositionSizing with all calculated values
        """
        # Step 1: Confidence multiplier
        if confidence >= 80:
            multiplier = 1.0
        elif confidence >= 70:
            multiplier = 0.75
        else:
            multiplier = 0.50
        
        # Step 2: Risk-based size
        # max_risk_amount = how much ₹ we're willing to lose on this trade
        max_risk_amount = self.total_capital * (self.risk_per_trade_pct / 100)
        # risk_based_size = position value where SL hit = max_risk_amount
        if stop_loss_pct > 0:
            risk_based_size = (max_risk_amount / (stop_loss_pct / 100)) * multiplier
        else:
            risk_based_size = max_risk_amount * multiplier
        
        # Step 3: Hard caps (VIX multiplier applied before cap)
        max_position = self.total_capital * (config.MAX_CAPITAL_PER_TRADE_PCT / 100)
        min_position = config.MIN_POSITION_VALUE
        final_position = max(min(risk_based_size * vix_multiplier, max_position), min_position)
        
        # Step 4: Shares + actual value
        shares = int(final_position / entry_price)
        if shares == 0:
            shares = 1
        actual_value = shares * entry_price
        
        # Step 5: Derived prices
        hard_stop_price = entry_price * (1 - stop_loss_pct / 100)
        max_loss = (entry_price - hard_stop_price) * shares
        first_target = entry_price * 1.04    # +4%
        second_target = entry_price * 1.08   # +8%
        
        logger.debug(
            f"{symbol}: confidence={confidence}, multiplier={multiplier}, "
            f"risk_based=₹{risk_based_size:,.0f}, final=₹{actual_value:,.0f}, "
            f"shares={shares}, SL=₹{hard_stop_price:.2f}, max_loss=₹{max_loss:,.0f}"
        )
        
        return PositionSizing(
            symbol=symbol,
            entry_price=entry_price,
            position_value=actual_value,
            shares=shares,
            hard_stop_price=round(hard_stop_price, 2),
            hard_stop_pct=stop_loss_pct,
            max_loss_amount=round(max_loss, 2),
            confidence_multiplier=multiplier,
            capital_deployed_pct=(actual_value / self.total_capital) * 100,
            breakeven_price=entry_price,
            first_target_price=round(first_target, 2),
            second_target_price=round(second_target, 2)
        )
    
    def can_open_position(
        self,
        open_positions: List[PositionSizing],
        confidence: int
    ) -> Tuple[bool, str]:
        """Check if a new position can be opened.
        
        Validates against:
        1. Minimum confidence threshold
        2. Maximum capital deployed limit
        3. Maximum number of open positions
        
        Args:
            open_positions: List of currently open positions
            confidence: Signal confidence score
        
        Returns:
            Tuple of (can_open: bool, reason: str)
        """
        # Rule 1: Confidence minimum
        if confidence < config.MIN_CONFIDENCE_THRESHOLD:
            return False, f"Confidence {confidence} below minimum {config.MIN_CONFIDENCE_THRESHOLD}"
        
        # Rule 2: Max capital deployed
        total_deployed = sum(p.position_value for p in open_positions)
        deployed_pct = (total_deployed / self.total_capital) * 100
        if deployed_pct >= config.MAX_CAPITAL_DEPLOYED_PCT:
            return False, (
                f"Capital limit reached ({deployed_pct:.1f}% deployed, "
                f"max {config.MAX_CAPITAL_DEPLOYED_PCT}%)"
            )
        
        # Rule 3: Max positions
        if len(open_positions) >= config.MAX_OPEN_POSITIONS:
            return False, f"Maximum {config.MAX_OPEN_POSITIONS} open positions reached"
        
        return True, "OK"
    
    def calculate_pyramid(
        self,
        original_position: PositionSizing,
        current_price: float,
        open_positions: List[PositionSizing]
    ) -> Optional[PositionSizing]:
        """Calculate pyramid (add-on) position for a winning trade.
        
        Only triggers when the original position is up by PYRAMID_TRIGGER_PCT (default 4%).
        Pyramid size = PYRAMID_SIZE_PCT (default 50%) of original position.
        Stop loss for pyramid is set at original entry (breakeven — risk-free add).
        
        Args:
            original_position: The original position to pyramid on
            current_price: Current market price
            open_positions: All currently open positions
        
        Returns:
            PositionSizing for pyramid, or None if not eligible
        """
        entry_price = original_position.entry_price
        gain_pct = (current_price - entry_price) / entry_price * 100
        
        # Only pyramid at +4% gain (use small tolerance for floating point)
        if gain_pct < config.PYRAMID_TRIGGER_PCT - 0.01:
            return None
        
        # Already pyramided once — don't add again
        if getattr(original_position, "pyramid_triggered", False) or getattr(original_position, "pyramid_level", 0) >= 1:
            return None
        
        # Pyramid size = 50% of original
        pyramid_value = original_position.position_value * (config.PYRAMID_SIZE_PCT / 100)
        
        # Hard cap: total in this stock never exceeds 25% of capital
        total_in_stock = original_position.position_value + pyramid_value
        if total_in_stock > self.total_capital * (config.PYRAMID_MAX_POSITION_PCT / 100):
            pyramid_value = (
                self.total_capital * config.PYRAMID_MAX_POSITION_PCT / 100
            ) - original_position.position_value
            if pyramid_value <= 0:
                return None
        
        # Check overall capital limits
        total_deployed = sum(p.position_value for p in open_positions)
        if (total_deployed + pyramid_value) > self.total_capital * (config.MAX_CAPITAL_DEPLOYED_PCT / 100):
            return None
        
        pyramid_shares = int(pyramid_value / current_price)
        if pyramid_shares == 0:
            return None
        
        actual_pyramid_value = pyramid_shares * current_price
        
        logger.debug(
            f"{original_position.symbol}: PYRAMID at ₹{current_price:.2f} "
            f"(+{gain_pct:.1f}%), {pyramid_shares} shares, "
            f"₹{actual_pyramid_value:,.0f}"
        )
        
        return PositionSizing(
            symbol=original_position.symbol,
            entry_price=current_price,
            position_value=actual_pyramid_value,
            shares=pyramid_shares,
            hard_stop_price=entry_price,        # SL at original entry (breakeven)
            hard_stop_pct=gain_pct,
            max_loss_amount=0.0,                # Risk-free — SL at breakeven
            confidence_multiplier=original_position.confidence_multiplier,
            is_pyramid=True,
            pyramid_level=1,
            capital_deployed_pct=(actual_pyramid_value / self.total_capital) * 100,
            breakeven_price=entry_price,
            first_target_price=round(current_price * 1.04, 2),
            second_target_price=round(current_price * 1.08, 2)
        )