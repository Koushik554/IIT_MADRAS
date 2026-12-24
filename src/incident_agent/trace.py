"""Append-only record of every step, already masked."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path


class Trace:
    def __init__(self, path: Path | None = None, listener: Callable[[str, dict], None] | None = None) -> None:
        self.events: list[dict] = []
        self.listener = listener
        self.path = path
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("", encoding="utf-8")

    def add(self, kind: str, **data) -> None:
        event = {"step": len(self.events) + 1, "at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "kind": kind, **data}
        self.events.append(event)
        if self.path:
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(event, ensure_ascii=False) + "\n")
        if self.listener:
            self.listener(kind, data)
