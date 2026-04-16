"""Portfolio importer — loads broker CSV export into the position tracker.

Expected CSV columns (broker export format):
    Symbol, Quantity Available, Quantity Long Term, Average Price, Previous Closing Price

Optional columns (used if present):
    Sector, Unrealized P&L, Unrealized P&L Pct.

Usage:
    from src.trading.portfolio_importer import PortfolioImporter
    importer = PortfolioImporter()
    result = importer.import_csv("portfolio.csv", dry_run=False)
"""

from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import List, Optional

import pandas as pd

from src.trading.position_tracker import PositionTracker


REQUIRED_COLUMNS = {
    "Symbol",
    "Quantity Available",
    "Quantity Long Term",
    "Average Price",
    "Previous Closing Price",
}


@dataclass
class ImportRow:
    symbol: str
    shares: int
    entry_price: float
    hard_stop: float
    target1: float
    target2: float
    status: str          # "imported", "skipped", "error"
    note: str = ""


@dataclass
class ImportResult:
    rows: List[ImportRow] = field(default_factory=list)
    dry_run: bool = False

    @property
    def imported(self) -> List[ImportRow]:
        return [r for r in self.rows if r.status == "imported"]

    @property
    def skipped(self) -> List[ImportRow]:
        return [r for r in self.rows if r.status == "skipped"]

    @property
    def errors(self) -> List[ImportRow]:
        return [r for r in self.rows if r.status == "error"]


class PortfolioImporter:
    """Import a broker CSV export into the position tracker."""

    def __init__(self, tracker: PositionTracker = None):
        self.tracker = tracker or PositionTracker()

    def import_csv(self, filepath: str, dry_run: bool = False, entry_date: Optional[date] = None) -> ImportResult:
        """Read a broker CSV and import all rows as open positions.

        Args:
            filepath:   Path to the CSV file.
            dry_run:    If True, validate and preview without writing.
            entry_date: Bought date to record for all positions. Defaults to today.

        Returns:
            ImportResult with per-row status.

        Raises:
            FileNotFoundError: if filepath does not exist.
            ValueError: if required columns are missing.
        """
        path = Path(filepath)
        if not path.exists():
            raise FileNotFoundError(f"File not found: {filepath}")

        df = pd.read_csv(path, skipinitialspace=True)
        df.columns = df.columns.str.strip()

        missing = REQUIRED_COLUMNS - set(df.columns)
        if missing:
            raise ValueError(f"Missing columns: {', '.join(sorted(missing))}")

        result = ImportResult(dry_run=dry_run)

        for _, row in df.iterrows():
            import_row = self._process_row(row, dry_run, entry_date=entry_date)
            if import_row is not None:
                result.rows.append(import_row)

        return result

    def _process_row(self, row: pd.Series, dry_run: bool, entry_date: Optional[date] = None) -> ImportRow:
        """Process a single CSV row. Returns None for blank rows."""
        symbol = str(row["Symbol"]).strip()
        if not symbol or symbol.lower() == "nan":
            return None

        try:
            qty = int(row["Quantity Available"]) + int(row["Quantity Long Term"])
        except (ValueError, TypeError):
            return ImportRow(symbol=symbol, shares=0, entry_price=0,
                             hard_stop=0, target1=0, target2=0,
                             status="error", note="Invalid quantity")

        if qty <= 0:
            return None

        try:
            entry = float(row["Average Price"])
        except (ValueError, TypeError):
            return ImportRow(symbol=symbol, shares=qty, entry_price=0,
                             hard_stop=0, target1=0, target2=0,
                             status="error", note="Invalid average price")

        # Per-row bought date from CSV column takes priority over the flag fallback
        row_date = entry_date
        if "Bought Date" in row.index:
            raw = str(row["Bought Date"]).strip()
            if raw and raw.lower() != "nan":
                try:
                    row_date = date.fromisoformat(raw)
                except ValueError:
                    pass  # bad format in CSV — fall back to flag/today

        # Sector from CSV column if present
        sector = None
        if "Sector" in row.index:
            raw_sector = str(row["Sector"]).strip()
            if raw_sector and raw_sector.lower() != "nan":
                sector = raw_sector

        existing = self.tracker.get_position_by_symbol(symbol)
        if existing:
            return ImportRow(symbol=symbol, shares=qty, entry_price=entry,
                             hard_stop=0, target1=0, target2=0,
                             status="skipped", note="already tracked")

        if not dry_run:
            self.tracker.open_position(
                symbol=symbol,
                entry_price=entry,
                shares=qty,
                hard_stop_price=0,
                first_target=0,
                second_target=0,
                entry_date=row_date,
                sector=sector,
            )

        return ImportRow(symbol=symbol, shares=qty, entry_price=entry,
                         hard_stop=0, target1=0, target2=0,
                         status="imported")
