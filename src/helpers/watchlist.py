"""Watchlist management — DB-backed, multi-list with per-symbol holding days."""

import json
import logging
import os
from typing import Dict, List, Optional

import config

logger = logging.getLogger(__name__)

_JSON_PATHS = [
    os.path.join(config.DATA_DIR, "watchlist.json"),
    os.path.join(config.DATA_DIR, "watchlist.json.bak"),
]


def _migrate_from_json() -> Dict:
    """One-time migration from watchlist.json → DB. Returns migrated data dict."""
    for path in _JSON_PATHS:
        if not os.path.exists(path):
            continue
        try:
            with open(path) as f:
                data = json.load(f)
            if not isinstance(data, dict) or not data:
                continue
            _save_raw(data)
            logger.info("Migrated %s → btst.db watchlist", path)
            os.rename(path, path + ".migrated")
            return data
        except Exception as e:
            logger.warning("watchlist.json migration failed (%s): %s", path, e)
    return {}


def _load_raw() -> Dict:
    from src.storage.database import get_db
    conn = get_db()
    try:
        rows = conn.execute("SELECT list_name, symbol, days FROM watchlist").fetchall()
        if rows:
            data: Dict = {}
            for r in rows:
                data.setdefault(r["list_name"], []).append({"symbol": r["symbol"], "days": r["days"]})
            return data
        return _migrate_from_json()
    except Exception:
        return {}
    finally:
        conn.close()


def _save_raw(data: Dict) -> None:
    from src.storage.database import get_db
    conn = get_db()
    try:
        with conn:
            conn.execute("DELETE FROM watchlist")
            for list_name, entries in data.items():
                for e in entries:
                    conn.execute(
                        "INSERT OR IGNORE INTO watchlist (list_name, symbol, days) VALUES (?,?,?)",
                        (list_name, e["symbol"], e.get("days", config.DEFAULT_HOLDING_PERIOD)),
                    )
    except Exception:
        pass
    finally:
        conn.close()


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
    from src.storage.database import get_db
    conn = get_db()
    try:
        existing = conn.execute(
            "SELECT 1 FROM watchlist WHERE list_name=? AND symbol=?", (list_name, symbol)
        ).fetchone()
        if existing:
            return False
        with conn:
            conn.execute(
                "INSERT INTO watchlist (list_name, symbol, days) VALUES (?,?,?)",
                (list_name, symbol, holding_days),
            )
        return True
    except Exception:
        return False
    finally:
        conn.close()


def remove_from_watchlist(symbol: str, list_name: Optional[str] = None) -> bool:
    symbol = symbol.upper().strip()
    from src.storage.database import get_db
    conn = get_db()
    try:
        if list_name:
            cursor = conn.execute(
                "DELETE FROM watchlist WHERE list_name=? AND symbol=?", (list_name, symbol)
            )
        else:
            cursor = conn.execute("DELETE FROM watchlist WHERE symbol=?", (symbol,))
        conn.commit()
        return cursor.rowcount > 0
    except Exception:
        return False
    finally:
        conn.close()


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
