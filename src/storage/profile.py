"""User profile management for BTST Stock Screener."""

import json
import logging
import os
from pathlib import Path
from typing import Any, List, Optional
from datetime import datetime

logger = logging.getLogger(__name__)


class UserProfile:
    """Manage user profile settings."""
    
    # Absolute path relative to project root
    PROFILE_PATH = Path(os.path.join(
        os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
        "data", "profile.json"
    ))
    
    def __init__(self):
        self._profile = None
    
    def load(self) -> dict:
        """Load profile from JSON file."""
        if self._profile is not None:
            return self._profile
        
        logger.debug(f"Loading profile from: {self.PROFILE_PATH}")
        
        if not self.PROFILE_PATH.exists():
            logger.debug(f"Profile not found, creating default at: {self.PROFILE_PATH}")
            self._create_default_profile()
        
        try:
            with open(self.PROFILE_PATH, "r") as f:
                self._profile = json.load(f)
            logger.debug(f"Profile loaded successfully")
            return self._profile
        except (json.JSONDecodeError, IOError) as e:
            logger.warning(f"Failed to load profile: {e}, creating default")
            self._create_default_profile()
            return self._profile
    
    def save(self, profile: Optional[dict] = None) -> None:
        """Save profile to JSON file."""
        if profile is not None:
            self._profile = profile
        
        if self._profile is None:
            self._create_default_profile()
        
        # Ensure parent directory exists using absolute path
        self.PROFILE_PATH.parent.mkdir(parents=True, exist_ok=True)
        with open(self.PROFILE_PATH, "w") as f:
            json.dump(self._profile, f, indent=2)
        logger.debug(f"Profile saved to: {self.PROFILE_PATH}")
    
    def _create_default_profile(self) -> None:
        """Create default profile."""
        self._profile = {
            "capital": None,
            "risk_per_trade_pct": 1.0,
            "default_index": "nifty50",
            "default_indices": ["nifty50", "niftybank", "niftyit"],
            "default_holding_days": 30,
            "paper_trading_mode": True,
            "setup_date": None,
            "name": None
        }
    
    def get_capital(self) -> Optional[float]:
        """Get capital from profile."""
        profile = self.load()
        capital = profile.get("capital")
        logger.debug(f"Profile capital loaded: {capital} from {self.PROFILE_PATH}")
        return capital
    
    def set_capital(self, amount: float) -> None:
        """Set capital in profile."""
        profile = self.load()
        profile["capital"] = amount
        profile["setup_date"] = datetime.now().isoformat()
        self.save(profile)
    
    def is_setup(self) -> bool:
        """Check if profile is set up (capital is set)."""
        return self.get_capital() is not None
    
    def get(self, key: str, default: Any = None) -> Any:
        """Get any profile value."""
        profile = self.load()
        return profile.get(key, default)
    
    def set(self, key: str, value: Any) -> None:
        """Set any profile value."""
        profile = self.load()
        profile[key] = value
        self.save(profile)
    
    def get_all(self) -> dict:
        """Get entire profile as dict."""
        return self.load()
    
    def format_capital(self) -> str:
        """Format capital for display."""
        capital = self.get_capital()
        if capital is None:
            return "Not set"
        if capital >= 10000000:
            return f"₹{capital / 10000000:.2f} Cr"
        elif capital >= 100000:
            return f"₹{capital / 100000:.2f}L"
        else:
            return f"₹{capital:,.0f}"
    
    def get_default_indices(self) -> List[str]:
        """Get default indices for opportunities scanner."""
        return self.get("default_indices", ["nifty50", "niftybank", "niftyit"])


def get_effective_capital(capital_flag: Optional[float]) -> Optional[float]:
    """Get capital from flag or profile."""
    if capital_flag is not None:
        return capital_flag
    return UserProfile().get_capital()


def get_lookback_days() -> int:
    """Portfolio lookback cutoff = profile default_holding_days × 2. Falls back to config."""
    import config
    holding_days = UserProfile().get("default_holding_days")
    if holding_days:
        return holding_days * 2
    return config.PORTFOLIO_LOOKBACK_DAYS
