"""Watchlist management — JSON-backed, multi-list with per-symbol holding days."""

import json
import os
from typing import Dict, List, Optional

import config

WATCHLIST_FILE = os.path.join(config.DATA_DIR, "watchlist.json")


def _load_raw() -> Dict:
    if not os.path.exists(WATCHLIST_FILE):
        return {}
    with open(WATCHLIST_FILE, "r") as f:
        return json.load(f)


def _save_raw(data: Dict) -> None:
    os.makedirs(os.path.dirname(WATCHLIST_FILE), exist_ok=True)
    with open(WATCHLIST_FILE, "w") as f:
        json.dump(data, f, indent=2)


def get_lists() -> List[str]:
    return list(_load_raw().keys())


def get_list_entries(list_name: str) -> List[dict]:
    """Return [{symbol, days}, ...] for a named list."""
    return _load_raw().get(list_name, [])


def load_watchlist(list_name: Optional[str] = None) -> List[str]:
    """Return symbols for a list (or all symbols if no list given). Backward-compatible."""
    data = _load_raw()
    if list_name:
        return [e["symbol"] for e in data.get(list_name, [])]
    # All symbols across all lists (deduplicated)
    seen = set()
    result = []
    for entries in data.values():
        for e in entries:
            if e["symbol"] not in seen:
                seen.add(e["symbol"])
                result.append(e["symbol"])
    return result


def add_to_watchlist(symbol: str, list_name: str = "default", holding_days: int = config.DEFAULT_HOLDING_PERIOD) -> bool:
    symbol = symbol.upper().strip()
    data = _load_raw()
    entries = data.setdefault(list_name, [])
    if any(e["symbol"] == symbol for e in entries):
        return False
    entries.append({"symbol": symbol, "days": holding_days})
    _save_raw(data)
    return True


def remove_from_watchlist(symbol: str, list_name: Optional[str] = None) -> bool:
    symbol = symbol.upper().strip()
    data = _load_raw()
    removed = False
    lists = [list_name] if list_name else list(data.keys())
    for lst in lists:
        before = len(data.get(lst, []))
        data[lst] = [e for e in data.get(lst, []) if e["symbol"] != symbol]
        if len(data.get(lst, [])) < before:
            removed = True
        if not data[lst]:
            del data[lst]
    if removed:
        _save_raw(data)
    return removed


def save_watchlist(symbols: List[str], filepath: Optional[str] = None) -> None:
    """Backward-compat stub — migrates a flat list into 'default'."""
    data = _load_raw()
    existing = {e["symbol"] for e in data.get("default", [])}
    for sym in symbols:
        sym = sym.upper().strip()
        if sym not in existing:
            data.setdefault("default", []).append({"symbol": sym, "days": config.DEFAULT_HOLDING_PERIOD})
    _save_raw(data)


def migrate_txt_to_json() -> int:
    """One-time migration from watchlist.txt → watchlist.json. Returns count migrated."""
    txt_path = config.WATCHLIST_FILE  # old .txt path from config
    if not txt_path.endswith(".txt") or not os.path.exists(txt_path):
        return 0
    symbols = []
    with open(txt_path, "r") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#"):
                symbols.append(line.upper())
    if not symbols:
        return 0
    data = {}
    for sym in symbols:
        data.setdefault("default", []).append({"symbol": sym, "days": config.DEFAULT_HOLDING_PERIOD})
    _save_raw(data)
    os.rename(txt_path, txt_path + ".bak")
    return len(symbols)
