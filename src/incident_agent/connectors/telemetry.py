"""Logs, metrics, runs, platform events, lineage, schema history, past incidents."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Literal

from pydantic import Field

from .base import Args, Tool, ToolError, table
from .sqlite import connect, fetch

TABLES = {"logs", "metrics", "pipeline_runs", "platform_events", "lineage", "schema_history", "past_incidents"}
START = Field(None, description="Inclusive UTC start, such as 2026-01-31T04:00")
END = Field(None, description="Inclusive UTC end, such as 2026-01-31T05 or 2026-01-31")


class Window(Args):
    start: str | None = START
    end: str | None = END


class LogArgs(Window):
    service: str | None = None
    contains: str | None = Field(None, description="Case-insensitive text to find in the message or run id.")
    min_level: Literal["DEBUG", "INFO", "WARN", "ERROR"] = "INFO"
    limit: int = Field(60, ge=1, le=200)


class LogSummaryArgs(Window):
    service: str | None = None
    min_level: Literal["DEBUG", "INFO", "WARN", "ERROR"] = "WARN"


class MetricArgs(Window):
    service: str | None = Field(None, description="Omit both service and name to list every metric.")
    name: str | None = None


class RunArgs(Window):
    pipeline: str | None = None
    status: str | None = None
    limit: int = Field(50, ge=1, le=200)


class EventArgs(Window):
    contains: str | None = Field(None, description="Text to find in the kind, resource or detail.")


class LineageArgs(Args):
    asset: str = Field(description="Table, pipeline, service or dashboard name.")
    direction: Literal["upstream", "downstream"]


class SchemaArgs(Args):
    table: str | None = None


class IncidentArgs(Args):
    words: str = Field(description="Words to look for, such as a service name or error code.")


LEVELS = ["DEBUG", "INFO", "WARN", "ERROR"]


def _window(a: Window, col: str) -> tuple[list[str], list]:
    where, params = [], []
    if a.start:
        where.append(f"{col} >= ?")
        params.append(a.start.strip().replace(" ", "T"))
    if a.end:
        where.append(f"{col} <= ? || '~'")  # '~' sorts after any suffix, so a prefix is inclusive
        params.append(a.end.strip().replace(" ", "T").rstrip("Z"))
    return where, params


def _sql(where: list[str]) -> str:
    return (" WHERE " + " AND ".join(where)) if where else ""


class Telemetry:
    def __init__(self, path: Path) -> None:
        self.db = connect(path)

    def _count(self, tbl: str, where: list[str], params: list) -> int:
        return fetch(self.db, f"SELECT COUNT(*) FROM {tbl}{_sql(where)}", tuple(params))[1][0][0]

    def _known(self, tbl: str, col: str) -> str:
        return ", ".join(r[0] for r in fetch(self.db, f"SELECT DISTINCT {col} FROM {tbl} ORDER BY 1")[1])

    def _log_filter(self, a) -> tuple[list[str], list]:
        where, params = _window(a, "ts")
        keep = LEVELS[LEVELS.index(a.min_level):]
        where.append(f"level IN ({','.join('?' * len(keep))})")
        params += keep
        if a.service:
            where.append("service = ?")
            params.append(a.service)
        return where, params

    def logs(self, a: LogArgs) -> str:
        where, params = self._log_filter(a)
        if a.contains:
            where.append("(instr(lower(message), lower(?)) OR instr(lower(run_id), lower(?)))")
            params += [a.contains, a.contains]
        total = self._count("logs", where, params)
        cols, rows = fetch(
            self.db,
            f"SELECT ts, service, level, run_id, message FROM logs{_sql(where)} ORDER BY ts DESC, rowid DESC LIMIT ?",
            (*params, a.limit),
        )
        out = "newest rows, oldest first\n" + table(cols, rows[::-1], total)
        return out if total else f"{out}\nservices with logs: {self._known('logs', 'service')}"

    def log_summary(self, a: LogSummaryArgs) -> str:
        where, params = self._log_filter(a)
        _, rows = fetch(self.db, f"SELECT ts, service, level, message FROM logs{_sql(where)} ORDER BY ts", tuple(params))
        groups: dict[tuple, list] = {}
        for ts, service, level, message in rows:
            shape = re.sub(r"\b[0-9a-f]{7,}\b|\d+", "#", message)[:160]
            g = groups.setdefault((service, level, shape), [0, ts, ts, message])
            g[0] += 1
            g[2] = ts
        top = sorted(groups.items(), key=lambda kv: -kv[1][0])[:50]
        out = [(s, lv, g[0], g[1], g[2], g[3][:240]) for (s, lv, _), g in top]
        text = table(["service", "level", "count", "first_seen", "last_seen", "example"], out, len(groups))
        return f"{text}\nservices with logs: {self._known('logs', 'service')}"

    def metrics(self, a: MetricArgs) -> str:
        if not a.service and not a.name:
            return table(*fetch(self.db, "SELECT service, name, COUNT(*) points, MIN(ts) first, MAX(ts) last FROM metrics GROUP BY 1,2 ORDER BY 1,2"))
        where, params = _window(a, "ts")
        for col in ("service", "name"):
            if getattr(a, col):
                where.append(f"{col} = ?")
                params.append(getattr(a, col))
        total = self._count("metrics", where, params)
        if not total:
            return "0 rows matched\nmetrics available: " + self._known("metrics", "service || '/' || name")
        if total <= 120:
            return table(*fetch(self.db, f"SELECT ts, service, name, value FROM metrics{_sql(where)} ORDER BY service, name, ts", tuple(params)))
        cols, rows = fetch(
            self.db,
            f"SELECT substr(ts,1,10) day, service, name, COUNT(*) points, MIN(value) min, ROUND(AVG(value),3) avg, MAX(value) max "
            f"FROM metrics{_sql(where)} GROUP BY 1,2,3 ORDER BY 2,3,1",
            tuple(params),
        )
        return f"{total} points, summarised by day; narrow the window for raw points\n" + table(cols, rows)

    def runs(self, a: RunArgs) -> str:
        where, params = _window(a, "started")
        for col in ("pipeline", "status"):
            if getattr(a, col):
                where.append(f"{col} = ?")
                params.append(getattr(a, col))
        total = self._count("pipeline_runs", where, params)
        cols, rows = fetch(self.db, f"SELECT * FROM pipeline_runs{_sql(where)} ORDER BY started DESC LIMIT ?", (*params, a.limit))
        out = "newest first\n" + table(cols, rows, total)
        return out if total else f"{out}\npipelines: {self._known('pipeline_runs', 'pipeline')}; statuses: {self._known('pipeline_runs', 'status')}"

    def events(self, a: EventArgs) -> str:
        where, params = _window(a, "ts")
        if a.contains:
            where.append("instr(lower(kind || ' ' || resource || ' ' || detail), lower(?))")
            params.append(a.contains)
        return table(*fetch(self.db, f"SELECT ts, actor, kind, resource, detail FROM platform_events{_sql(where)} ORDER BY ts LIMIT 150", tuple(params)))

    def lineage(self, a: LineageArgs) -> str:
        src, dst = ("downstream", "upstream") if a.direction == "upstream" else ("upstream", "downstream")
        cols, rows = fetch(
            self.db,
            f"""WITH RECURSIVE walk(asset, via, depth) AS (
                  SELECT {dst}, via, 1 FROM lineage WHERE {src} = ?
                  UNION SELECT l.{dst}, l.via, w.depth + 1 FROM lineage l JOIN walk w ON l.{src} = w.asset WHERE w.depth < 10)
                SELECT depth, asset AS {a.direction}, via FROM walk ORDER BY depth, asset""",
            (a.asset,),
        )
        known = fetch(self.db, "SELECT upstream FROM lineage UNION SELECT downstream FROM lineage")[1]
        out = table(cols, rows)
        return out if rows else f"{out}\nassets: {', '.join(k[0] for k in known)}"

    def schema_history(self, a: SchemaArgs) -> str:
        where, params = (["table_name = ?"], (a.table,)) if a.table else ([], ())
        return table(*fetch(self.db, f"SELECT ts, table_name, change FROM schema_history{_sql(where)} ORDER BY ts", params))

    def past_incidents(self, a: IncidentArgs) -> str:
        words = re.findall(r"[\w-]{3,}", a.words.lower())
        if not words:
            raise ToolError("give at least one word of three or more characters")
        cols, rows = fetch(self.db, "SELECT * FROM past_incidents ORDER BY opened DESC")
        scored = [(sum(w in " ".join(map(str, r)).lower() for w in words), r) for r in rows]
        hits = [r for s, r in sorted(scored, key=lambda x: -x[0]) if s][:8]
        return "Past incidents are leads, not proof of the current cause.\n" + table(cols, hits)

    def tools(self) -> list[Tool]:
        T = Tool
        return [
            T("summarize_logs", "logs", "Count log messages by service and message shape in a window. A good first look for what changed.", LogSummaryArgs, self.log_summary),
            T("search_logs", "logs", "Read log lines filtered by time, service, level and text.", LogArgs, self.logs),
            T("read_metrics", "metrics", "Read metric points. Call with no service or name to list the available metrics.", MetricArgs, self.metrics),
            T("list_pipeline_runs", "pipeline_runs", "Pipeline runs with status, row counts and errors.", RunArgs, self.runs),
            T("list_platform_events", "platform_events", "Audit, deployment, permission, quota and service-health events.", EventArgs, self.events),
            T("trace_lineage", "lineage", "Everything upstream or downstream of an asset, with depth.", LineageArgs, self.lineage),
            T("read_schema_history", "schema_history", "Recorded schema changes to tables.", SchemaArgs, self.schema_history),
            T("search_past_incidents", "past_incidents", "Earlier incidents that mention the given words.", IncidentArgs, self.past_incidents),
        ]
