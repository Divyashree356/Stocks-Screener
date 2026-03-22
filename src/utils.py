"""Utility functions for the BTST Stock Screener."""

import os
import json
from typing import List, Dict, Optional
from datetime import datetime
import pandas as pd

from src.models import Stock, BTSTSignal, Position, Portfolio
import config


def load_watchlist(filepath: Optional[str] = None) -> List[str]:
    """Load stock symbols from watchlist file."""
    if filepath is None:
        filepath = config.WATCHLIST_FILE
    
    if not os.path.exists(filepath):
        return []
    
    symbols = []
    with open(filepath, 'r') as f:
        for line in f:
            line = line.strip()
            # Skip empty lines and comments
            if line and not line.startswith('#'):
                symbols.append(line)
    
    return symbols


def save_watchlist(symbols: List[str], filepath: Optional[str] = None) -> None:
    """Save stock symbols to watchlist file."""
    if filepath is None:
        filepath = config.WATCHLIST_FILE
    
    # Ensure directory exists
    os.makedirs(os.path.dirname(filepath), exist_ok=True)
    
    with open(filepath, 'w') as f:
        f.write('# BTST Watchlist\n')
        f.write(f'# Last updated: {datetime.now().strftime("%Y-%m-%d %H:%M:%S")}\n')
        f.write('# Add one symbol per line (e.g., RELIANCE.NS)\n\n')
        for symbol in sorted(set(symbols)):
            f.write(f'{symbol}\n')


def add_to_watchlist(symbol: str, filepath: Optional[str] = None) -> bool:
    """Add a symbol to watchlist."""
    symbols = load_watchlist(filepath)
    symbol = symbol.upper().strip()
    
    if symbol not in symbols:
        symbols.append(symbol)
        save_watchlist(symbols, filepath)
        return True
    return False


def remove_from_watchlist(symbol: str, filepath: Optional[str] = None) -> bool:
    """Remove a symbol from watchlist."""
    symbols = load_watchlist(filepath)
    symbol = symbol.upper().strip()
    
    if symbol in symbols:
        symbols.remove(symbol)
        save_watchlist(symbols, filepath)
        return True
    return False


def load_portfolio(filepath: Optional[str] = None) -> Portfolio:
    """Load portfolio from file."""
    if filepath is None:
        filepath = config.POSITIONS_FILE
    
    if not os.path.exists(filepath):
        return Portfolio()
    
    try:
        with open(filepath, 'r') as f:
            data = json.load(f)
            return Portfolio.model_validate(data)
    except Exception as e:
        print(f"Error loading portfolio: {e}")
        return Portfolio()


def save_portfolio(portfolio: Portfolio, filepath: Optional[str] = None) -> None:
    """Save portfolio to file."""
    if filepath is None:
        filepath = config.POSITIONS_FILE
    
    # Ensure directory exists
    os.makedirs(os.path.dirname(filepath), exist_ok=True)
    
    try:
        with open(filepath, 'w') as f:
            json.dump(portfolio.model_dump(), f, indent=2, default=str)
    except Exception as e:
        print(f"Error saving portfolio: {e}")


def format_currency(value: float, currency: str = '₹') -> str:
    """Format value as currency."""
    if value is None:
        return f'{currency}--'
    
    if abs(value) >= 10000000:  # Crores
        return f'{currency}{value/10000000:.2f} Cr'
    elif abs(value) >= 100000:  # Lakhs
        return f'{currency}{value/100000:.2f} L'
    else:
        return f'{currency}{value:,.2f}'


def format_number(value: float) -> str:
    """Format large numbers."""
    if value is None:
        return '--'
    
    if abs(value) >= 10000000:  # Crores
        return f'{value/10000000:.2f} Cr'
    elif abs(value) >= 100000:  # Lakhs
        return f'{value/100000:.2f} L'
    elif abs(value) >= 1000:
        return f'{value/1000:.1f} K'
    else:
        return f'{value:,.0f}'


def format_percentage(value: float, include_sign: bool = True) -> str:
    """Format percentage value."""
    if value is None:
        return '--'
    
    sign = '+' if include_sign and value > 0 else ''
    return f'{sign}{value:.2f}%'


def export_signals_to_csv(signals: List[BTSTSignal], filepath: str) -> None:
    """Export signals to CSV file."""
    if not signals:
        print("No signals to export")
        return
    
    data = []
    for signal in signals:
        data.append({
            'symbol': signal.symbol,
            'signal_type': signal.signal_type,
            'confidence': signal.confidence,
            'current_price': signal.current_price,
            'suggested_entry': signal.suggested_entry,
            'suggested_stop_loss': signal.suggested_stop_loss,
            'suggested_target': signal.suggested_target,
            'risk_reward_ratio': signal.risk_reward_ratio,
            'rsi': signal.rsi,
            'volume_score': signal.volume_score,
            'momentum_score': signal.momentum_score,
            'technical_score': signal.technical_score,
            'pattern_score': signal.pattern_score,
            'timestamp': signal.timestamp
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
        'timestamp': datetime.now().isoformat(),
        'count': len(signals),
        'signals': [signal.model_dump() for signal in signals]
    }
    
    with open(filepath, 'w') as f:
        json.dump(data, f, indent=2, default=str)
    
    print(f"Exported {len(signals)} signals to {filepath}")


def get_signal_emoji(signal_type: str) -> str:
    """Get emoji for signal type."""
    emojis = {
        'BUY': '🟢',
        'SELL': '🔴',
        'HOLD': '🟡',
        'AVOID': '⚠️'
    }
    return emojis.get(signal_type, '⚪')


def get_trend_emoji(change_percent: float) -> str:
    """Get emoji for trend."""
    if change_percent > 2:
        return '🚀'
    elif change_percent > 0:
        return '📈'
    elif change_percent > -2:
        return '📉'
    else:
        return '💥'


def print_banner():
    """Print application banner."""
    banner = """
╔═══════════════════════════════════════════════════════════╗
║           BTST STOCK SCREENER v2.4.0                      ║
║                                                           ║
║   NSE Swing & Opportunity Scanner (3-30 Day Holds)        ║
║   Data: Yahoo Finance (15-20 min delayed)                 ║
╚═══════════════════════════════════════════════════════════╝
    """
    print(banner)


def validate_symbol(symbol: str) -> str:
    """Validate and format stock symbol."""
    symbol = symbol.upper().strip()
    
    # Add .NS suffix if no exchange specified
    if not symbol.endswith(('.NS', '.BO')):
        symbol = f'{symbol}.NS'
    
    return symbol


def parse_symbol_list(symbols_str: str) -> List[str]:
    """Parse comma-separated symbol string."""
    symbols = []
    for symbol in symbols_str.split(','):
        symbol = symbol.strip()
        if symbol:
            symbols.append(validate_symbol(symbol))
    return symbols


def calculate_portfolio_metrics(portfolio: Portfolio) -> Dict:
    """Calculate portfolio metrics."""
    open_positions = portfolio.open_positions
    closed_positions = portfolio.closed_positions
    
    total_invested = sum(p.investment for p in open_positions)
    
    # Calculate realized P&L
    realized_pnl = sum(
        (p.exit_price - p.entry_price) * p.quantity 
        for p in closed_positions if p.exit_price
    )
    
    return {
        'total_positions': len(portfolio.positions),
        'open_positions': len(open_positions),
        'closed_positions': len(closed_positions),
        'total_invested': total_invested,
        'realized_pnl': realized_pnl
    }