"""Profile commands: setup, profile."""

from datetime import date
from datetime import datetime as dt_module

import click
from rich.table import Table
from rich import box

from src.storage.profile import UserProfile
from src import helpers as utilsa
from ._group import cli, console


@cli.command()
@click.option("--capital", "-C", type=float, default=None,
    help="Total paper trading capital in INR")
@click.option("--name", "-n", type=str, default=None,
    help="Your name (optional, for dashboard greeting)")
@click.option("--index", "-i", type=str, default="nifty50",
    help="Default index to scan (default: nifty50)")
@click.option("--holding-days", "-d", type=int, default=30,
    help="Default holding period in days (default: 30)")
@click.option("--risk", "-r", type=float, default=1.0,
    help="Risk per trade as % of capital (default: 1.0)")
@click.option("--mode", "-m", type=click.Choice(["btst", "swing", "long", "auto"]), default=None,
    help="Default scan mode (default: btst)")
def setup(capital, name, index, holding_days, risk, mode):
    """One-time setup — store your capital and preferences.

    Interactive setup flow. Run without options for guided setup.

    Examples:
      python main.py setup                    # Interactive setup
      python main.py setup -C 1000000         # Set capital only
      python main.py setup -C 500000 -n John  # Set capital and name
      python main.py setup --mode swing       # Set default scan mode
    """
    import logging
    logger = logging.getLogger(__name__)

    utils.print_banner()

    # Load existing profile
    profile_obj = UserProfile()
    profile = profile_obj.load()

    # Capital
    if capital is None:
        capital = click.prompt("Enter your paper trading capital (₹)", type=float)
    profile["capital"] = capital

    # Name
    if name is None:
        name = click.prompt("Your name (optional, press Enter to skip)",
                           default="", show_default=False)
    if name:
        profile["name"] = name

    # Default indices selection
    console.print("\nDefault indices to scan for opportunities:")
    console.print("[dim]Available: nifty50, niftybank, niftyit, niftymidcap150, nifty100, etc.[/dim]")
    indices_input = click.prompt(
        "Indices (comma-separated)",
        default="nifty50,niftybank,niftyit"
    )
    profile["default_indices"] = [i.strip() for i in indices_input.split(",")]

    # Save all settings explicitly
    profile["default_index"] = index
    profile["default_holding_days"] = holding_days
    profile["risk_per_trade_pct"] = risk
    profile["paper_trading_mode"] = True
    profile["setup_date"] = str(date.today())
    if mode is not None:
        profile["default_scan_mode"] = mode
    elif "default_scan_mode" not in profile:
        profile["default_scan_mode"] = "swing"

    # Save profile
    profile_obj.save(profile)
    logger.info(f"Profile saved with capital: {profile.get('capital')}")

    # Verify save worked
    saved = UserProfile().load()
    if saved.get("capital") != capital:
        console.print("[red]❌ Error saving profile — check file permissions[/red]")
        return

    effective_mode = profile["default_scan_mode"]

    # Display confirmation
    separator = "━" * 41
    console.print(f"\n[dim]{separator}[/dim]")
    console.print("[bold green]✅ Setup Complete![/bold green]")
    console.print(f"[dim]{separator}[/dim]")
    console.print(f"Capital:        ₹{capital:,.0f}")
    console.print(f"Risk per trade: {risk:.1f}% (max loss ₹{capital * risk / 100:,.0f} per trade)")
    console.print(f"Default index:  {index.upper()}")
    console.print(f"Holding period: {holding_days} days")
    console.print(f"Default mode:   {effective_mode}")
    console.print(f"Mode:           📄 Paper Trading")
    console.print(f"\nYou can now run:")
    console.print(f"  [green]python main.py scan[/green]           (no --capital needed)")
    console.print(f"  [green]python main.py positions[/green]      (no --capital needed)")
    console.print(f"  [green]python main.py portfolio[/green]      (capital-aware summary)")
    console.print(f"\nTo update settings anytime: [dim]python main.py setup[/dim]")
    console.print(f"[dim]{separator}[/dim]")


@cli.command()
def profile():
    """View current profile settings."""
    profile = UserProfile()
    data = profile.get_all()
    
    utils.print_banner()
    
    separator = "━" * 41
    console.print(f"\n[dim]{separator}[/dim]")
    console.print("[bold]👤 User Profile[/bold]")
    console.print(f"[dim]{separator}[/dim]")
    
    table = Table(box=box.ROUNDED, show_header=False)
    table.add_column("Setting", style="cyan")
    table.add_column("Value", style="green")
    
    table.add_row("Name", data.get("name") or "[dim]Not set[/dim]")
    table.add_row("Capital", profile.format_capital())
    table.add_row("Risk per trade", f"{data.get('risk_per_trade_pct', 1.0):.1f}%")
    default_indices = data.get("default_indices") or [data.get("default_index", "nifty50")]
    table.add_row("Default indices", ", ".join(i.upper() for i in default_indices))
    table.add_row("Default holding days", str(data.get("default_holding_days", 30)))
    table.add_row("Default scan mode", data.get("default_scan_mode", "btst"))
    table.add_row("Paper trading mode", "✓ Yes" if data.get("paper_trading_mode") else "✗ No")
    
    setup_date = data.get("setup_date")
    if setup_date:
        try:
            dt = dt_module.fromisoformat(setup_date)
            table.add_row("Setup date", dt.strftime("%Y-%m-%d %H:%M"))
        except:
            table.add_row("Setup date", setup_date)
    else:
        table.add_row("Setup date", "[dim]Not set[/dim]")
    
    console.print(table)
    console.print(f"\nTo update: [dim]python main.py setup[/dim]")
    console.print(f"[dim]To change scan mode: python main.py setup --mode swing[/dim]")
    console.print(f"[dim]{separator}[/dim]")