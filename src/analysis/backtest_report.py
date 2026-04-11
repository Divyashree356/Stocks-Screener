"""Backtest report generation module."""

from typing import Dict, List, Optional
from dataclasses import dataclass
from statistics import mean

from src.storage.database import DatabaseManager
from src.core.models import BacktestRun, BacktestSignal


@dataclass
class BreakdownStats:
    """Statistics for a breakdown group."""
    group_name: str
    total_signals: int
    win_rate: float
    avg_return_pct: float | None   # None when there are no winning signals in the group
    avg_loss_pct: float | None     # None when there are no losing signals in the group
    risk_reward_ratio: float
    avg_days: float = 0.0  # Average days to exit for exit timing breakdown


class BacktestReportGenerator:
    """Generate detailed reports from backtest results."""
    
    def __init__(self, db: DatabaseManager):
        self.db = db
    
    def generate_report(self, run_id: str) -> Dict:
        """Generate full report for one backtest run."""
        run = self.db.get_backtest_run(run_id)
        signals = self.db.get_backtest_signals(run_id)
        
        return {
            "run": run,
            "signals": signals,
            "summary": self._calculate_summary(signals),
            "by_holding_days": self.compare_holding_days(run_id),
            "by_confidence": self.get_by_confidence(run_id),
            "by_regime": self.get_by_regime(run_id),
            "by_market_cap": self.get_by_market_cap(run_id),
            "top_signals": self.get_top_signals(run_id, n=5)
        }
    
    def compare_holding_days(self, run_id: str) -> List[BreakdownStats]:
        """Breakdown statistics by holding period."""
        signals = self.db.get_backtest_signals(run_id)
        
        # Group by holding days
        groups = {}
        for s in signals:
            hd = s.holding_days
            if hd not in groups:
                groups[hd] = []
            groups[hd].append(s)
        
        # Calculate stats for each group
        results = []
        for hd in sorted(groups.keys()):
            stats = self._calculate_group_stats(str(hd), groups[hd])
            results.append(stats)
        
        return results
    
    def get_by_confidence(self, run_id: str) -> List[BreakdownStats]:
        """Breakdown statistics by confidence band."""
        signals = self.db.get_backtest_signals(run_id)
        
        # Define confidence bands
        bands = {
            "60-70": [],
            "70-80": [],
            "80-90": [],
            "90-100": []
        }
        
        for s in signals:
            score = s.confidence_score
            if 60 <= score < 70:
                bands["60-70"].append(s)
            elif 70 <= score < 80:
                bands["70-80"].append(s)
            elif 80 <= score < 90:
                bands["80-90"].append(s)
            elif score >= 90:
                bands["90-100"].append(s)
        
        results = []
        for band_name, band_signals in bands.items():
            if band_signals:  # Only include non-empty bands
                stats = self._calculate_group_stats(band_name, band_signals)
                results.append(stats)
        
        return results
    
    def get_by_regime(self, run_id: str) -> List[BreakdownStats]:
        """Breakdown statistics by market regime."""
        signals = self.db.get_backtest_signals(run_id)
        
        groups = {}
        for s in signals:
            regime = s.market_regime or "unknown"
            if regime not in groups:
                groups[regime] = []
            groups[regime].append(s)
        
        results = []
        for regime in sorted(groups.keys()):
            stats = self._calculate_group_stats(regime.capitalize(), groups[regime])
            results.append(stats)
        
        return results
    
    def get_by_market_cap(self, run_id: str) -> List[BreakdownStats]:
        """Breakdown statistics by market cap category."""
        signals = self.db.get_backtest_signals(run_id)
        
        groups = {}
        for s in signals:
            cap = s.market_cap_category or "unknown"
            if cap not in groups:
                groups[cap] = []
            groups[cap].append(s)
        
        # Define display order
        order = ["large_cap", "mid_cap", "small_cap", "unknown"]
        
        results = []
        for cap in order:
            if cap in groups:
                display_name = cap.replace("_", " ").title()
                stats = self._calculate_group_stats(display_name, groups[cap])
                results.append(stats)
        
        return results
    
    def get_by_exit_timing(self, run_id: str) -> List[BreakdownStats]:
        """Breakdown statistics by exit timing (Quick/Mid/Long)."""
        signals = self.db.get_backtest_signals(run_id)
        
        # Define exit timing buckets
        # Quick: 1-5 days, Mid: 6-15 days, Long: 16-30 days
        buckets = {
            "Quick (1-5 days)": [],
            "Mid (6-15 days)": [],
            "Long (16-30 days)": []
        }
        
        for s in signals:
            if s.days_to_exit is None:
                continue
            days = s.days_to_exit
            if 1 <= days <= 5:
                buckets["Quick (1-5 days)"].append(s)
            elif 6 <= days <= 15:
                buckets["Mid (6-15 days)"].append(s)
            elif 16 <= days <= 30:
                buckets["Long (16-30 days)"].append(s)
        
        results = []
        for bucket_name, bucket_signals in buckets.items():
            if bucket_signals:  # Only include non-empty buckets
                stats = self._calculate_group_stats(bucket_name, bucket_signals)
                results.append(stats)
        
        return results
    
    def get_top_signals(self, run_id: str, n: int = 5) -> Dict[str, List[BacktestSignal]]:
        """Get best and worst n signals by return."""
        signals = self.db.get_backtest_signals(run_id)
        
        # Filter resolved signals
        resolved = [s for s in signals if s.outcome and s.actual_return_pct is not None]
        
        # Sort by return
        sorted_signals = sorted(resolved, key=lambda x: x.actual_return_pct, reverse=True)
        
        return {
            "best": sorted_signals[:n],
            "worst": sorted_signals[-n:] if len(sorted_signals) >= n else sorted_signals
        }
    
    def _calculate_summary(self, signals: List[BacktestSignal]) -> Dict:
        """Calculate overall summary statistics."""
        if not signals:
            return {
                "total": 0,
                "win_rate": 0,
                "avg_return": 0,
                "avg_loss": 0,
                "risk_reward": 0
            }
        
        total = len(signals)
        wins = [s for s in signals if s.outcome == "win"]
        losses = [s for s in signals if s.outcome == "loss"]
        
        win_rate = len(wins) / total * 100 if total > 0 else 0

        avg_return = mean([s.actual_return_pct for s in wins if s.actual_return_pct is not None]) if wins else None

        losses_pct = [s.actual_return_pct for s in losses if s.actual_return_pct is not None]
        avg_loss = mean(losses_pct) if losses_pct else None

        risk_reward = abs(avg_return / avg_loss) if (avg_return is not None and avg_loss) else 0

        return {
            "total": total,
            "win_rate": win_rate,
            "avg_return": avg_return,
            "avg_loss": avg_loss,
            "risk_reward": risk_reward
        }
    
    def _calculate_group_stats(self, name: str, signals: List[BacktestSignal]) -> BreakdownStats:
        """Calculate statistics for a group of signals."""
        if not signals:
            return BreakdownStats(
                group_name=name,
                total_signals=0,
                win_rate=0,
                avg_return_pct=0,
                avg_loss_pct=0,
                risk_reward_ratio=0,
                avg_days=0.0
            )
        
        total = len(signals)
        wins = [s for s in signals if s.outcome == "win"]
        losses = [s for s in signals if s.outcome == "loss"]
        
        win_rate = len(wins) / total * 100

        avg_return = mean([s.actual_return_pct for s in wins if s.actual_return_pct is not None]) if wins else None

        losses_pct = [s.actual_return_pct for s in losses if s.actual_return_pct is not None]
        avg_loss = mean(losses_pct) if losses_pct else None

        risk_reward = abs(avg_return / avg_loss) if (avg_return is not None and avg_loss) else 0
        
        # Calculate average days to exit
        days_list = [s.days_to_exit for s in signals if s.days_to_exit is not None]
        avg_days = mean(days_list) if days_list else 0.0
        
        return BreakdownStats(
            group_name=name,
            total_signals=total,
            win_rate=win_rate,
            avg_return_pct=avg_return,
            avg_loss_pct=avg_loss,
            risk_reward_ratio=risk_reward,
            avg_days=avg_days
        )