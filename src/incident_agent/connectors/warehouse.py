"""Ad-hoc read-only SQL over business tables, with personal columns closed off."""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

from pydantic import Field

from ..masking import PERSONAL_FIELD
from .base import Args, Tool, ToolError, table
from .sqlite import connect, fetch

MAX_ROWS = 100
_ALLOWED = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_RECURSIVE}


def _shape(value: object) -> str:
    """'AB-12x' -> 'AA-99a': shows format changes without showing the value."""
    if value is None:
        return "NULL"
    text = re.sub(r"[A-Z]", "A", str(value))
    text = re.sub(r"[a-z]", "a", text)
    return re.sub(r"\d", "9", text)[:60]


class DescribeArgs(Args):
    table: str | None = Field(None, description="Table to describe. Omit to list all tables.")


class QueryArgs(Args):
    sql: str = Field(description="One SQLite SELECT statement. Aggregate where you can; at most 100 rows return.")


class ProfileArgs(Args):
    table: str
    column: str
    group_by: str | None = Field(None, description="Optional column to split by, such as a load date.")


class Warehouse:
    def __init__(self, path: Path, name: str = "warehouse") -> None:
        self.name = name
        self.meta = connect(path)  # fixed statements only
        self.db = connect(path)  # statements written by the model
        self.db.set_authorizer(self._authorize)
        self.blocked: str | None = None
        self.columns = {
            t: [c[1:3] for c in self.meta.execute(f'PRAGMA table_info("{t}")')]
            for (t,) in self.meta.execute("SELECT name FROM sqlite_master WHERE type IN ('table','view') ORDER BY name")
        }

    def _authorize(self, action, arg1, arg2, _db, _trigger):
        if action not in _ALLOWED or (action == sqlite3.SQLITE_FUNCTION and arg2 == "load_extension"):
            self.blocked = "only SELECT statements are allowed"
            return sqlite3.SQLITE_DENY
        if action == sqlite3.SQLITE_READ and arg2 and PERSONAL_FIELD.search(arg2):
            self.blocked = f"column {arg1}.{arg2} holds personal data; use the profile tool for it, and name columns instead of *"
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    def _check(self, tbl: str, *cols: str | None) -> None:
        if tbl not in self.columns:
            raise ToolError(f"no table {tbl!r}. Tables: {', '.join(self.columns)}")
        known = [c for c, _ in self.columns[tbl]]
        for col in cols:
            if col is not None and col not in known:
                raise ToolError(f"no column {col!r} in {tbl}. Columns: {', '.join(known)}")

    def describe(self, a: DescribeArgs) -> str:
        if a.table is None:
            rows = [(t, self.meta.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]) for t in self.columns]
            return table(["table", "row_count"], rows)
        self._check(a.table)
        return table(["column", "type"], self.columns[a.table])

    def query(self, a: QueryArgs) -> str:
        self.blocked = None
        try:
            cols, rows = fetch(self.db, a.sql, limit=MAX_ROWS + 1)
        except ToolError:
            if self.blocked:
                raise ToolError(self.blocked) from None
            raise
        more = len(rows) > MAX_ROWS
        text = table(cols, rows[:MAX_ROWS])
        return text + ("\n(more rows exist; aggregate or filter)" if more else "")

    def profile(self, a: ProfileArgs) -> str:
        self._check(a.table, a.column, a.group_by)
        if a.group_by and PERSONAL_FIELD.search(a.group_by):
            raise ToolError("cannot group by a personal-data column")
        personal = bool(PERSONAL_FIELD.search(a.column))
        c, t = f'"{a.column}"', f'"{a.table}"'
        by = f'"{a.group_by}"' if a.group_by else "'all'"
        lo_hi = "" if personal else f", MIN({c}), MAX({c}), ROUND(AVG({c}), 4)"
        cols, rows = fetch(
            self.meta,
            f"SELECT {by}, COUNT(*), SUM({c} IS NULL), COUNT(DISTINCT {c}){lo_hi} FROM {t} GROUP BY 1 ORDER BY 1 DESC LIMIT 60",
        )
        names = [a.group_by or "group", "rows", "nulls", "distinct"] + ([] if personal else ["min", "max", "avg"])
        out = table(names, rows)
        _, vals = fetch(self.meta, f"SELECT {c}, COUNT(*) FROM {t} GROUP BY 1 ORDER BY 2 DESC LIMIT 2000")
        shapes: dict[str, int] = {}
        for value, n in vals:
            shapes[_shape(value)] = shapes.get(_shape(value), 0) + n
        top = sorted(shapes.items(), key=lambda kv: -kv[1])[:8]
        return out + "\n\nvalue formats (A/a letter, 9 digit)\n" + table(["format", "rows"], top)

    def tools(self) -> list[Tool]:
        n = self.name
        return [
            Tool(f"describe_{n}", "warehouse", f"List tables in the {n} database, or the current columns of one table.", DescribeArgs, self.describe),
            Tool(f"query_{n}", "warehouse", f"Run one read-only SELECT on the {n} database. Personal-data columns are refused.", QueryArgs, self.query),
            Tool(
                f"profile_{n}_column",
                "warehouse",
                f"Null count, distinct count, range and value formats for one {n} column, optionally by group. Works on personal-data columns without revealing values.",
                ProfileArgs,
                self.profile,
            ),
        ]
