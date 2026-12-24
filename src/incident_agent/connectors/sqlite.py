"""SQLite opened so that writing is impossible, not merely discouraged."""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path

from .base import ToolError

QUERY_SECONDS = 5.0


def connect(path: Path) -> sqlite3.Connection:
    uri = path.resolve().as_uri() + "?mode=ro&immutable=1"
    db = sqlite3.connect(uri, uri=True, check_same_thread=False)
    db.execute("PRAGMA query_only = ON")
    return db


def fetch(db: sqlite3.Connection, sql: str, params: tuple = (), limit: int | None = None) -> tuple[list[str], list[tuple]]:
    deadline = time.monotonic() + QUERY_SECONDS
    db.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 10_000)
    try:
        cur = db.execute(sql, params)
        rows = cur.fetchall() if limit is None else cur.fetchmany(limit)
        return [d[0] for d in cur.description or []], rows
    except sqlite3.Error as e:
        raise ToolError(f"query failed: {e}") from e
    finally:
        db.set_progress_handler(None, 0)
