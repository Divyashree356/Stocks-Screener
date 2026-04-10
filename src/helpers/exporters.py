"""Export utilities for signals."""

import json
from datetime import datetime
from typing import List

import pandas as pd

from src.core.models.signals import BTSTSignal


def export_signals_to_csv(signals: List[BTSTSignal], filepath: str) -> None:
    """Export signals to CSV file."""
    if not signals:
        print("No signals to export")
        return

    data = []
    for signal in signals:
        data.append({
            "symbol": signal.symbol,
            "signal_type": signal.signal_type,
            "confidence": signal.confidence,
            "current_price": signal.current_price,
            "suggested_entry": signal.suggested_entry,
            "suggested_stop_loss": signal.suggested_stop_loss,
            "suggested_target": signal.suggested_target,
            "risk_reward_ratio": signal.risk_reward_ratio,
            "rsi": signal.rsi,
            "volume_score": signal.volume_score,
            "momentum_score": signal.momentum_score,
            "technical_score": signal.technical_score,
            "pattern_score": signal.pattern_score,
            "timestamp": signal.timestamp,
        })

    df = pd.DataFrame(data)
    df.to_csv(filepath, index=False)
    print(f"Exported {len(signals)} signals to {filepath}")


def export_signals_to_json(signals: List[BTSTSignal], filepath: str) -> None:
    """Export signals to JSON file."""
    if not signals:
        print("No signals to export")
        return

    data = {
        "timestamp": datetime.now().isoformat(),
        "count": len(signals),
        "signals": [signal.model_dump() for signal in signals],
    }

    with open(filepath, "w") as f:
        json.dump(data, f, indent=2, default=str)

    print(f"Exported {len(signals)} signals to {filepath}")