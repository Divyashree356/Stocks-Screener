#!/usr/bin/env python3
"""BTST Stock Screener - Entry Point"""

import sys
from src.cli import main
from src.storage.database import DatabaseManager
from src.storage.profile import UserProfile
from rich.console import Console

console = Console()


def check_setup_hint():
    """Show setup hint if profile not configured."""
    try:
        profile = UserProfile()
        if not profile.is_setup():
            # Don't show for help command
            if len(sys.argv) > 1 and sys.argv[1] in ['--help', '-h', 'help']:
                return
            if len(sys.argv) > 1 and sys.argv[1] == 'setup':
                return
            
            console.print("\n[yellow]💡 First time? Run setup to configure your capital:[/yellow]")
            console.print("   python main.py setup\n")
    except Exception:
        pass  # Don't block app startup


if __name__ == "__main__":
    # Initialize database on app startup
    db = DatabaseManager()
    db.initialize()
    
    # Check if setup is needed
    check_setup_hint()
    
    main()
