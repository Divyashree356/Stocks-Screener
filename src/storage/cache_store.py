"""Unified SQLite cache — replaces all data/cache/*.json files."""

import json
import sqlite3
import time
from pathlib import Path
from typing import Optional

_DB_PATH = "data/btst.db"


class CacheStore:
    def __init__(self, db_path: str = _DB_PATH):
        self._db_path = db_path
        self._initialized = False

    def _conn(self) -> sqlite3.Connection:
        Path(self._db_path).parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self._db_path)
        conn.row_factory = sqlite3.Row
        if not self._initialized:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS cache (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    cached_at REAL NOT NULL
                )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_cache_cached_at ON cache(cached_at)")
            conn.commit()
            self._initialized = True
        return conn

    def get(self, key: str, max_age_seconds: float) -> Optional[dict]:
        try:
            conn = self._conn()
            row = conn.execute(
                "SELECT value, cached_at FROM cache WHERE key = ?", (key,)
            ).fetchone()
            conn.close()
            if row and (time.time() - row["cached_at"]) <= max_age_seconds:
                return json.loads(row["value"])
        except Exception:
            pass
        return None

    def set(self, key: str, value: dict) -> None:
        try:
            conn = self._conn()
            conn.execute(
                "INSERT OR REPLACE INTO cache (key, value, cached_at) VALUES (?, ?, ?)",
                (key, json.dumps(value), time.time()),
            )
            conn.commit()
            conn.close()
        except Exception:
            pass

    def delete(self, key: str) -> None:
        try:
            conn = self._conn()
            conn.execute("DELETE FROM cache WHERE key = ?", (key,))
            conn.commit()
            conn.close()
        except Exception:
            pass

    def cleanup(self, max_age_seconds: float) -> int:
        try:
            conn = self._conn()
            cursor = conn.execute(
                "DELETE FROM cache WHERE cached_at < ?", (time.time() - max_age_seconds,)
            )
            count = cursor.rowcount
            conn.commit()
            conn.close()
            return count
        except Exception:
            return 0


cache_store = CacheStore()
