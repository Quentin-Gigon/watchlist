"""Answers from the open data services, kept for a while so nobody is asked twice.

This lives in its own file in the cache folder. It holds nothing personal and can be
deleted at any time.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, Iterable, Optional, Union

from ..config import make_private_dir, make_private_file

DAY = 24 * 3600
KEEP = 60 * DAY


class Cache:
    def __init__(self, path: Union[Path, str] = ":memory:"):
        self._lock = threading.Lock()
        self._path = path
        if path != ":memory:":
            make_private_dir(Path(path).parent)
        try:
            self._open()
        except sqlite3.DatabaseError:
            # A damaged cache is worth nothing, so start a new one.
            self._con.close()
            Path(path).unlink()
            self._open()

    def _open(self) -> None:
        self._con = sqlite3.connect(str(self._path), timeout=10, isolation_level=None, check_same_thread=False)
        self._con.execute(
            "CREATE TABLE IF NOT EXISTS cache (key TEXT PRIMARY KEY, value TEXT NOT NULL, stored_at REAL NOT NULL) "
            "WITHOUT ROWID"
        )
        if self._path != ":memory:":
            make_private_file(Path(self._path))

    def get(self, key: str, max_age: float = KEEP) -> Optional[Any]:
        return self.get_many([key], max_age).get(key)

    def get_many(self, keys: Iterable[str], max_age: float = KEEP) -> Dict[str, Any]:
        oldest = time.time() - max_age
        found: Dict[str, Any] = {}
        with self._lock:
            for key in keys:
                row = self._con.execute(
                    "SELECT value FROM cache WHERE key = ? AND stored_at >= ?", (key, oldest)
                ).fetchone()
                if row:
                    found[key] = json.loads(row[0])
        return found

    def put(self, key: str, value: Any) -> None:
        self.put_many({key: value})

    def put_many(self, values: Dict[str, Any]) -> None:
        stamp = time.time()
        with self._lock:
            self._con.execute("BEGIN IMMEDIATE")
            try:
                self._con.executemany(
                    "INSERT OR REPLACE INTO cache (key, value, stored_at) VALUES (?, ?, ?)",
                    [(key, json.dumps(value, ensure_ascii=False), stamp) for key, value in values.items()],
                )
            finally:
                self._con.execute("COMMIT")

    def prune(self) -> None:
        with self._lock:
            self._con.execute("DELETE FROM cache WHERE stored_at < ?", (time.time() - KEEP,))

    def close(self) -> None:
        with self._lock:
            self._con.close()
