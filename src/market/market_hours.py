"""Market Hours Module - Handles NSE market status, trading hours, and holidays."""

import logging
from datetime import datetime, time
from typing import Optional

import pytz

# Configure logging
logger = logging.getLogger(__name__)

# NSE Timezone
IST = pytz.timezone('Asia/Kolkata')

# Trading Hours (IST)
PRE_MARKET_START = time(9, 0)
PRE_MARKET_END = time(9, 15)
NORMAL_MARKET_START = time(9, 15)
NORMAL_MARKET_END = time(15, 30)
POST_MARKET_START = time(15, 40)
POST_MARKET_END = time(16, 0)

# NSE Trading Holidays 2026
NSE_HOLIDAYS_2026 = {
    # Format: "MM-DD": "Holiday Name"
    "01-01": "New Year's Day",
    "01-26": "Republic Day",
    "02-26": "Mahashivratri",
    "03-14": "Holi",
    "03-31": "Id-Ul-Fitr (Ramadan Eid)",
    "04-10": "Good Friday",
    "04-14": "Ambedkar Jayanti",
    "04-18": "Ram Navami",
    "05-01": "Maharashtra Day / Labour Day",
    "06-27": "Bakri Id",
    "08-15": "Independence Day",
    "08-27": "Ganesh Chaturthi",
    "10-02": "Gandhi Jayanti",
    "10-21": "Diwali Laxmi Pujan",
    "10-22": "Diwali Balipratipada",
    "11-05": "Guru Nanak Jayanti",
    "12-25": "Christmas",
}

WEEKEND_DAYS = [5, 6]  # Saturday=5, Sunday=6


def get_current_ist_time() -> datetime:
    """
    Get current time in IST timezone.
    
    Returns:
        datetime: Current datetime in IST
    """
    return datetime.now(IST)


def is_weekend(dt: Optional[datetime] = None) -> bool:
    """
    Check if given date is a weekend.
    
    Args:
        dt: Datetime to check (defaults to current IST time)
        
    Returns:
        bool: True if weekend, False otherwise
    """
    if dt is None:
        dt = get_current_ist_time()
    
    return dt.weekday() in WEEKEND_DAYS


def is_trading_holiday(dt: Optional[datetime] = None) -> tuple[bool, Optional[str]]:
    """
    Check if given date is a NSE trading holiday.
    
    Args:
        dt: Datetime to check (defaults to current IST time)
        
    Returns:
        tuple: (is_holiday: bool, holiday_name: str or None)
    """
    if dt is None:
        dt = get_current_ist_time()
    
    date_key = dt.strftime("%m-%d")
    holiday_name = NSE_HOLIDAYS_2026.get(date_key)
    
    return (holiday_name is not None), holiday_name


def get_market_session(dt: Optional[datetime] = None) -> str:
    """
    Determine the current market session.
    
    Args:
        dt: Datetime to check (defaults to current IST time)
        
    Returns:
        str: One of 'pre_market', 'normal_market', 'post_market', 'closed'
    """
    if dt is None:
        dt = get_current_ist_time()
    
    current_time = dt.time()
    
    if PRE_MARKET_START <= current_time < PRE_MARKET_END:
        return "pre_market"
    elif NORMAL_MARKET_START <= current_time < NORMAL_MARKET_END:
        return "normal_market"
    elif POST_MARKET_START <= current_time < POST_MARKET_END:
        return "post_market"
    else:
        return "closed"


def is_market_open(dt: Optional[datetime] = None) -> dict:
    """
    Check if market is open and return detailed status.
    
    Args:
        dt: Datetime to check (defaults to current IST time)
        
    Returns:
        dict: Market status information
    """
    if dt is None:
        dt = get_current_ist_time()
    
    # Check weekend
    if is_weekend(dt):
        return {
            "is_open": False,
            "reason": "weekend",
            "session": "closed",
            "next_trading_day": get_next_trading_day(dt),
            "current_time_ist": dt.strftime("%Y-%m-%d %H:%M:%S %Z"),
        }
    
    # Check holiday
    is_holiday, holiday_name = is_trading_holiday(dt)
    if is_holiday:
        return {
            "is_open": False,
            "reason": "holiday",
            "holiday_name": holiday_name,
            "session": "closed",
            "next_trading_day": get_next_trading_day(dt),
            "current_time_ist": dt.strftime("%Y-%m-%d %H:%M:%S %Z"),
        }
    
    # Check trading hours
    session = get_market_session(dt)
    
    if session == "closed":
        return {
            "is_open": False,
            "reason": "after_hours",
            "session": "closed",
            "trading_hours": {
                "pre_market": "09:00 - 09:15 IST",
                "normal_market": "09:15 - 15:30 IST",
                "post_market": "15:40 - 16:00 IST",
            },
            "next_trading_day": get_next_trading_day(dt),
            "current_time_ist": dt.strftime("%Y-%m-%d %H:%M:%S %Z"),
        }
    
    return {
        "is_open": True,
        "session": session,
        "current_time_ist": dt.strftime("%Y-%m-%d %H:%M:%S %Z"),
    }


def get_next_trading_day(from_date: Optional[datetime] = None) -> str:
    """
    Get the next trading day from given date.
    
    Args:
        from_date: Starting date (defaults to current IST time)
        
    Returns:
        str: Next trading day in YYYY-MM-DD format
    """
    if from_date is None:
        from_date = get_current_ist_time()
    
    # Start from tomorrow
    next_day = from_date + __import__('datetime').timedelta(days=1)
    
    # Keep adding days until we find a trading day
    while True:
        if not is_weekend(next_day):
            is_hol, _ = is_trading_holiday(next_day)
            if not is_hol:
                return next_day.strftime("%Y-%m-%d")
        next_day += __import__('datetime').timedelta(days=1)


def get_trading_days_in_month(year: int, month: int) -> list[str]:
    """
    Get all trading days in a given month.
    
    Args:
        year: Year number
        month: Month number (1-12)
        
    Returns:
        list: List of trading days in YYYY-MM-DD format
    """
    import calendar
    
    trading_days = []
    
    # Get number of days in month
    _, num_days = calendar.monthrange(year, month)
    
    for day in range(1, num_days + 1):
        date = datetime(year, month, day, tzinfo=IST)
        
        if not is_weekend(date):
            is_hol, _ = is_trading_holiday(date)
            if not is_hol:
                trading_days.append(date.strftime("%Y-%m-%d"))
    
    return trading_days


def is_market_open_simple() -> bool:
    """
    Simple check if market is open (for quick boolean checks).
    
    Returns:
        bool: True if market is open, False otherwise
    """
    status = is_market_open()
    return status["is_open"]


def get_market_status_summary() -> str:
    """
    Get a human-readable market status summary.
    
    Returns:
        str: Market status as formatted string
    """
    status = is_market_open()
    dt = get_current_ist_time()
    
    lines = [
        "=" * 50,
        "NSE MARKET STATUS",
        "=" * 50,
        f"Current Time (IST): {dt.strftime('%Y-%m-%d %H:%M:%S')}",
        f"Market Status: {'OPEN ✅' if status['is_open'] else 'CLOSED ❌'}",
    ]
    
    if status['is_open']:
        session = status['session'].replace('_', ' ').title()
        lines.append(f"Session: {session}")
    else:
        lines.append(f"Reason: {status['reason'].replace('_', ' ').title()}")
        if 'holiday_name' in status:
            lines.append(f"Holiday: {status['holiday_name']}")
        lines.append(f"Next Trading Day: {status['next_trading_day']}")
    
    lines.append("=" * 50)
    
    return "\n".join(lines)