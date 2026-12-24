from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict


class Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ToolError(Exception):
    """A problem the model can fix by calling the tool differently."""


@dataclass(frozen=True)
class Tool:
    name: str
    source: str
    description: str
    args: type[Args]
    run: Callable[[Args], str]

    def spec(self) -> dict:
        schema = self.args.model_json_schema()
        schema.pop("title", None)
        return {"name": self.name, "description": self.description, "input_schema": schema}


def table(columns: list[str], rows: list[tuple], total: int | None = None) -> str:
    """Pipe-separated rows with a count, so an empty result is still citable."""
    total = len(rows) if total is None else total
    head = f"{total} rows matched" + (f", showing {len(rows)}" if total != len(rows) else "")
    if not rows:
        return head
    cells = [" | ".join("NULL" if v is None else str(v).replace("\n", "\\n") for v in row) for row in rows]
    return "\n".join([head, " | ".join(columns), *cells])
