"""One-shot migration: JSON files → data/btst.db.

Run once from project root:
    python scripts/migrate_to_sqlite.py

Non-destructive: old files renamed to .bak after successful migration.
Safe to re-run: uses INSERT OR IGNORE / INSERT OR REPLACE.
"""

import json
import os
import shutil
import sqlite3
import sys
import time
from pathlib import Path

# Ensure project root on path
sys.path.insert(0, str(Path(__file__).parent.parent))

os.chdir(Path(__file__).parent.parent)

from src.storage.database import DatabaseManager, _DEFAULT_DB_PATH


def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(_DEFAULT_DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def step_create_schema():
    print("1. Creating btst.db schema...")
    db = DatabaseManager(_DEFAULT_DB_PATH)
    db.initialize()
    print("   OK")


def step_copy_backtest_db():
    src = Path("data/backtest.db")
    if not src.exists():
        print("2. No backtest.db to copy — skipping")
        return
    print("2. Copying backtest.db tables...")

    src_conn = sqlite3.connect(str(src))
    src_conn.row_factory = sqlite3.Row
    dst_conn = _conn()

    for table in ("backtest_runs", "backtest_signals", "delivery_history"):
        try:
            rows = src_conn.execute(f"SELECT * FROM {table}").fetchall()
            if not rows:
                continue
            cols = rows[0].keys()
            placeholders = ",".join("?" * len(cols))
            col_str = ",".join(cols)
            with dst_conn:
                for row in rows:
                    dst_conn.execute(
                        f"INSERT OR IGNORE INTO {table} ({col_str}) VALUES ({placeholders})",
                        tuple(row),
                    )
            print(f"   {table}: {len(rows)} rows")
        except Exception as e:
            print(f"   {table}: skipped ({e})")

    src_conn.close()
    dst_conn.close()
    print("   OK")


def step_migrate_positions():
    print("3. Migrating positions...")
    conn = _conn()
    total = 0

    # default portfolio
    src = Path("data/positions.json")
    if src.exists():
        try:
            records = json.loads(src.read_text())
            _insert_positions(conn, records, "paper")
            total += len(records)
            src.rename(src.with_suffix(".json.bak"))
            print(f"   positions.json: {len(records)} rows → portfolio=paper")
        except Exception as e:
            print(f"   positions.json: ERROR {e}")

    # named portfolios
    portfolios_dir = Path("data/portfolios")
    if portfolios_dir.exists():
        for f in portfolios_dir.glob("*.json"):
            try:
                records = json.loads(f.read_text())
                portfolio_name = f.stem
                _insert_positions(conn, records, portfolio_name)
                total += len(records)
                f.rename(f.with_suffix(".json.bak"))
                print(f"   {f.name}: {len(records)} rows → portfolio={portfolio_name}")
            except Exception as e:
                print(f"   {f.name}: ERROR {e}")

    conn.close()
    print(f"   Total positions migrated: {total}")


def _insert_positions(conn, records, portfolio_name):
    with conn:
        for d in records:
            d.pop("portfolio", None)
            avg_h = d.get("avg_history", [])
            if not isinstance(avg_h, str):
                avg_h = json.dumps(avg_h)
            conn.execute("""
                INSERT OR REPLACE INTO positions (
                    id, portfolio, symbol, entry_price, entry_date, shares,
                    position_value, hard_stop_price, first_target_price, second_target_price,
                    confidence_score, market_cap_category, regime_at_entry, sector,
                    current_price, current_pnl_pct, current_pnl_amount,
                    days_held, days_remaining, trailing_stop_price, trailing_stop_active,
                    sl_at_breakeven, pyramid_triggered, pyramid_date,
                    status, exit_price, exit_date, exit_reason, final_pnl_pct,
                    volume_score, momentum_score, technical_score, pattern_score,
                    avg_count, avg_history, action, action_reason
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """, (
                d.get("id"), portfolio_name, d.get("symbol"),
                d.get("entry_price"), str(d.get("entry_date", "")), d.get("shares"),
                d.get("position_value"), d.get("hard_stop_price"),
                d.get("first_target_price"), d.get("second_target_price"),
                d.get("confidence_score"), d.get("market_cap_category"),
                d.get("regime_at_entry"), d.get("sector"),
                d.get("current_price"), d.get("current_pnl_pct"), d.get("current_pnl_amount"),
                d.get("days_held", 0), d.get("days_remaining", 0),
                d.get("trailing_stop_price"), int(d.get("trailing_stop_active") or 0),
                int(d.get("sl_at_breakeven") or 0), int(d.get("pyramid_triggered") or 0),
                str(d["pyramid_date"]) if d.get("pyramid_date") else None,
                d.get("status", "open"),
                d.get("exit_price"), str(d["exit_date"]) if d.get("exit_date") else None,
                d.get("exit_reason"), d.get("final_pnl_pct"),
                d.get("volume_score"), d.get("momentum_score"),
                d.get("technical_score"), d.get("pattern_score"),
                d.get("avg_count", 0), avg_h,
                d.get("action"), d.get("action_reason"),
            ))


def step_migrate_signals():
    print("4. Migrating signal records...")
    src = Path("data/accuracy/signals.json")
    if not src.exists():
        print("   No signals.json — skipping")
        return
    try:
        records = json.loads(src.read_text())
        conn = _conn()
        with conn:
            for d in records:
                cs = d.get("component_scores")
                if not isinstance(cs, str):
                    cs = json.dumps(cs or {})
                conn.execute("""
                    INSERT OR REPLACE INTO signal_records (
                        id, symbol, signal_date, entry_price, target_price, stop_loss,
                        holding_days, confidence_score, component_scores,
                        delivery_percent, delivery_available, market_regime,
                        status, exit_price, exit_date,
                        actual_return_pct, outcome, resolution_date
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """, (
                    d.get("id"), d.get("symbol"), d.get("signal_date"),
                    d.get("entry_price"), d.get("target_price"), d.get("stop_loss"),
                    d.get("holding_days"), d.get("confidence_score"), cs,
                    d.get("delivery_percent"), int(d.get("delivery_available") or 0),
                    d.get("market_regime"), d.get("status", "pending"),
                    d.get("exit_price"), d.get("exit_date"),
                    d.get("actual_return_pct"), d.get("outcome"), d.get("resolution_date"),
                ))
        conn.close()
        src.rename(src.with_suffix(".json.bak"))
        print(f"   {len(records)} signals migrated")
    except Exception as e:
        print(f"   ERROR: {e}")


def step_migrate_watchlist():
    print("5. Migrating watchlist...")
    src = Path("data/watchlist.json")
    if not src.exists():
        print("   No watchlist.json — skipping")
        return
    try:
        data = json.loads(src.read_text())
        conn = _conn()
        with conn:
            for list_name, entries in data.items():
                for e in entries:
                    conn.execute(
                        "INSERT OR IGNORE INTO watchlist (list_name, symbol, days) VALUES (?,?,?)",
                        (list_name, e["symbol"], e.get("days", 30)),
                    )
        count = sum(len(v) for v in data.values())
        conn.close()
        src.rename(src.with_suffix(".json.bak"))
        print(f"   {count} watchlist entries migrated")
    except Exception as e:
        print(f"   ERROR: {e}")


def step_migrate_profile():
    print("6. Migrating profile...")
    src = Path("data/profile.json")
    if not src.exists():
        print("   No profile.json — skipping")
        return
    try:
        data = json.loads(src.read_text())
        conn = _conn()
        with conn:
            for k, v in data.items():
                conn.execute(
                    "INSERT OR REPLACE INTO profile (key, value) VALUES (?,?)",
                    (k, json.dumps(v)),
                )
        conn.close()
        src.rename(src.with_suffix(".json.bak"))
        print(f"   {len(data)} profile keys migrated")
    except Exception as e:
        print(f"   ERROR: {e}")


def step_migrate_caches():
    print("7. Migrating cache files...")
    cache_dir = Path("data/cache")
    if not cache_dir.exists():
        print("   No cache dir — skipping")
        return

    conn = _conn()
    migrated = 0

    def _insert_cache(key, value_dict):
        nonlocal migrated
        try:
            with conn:
                conn.execute(
                    "INSERT OR REPLACE INTO cache (key, value, cached_at) VALUES (?,?,?)",
                    (key, json.dumps(value_dict), time.time()),
                )
            migrated += 1
        except Exception as e:
            print(f"   cache/{key}: ERROR {e}")

    for f in cache_dir.glob("*.json"):
        try:
            data = json.loads(f.read_text())
            name = f.stem

            if name == "global_cues":
                _insert_cache("global_cues", data)
            elif name == "gift_nifty":
                _insert_cache("gift_nifty", data)
            elif name == "bulk_deals":
                _insert_cache("bulk_deals", data)
            elif name == "pcr":
                _insert_cache("pcr", data)
            elif name == "market_context":
                _insert_cache("market_context", data)
            elif name == "sector_rotation":
                _insert_cache("sector_rotation", data)
            elif name == "scan_persistence":
                _insert_cache("scan_persistence", data)
            elif name.startswith("sector_"):
                ticker_safe = name[len("sector_"):]
                ticker = f"^{ticker_safe}"
                _insert_cache(f"sector:{ticker}", data)
            elif name.endswith("_constituents"):
                index = name[: -len("_constituents")]
                _insert_cache(f"constituents:{index}", data)
            elif name.startswith("fundamentals_"):
                symbol = name[len("fundamentals_"):]
                _insert_cache(f"fundamentals:{symbol}", data)
            else:
                print(f"   Unknown cache file {f.name} — skipping")
                continue

            f.rename(f.with_suffix(".json.bak"))
        except Exception as e:
            print(f"   {f.name}: ERROR {e}")

    conn.close()
    print(f"   {migrated} cache entries migrated")


def step_summary():
    print("\n── Summary ──────────────────────────────")
    conn = _conn()
    for table in ("positions", "signal_records", "watchlist", "profile", "cache",
                  "backtest_runs", "backtest_signals", "delivery_history"):
        try:
            count = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            print(f"   {table:<25} {count} rows")
        except Exception:
            print(f"   {table:<25} (not found)")
    conn.close()
    print(f"\n   DB: {_DEFAULT_DB_PATH}")
    print("   Migration complete. Old files renamed to .bak")


if __name__ == "__main__":
    print(f"Migrating to {_DEFAULT_DB_PATH}\n")
    step_create_schema()
    step_copy_backtest_db()
    step_migrate_positions()
    step_migrate_signals()
    step_migrate_watchlist()
    step_migrate_profile()
    step_migrate_caches()
    step_summary()
