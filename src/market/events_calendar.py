"""Market Events Calendar for Indian stock markets."""

from datetime import date, timedelta
from typing import List, Dict
import calendar


class EventsCalendar:
    """Market events calendar with recurring and fixed events."""
    
    # RBI MPC Meeting dates for 2026 (first day of each meeting)
    # Source: RBI announces MPC schedule in advance
    RBI_POLICY_DATES_2026 = [
        date(2026, 2, 5),   # February MPC
        date(2026, 4, 9),   # April MPC
        date(2026, 6, 4),   # June MPC
        date(2026, 8, 6),   # August MPC
        date(2026, 10, 8),  # October MPC
        date(2026, 12, 3),  # December MPC
    ]
    
    # US Fed FOMC Meeting dates for 2026 (first day of each meeting)
    # Source: Federal Reserve announces schedule in advance
    US_FED_DATES_2026 = [
        date(2026, 1, 27),  # January FOMC
        date(2026, 3, 17),  # March FOMC
        date(2026, 4, 28),  # April FOMC
        date(2026, 6, 16),  # June FOMC
        date(2026, 7, 28),  # July FOMC
        date(2026, 9, 22),  # September FOMC
        date(2026, 11, 3),  # November FOMC
        date(2026, 12, 15), # December FOMC
    ]
    
    def __init__(self):
        self.today = date.today()
    
    def get_upcoming_events(self, days_ahead: int = 3) -> List[Dict]:
        """
        Get list of events within the next days_ahead days.
        
        Returns list of dicts with keys: date, event, impact, days_away, warning
        """
        events = []
        end_date = self.today + timedelta(days=days_ahead)
        
        # Check all event sources
        all_events = (
            self._get_fo_expiry_events(end_date) +
            self._get_budget_day_events(end_date) +
            self._get_rbi_policy_events(end_date) +
            self._get_us_fed_events(end_date)
        )
        
        # Filter to upcoming events and add warning details
        for event_date, event_name in all_events:
            if self.today <= event_date <= end_date:
                days_away = (event_date - self.today).days
                impact, warning = self._get_warning_details(event_name, days_away)
                
                events.append({
                    "date": event_date,
                    "event": event_name,
                    "impact": impact,
                    "days_away": days_away,
                    "warning": warning,
                })
        
        # Sort by date
        events.sort(key=lambda x: x["date"])
        return events
    
    def get_all_events(self, days_ahead: int = 30) -> List[Dict]:
        """Get all events for a longer period (for standalone display)."""
        events = []
        end_date = self.today + timedelta(days=days_ahead)
        
        all_events = (
            self._get_fo_expiry_events(end_date) +
            self._get_budget_day_events(end_date) +
            self._get_rbi_policy_events(end_date) +
            self._get_us_fed_events(end_date)
        )
        
        for event_date, event_name in all_events:
            if event_date >= self.today:
                days_away = (event_date - self.today).days
                impact, _ = self._get_warning_details(event_name, min(days_away, 3))
                
                events.append({
                    "date": event_date,
                    "event": event_name,
                    "impact": impact,
                    "days_away": days_away,
                })
        
        events.sort(key=lambda x: x["date"])
        return events
    
    def _get_fo_expiry_events(self, end_date: date) -> List[tuple]:
        """Generate F&O expiry dates (last Thursday of every month)."""
        events = []
        current = self.today.replace(day=1)
        
        while current <= end_date:
            # Find last Thursday of the month
            last_day = calendar.monthrange(current.year, current.month)[1]
            last_date = current.replace(day=last_day)
            
            # Adjust to last Thursday
            while last_date.weekday() != 3:  # Thursday = 3
                last_date -= timedelta(days=1)
            
            if last_date >= self.today:
                events.append((last_date, "F&O Expiry"))
            
            # Move to next month
            if current.month == 12:
                current = current.replace(year=current.year + 1, month=1)
            else:
                current = current.replace(month=current.month + 1)
        
        return events
    
    def _get_budget_day_events(self, end_date: date) -> List[tuple]:
        """Generate Union Budget dates (February 1, or next Monday if weekend)."""
        events = []
        
        # Check current year and next year
        for year in {self.today.year, self.today.year + 1}:
            budget_date = date(year, 2, 1)
            
            # If weekend, move to next Monday
            if budget_date.weekday() == 5:  # Saturday
                budget_date += timedelta(days=2)
            elif budget_date.weekday() == 6:  # Sunday
                budget_date += timedelta(days=1)
            
            if self.today <= budget_date <= end_date:
                events.append((budget_date, "Union Budget"))
        
        return events
    
    def _get_rbi_policy_events(self, end_date: date) -> List[tuple]:
        """Get RBI MPC meeting dates."""
        events = []
        
        for policy_date in self.RBI_POLICY_DATES_2026:
            if self.today <= policy_date <= end_date:
                events.append((policy_date, "RBI Policy Decision"))
        
        return events
    
    def _get_us_fed_events(self, end_date: date) -> List[tuple]:
        """Get US Fed FOMC meeting dates."""
        events = []
        
        for fed_date in self.US_FED_DATES_2026:
            if self.today <= fed_date <= end_date:
                events.append((fed_date, "US Fed Meeting"))
        
        return events
    
    def _get_warning_details(self, event_name: str, days_away: int) -> tuple:
        """
        Get impact level and warning message based on event proximity.
        
        Returns: (impact: str, warning: str)
        """
        if days_away == 0:
            return (
                "high",
                f"🔴 {event_name} TODAY — signals unreliable, trade with caution"
            )
        elif days_away == 1:
            return (
                "high",
                f"🟡 {event_name} TOMORROW — elevated volatility expected"
            )
        elif days_away == 2:
            return (
                "medium",
                f"🟡 {event_name} in 2 days — pre-event positioning likely"
            )
        elif days_away >= 3:
            return (
                "medium",
                f"ℹ {event_name} in {days_away} days — monitor closely"
            )
        
        return ("low", f"{event_name} in {days_away} days")