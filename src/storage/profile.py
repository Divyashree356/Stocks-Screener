"""User profile management for BTST Stock Screener."""

import json
import logging
import os
from pathlib import Path
from typing import Any, List, Optional
from datetime import datetime

logger = logging.getLogger(__name__)

_JSON_PATH = Path(os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "data", "profile.json",
))


class UserProfile:
    """Manage user profile settings — stored in btst.db profile table."""

    def __init__(self):
        self._profile = None

    def load(self) -> dict:
        if self._profile is not None:
            return self._profile
        from src.storage.database import get_db
        conn = get_db()
        try:
            rows = conn.execute("SELECT key, value FROM profile").fetchall()
            if not rows:
                migrated = self._migrate_from_json()
                if migrated:
                    return self._profile
                self._create_default_profile()
                return self._profile
            self._profile = {r["key"]: json.loads(r["value"]) for r in rows}
            return self._profile
        except Exception as e:
            logger.warning(f"Failed to load profile: {e}, creating default")
            self._create_default_profile()
            return self._profile
        finally:
            conn.close()

    def _migrate_from_json(self) -> bool:
        """One-time migration from data/profile.json to DB. Returns True if data imported."""
        if not _JSON_PATH.exists():
            return False
        try:
            with open(_JSON_PATH) as f:
                data = json.load(f)
            if not isinstance(data, dict) or not data:
                return False
            self._profile = data
            self.save()
            logger.info("Migrated profile.json → btst.db")
            _JSON_PATH.rename(_JSON_PATH.with_suffix(".json.migrated"))
            return True
        except Exception as e:
            logger.warning(f"profile.json migration failed: {e}")
            return False

    def save(self, profile: Optional[dict] = None) -> None:
        if profile is not None:
            self._profile = profile
        if self._profile is None:
            self._create_default_profile()
        from src.storage.database import get_db
        conn = get_db()
        try:
            with conn:
                conn.execute("DELETE FROM profile")
                for k, v in self._profile.items():
                    conn.execute(
                        "INSERT INTO profile (key, value) VALUES (?, ?)",
                        (k, json.dumps(v)),
                    )
        except Exception as e:
            logger.warning(f"Failed to save profile: {e}")
        finally:
            conn.close()
    
    def _create_default_profile(self) -> None:
        """Create default profile."""
        self._profile = {
            "capital": None,
            "risk_per_trade_pct": 1.0,
            "default_index": "nifty100",
            "default_indices": ["nifty100", "niftybank", "niftyit", "niftynext50", "niftymidcap150"],
            "default_holding_days": 30,
            "default_scan_mode": "swing",
            "paper_trading_mode": True,
            "setup_date": None,
            "name": None
        }
    
    def get_capital(self) -> Optional[float]:
        """Get capital from profile."""
        profile = self.load()
        capital = profile.get("capital")
        logger.debug(f"Profile capital loaded: {capital}")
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
        return self.get("default_indices", ["nifty100", "niftybank", "niftyit", "niftynext50", "niftymidcap150"])

    def get_default_scan_mode(self) -> str:
        """Get default scan mode (btst/swing/long/auto)."""
        mode = self.get("default_scan_mode", "swing")
        return mode if mode in ("btst", "swing", "long", "auto") else "swing"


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
