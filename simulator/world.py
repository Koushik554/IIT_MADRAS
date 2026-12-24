"""A small, seeded logistics data platform.

Ten days of shipments and scans, four pipelines, telemetry, a git repository
and documents. A fault edits the world before it is rendered, so its effects
appear in the data, the logs, the metrics and the history together.
"""

from __future__ import annotations

import json
import random
import sqlite3
import subprocess
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .baseline import DOCS, EVENTS, LINEAGE, PAST_INCIDENTS, REPO, SCHEMA_HISTORY

UTC = timezone.utc
DAYS = [datetime(2026, 12, 6, tzinfo=UTC) + timedelta(days=i) for i in range(11)]  # 6 to 16 December
TODAY = DAYS[-1]
NOW = TODAY + timedelta(hours=9)
CARRIERS = ["BlueLine", "NorthStar", "RapidGo", "SwiftShip"]
HUBS = ["BLR", "BOM", "DEL", "MAA"]
SHIP_COLS = ["shipment_id", "carrier", "customer_name", "customer_email", "origin_hub", "weight_kg", "promised_at", "delivered_at", "status", "load_date"]
SCAN_COLS = ["event_id", "shipment_id", "carrier", "scan_type", "scanned_at", "ingested_at"]
MART_COLS = ["load_date", "carrier", "shipment_count", "delivered_count", "on_time_rate", "avg_weight_kg", "scan_count"]


def iso(t: datetime) -> str:
    return t.isoformat(timespec="seconds")[:19] + "Z"


def at(day: int, hhmm: str) -> datetime:
    """December 2026, UTC."""
    h, m = hhmm.split(":")
    return datetime(2026, 12, day, int(h), int(m), tzinfo=UTC)


@dataclass
class Run:
    pipeline: str
    started: datetime
    minutes: float
    rows_in: int | None
    rows_out: int | None
    status: str = "SUCCESS"
    error: str | None = None
    logs: list[tuple[str, str]] = field(default_factory=list)  # (level, message)
    quiet: bool = False  # True: no log lines at all


class World:
    def __init__(self, seed: int) -> None:
        self.rng = random.Random(seed)
        self.repo = dict(REPO)
        self.docs = dict(DOCS)
        self.events = list(EVENTS)
        self.lineage = list(LINEAGE)
        self.schema_history = list(SCHEMA_HISTORY)
        self.incidents = list(PAST_INCIDENTS)
        self.logs: list[tuple[str, str, str, str, str | None]] = []
        self.metrics: list[tuple[str, str, str, float]] = []
        self.run_edits: list = []  # callables applied to each Run before rendering
        self.metric_edits: list = []  # callables (ts, service, name, value) -> value
        self.sql_by_day: dict[int, str] = {}
        self.skip_mart_days: set[int] = set()
        self._commits: list[tuple[datetime, str, str, dict[str, str]]] = []
        self.commit(at(1, "09:12"), "Priya Raman", "Initial import of parcel-data platform", dict(REPO))
        self.commit(at(4, "11:40"), "Tom Becker", "docs: describe local run in README", {"README.md": REPO["README.md"] + "\nRun one pipeline locally with `python -m pipelines.<name> --date YYYY-MM-DD`.\n"})
        self.commit(at(9, "14:05"), "Mei Tanaka", "monitoring: page data-oncall instead of data-team", {"config/monitors.yaml": self.repo["config/monitors.yaml"].replace("notify: data-team", "notify: data-oncall")})
        self._data()

    # -- building blocks used by faults ------------------------------------

    def commit(self, when: datetime, author: str, message: str, files: dict[str, str]) -> None:
        assert not self._commits or when >= self._commits[-1][0], "commits must be in time order"
        self.repo |= files
        self._commits.append((when, author, message, files))

    def edit(self, when: datetime, author: str, message: str, path: str, old: str, new: str) -> None:
        assert old in self.repo[path], f"{old!r} not in {path}"
        self.commit(when, author, message, {path: self.repo[path].replace(old, new)})

    def event(self, when: datetime, actor: str, kind: str, resource: str, detail: str) -> None:
        self.events.append((iso(when), actor, kind, resource, detail))

    def log(self, when: datetime, service: str, level: str, message: str, run_id: str | None = None) -> None:
        self.logs.append((iso(when), service, level, message, run_id))

    def on_run(self, pipeline: str, start: datetime, end: datetime = NOW):
        """Decorator: edit every run of a pipeline that starts in the window."""

        def add(fn):
            def edit(run: Run) -> None:
                if run.pipeline == pipeline and start <= run.started <= end:
                    fn(run)

            self.run_edits.append(edit)
            return fn

        return add

    def on_metric(self, service: str, name: str, start: datetime, end: datetime = NOW):
        def add(fn):
            def edit(ts: datetime, s: str, n: str, value: float) -> float:
                return fn(ts, value) if (s, n) == (service, name) and start <= ts <= end else value

            self.metric_edits.append(edit)
            return fn

        return add

    def shipments_on(self, day: int) -> list[dict]:
        return [s for s in self.shipments if s["load_date"] == f"2026-12-{day:02d}"]

    # -- generated data ----------------------------------------------------

    def _data(self) -> None:
        r = self.rng
        first, last = ["Asha", "Ravi", "Lena", "Omar", "Grace", "Ivan"], ["Iyer", "Novak", "Khan", "Silva", "Mori", "Dunn"]
        self.shipments: list[dict] = []
        self.scans: list[dict] = []
        n = 0
        for day in [*DAYS, TODAY + timedelta(days=1)]:
            moved = day - timedelta(days=1)  # a load date holds the previous day's shipments
            volume = 320 if moved.weekday() == 6 else 800 + r.randint(-40, 40)
            for _ in range(volume):
                n += 1
                carrier, f, l = r.choice(CARRIERS), r.choice(first), r.choice(last)
                promised = moved + timedelta(hours=20)
                late = r.random() < 0.08
                delivered = promised + timedelta(minutes=r.randint(20, 200) if late else -r.randint(10, 600))
                done = r.random() < 0.95
                sid = f"SHP{100000 + n}"
                self.shipments.append(
                    dict(zip(SHIP_COLS, [sid, carrier, f"{f} {l}", f"{f}.{l}{n}@example.com".lower(), r.choice(HUBS), round(r.uniform(0.4, 18), 2),
                                         iso(promised), iso(delivered) if done else None, "DELIVERED" if done else "IN_TRANSIT", day.strftime("%Y-%m-%d")]))
                )
                for i, kind in enumerate(["PICKUP", "HUB_ARRIVAL", "OUT_FOR_DELIVERY"]):
                    t = moved + timedelta(minutes=r.randint(0, 479) + i * 480)
                    seen = t + timedelta(minutes=r.randint(1, 4))
                    if seen < NOW - timedelta(minutes=15):
                        self.scans.append(dict(zip(SCAN_COLS, [f"EV{n:06d}{i}", sid, carrier, kind, iso(t), iso(seen)])))
        self.carriers = [
            (1, "BlueLine", "South", "2024-01-01", 0), (2, "BlueLine", "South-West", "2026-06-01", 1), (3, "NorthStar", "North", "2024-01-01", 1),
            (4, "RapidGo", "West", "2024-01-01", 0), (5, "RapidGo", "Central", "2026-03-15", 1), (6, "SwiftShip", "East", "2024-01-01", 1),
        ]

    def _warehouse(self) -> sqlite3.Connection:
        db = sqlite3.connect(":memory:")
        db.executescript(
            "CREATE TABLE raw_shipments(shipment_id TEXT, carrier TEXT, customer_name TEXT, customer_email TEXT, origin_hub TEXT, weight_kg REAL, promised_at TEXT, delivered_at TEXT, status TEXT, load_date TEXT);"
            "CREATE TABLE raw_scan_events(event_id TEXT, shipment_id TEXT, carrier TEXT, scan_type TEXT, scanned_at TEXT, ingested_at TEXT);"
            "CREATE TABLE dim_carrier(carrier_key INTEGER, carrier TEXT, region TEXT, valid_from TEXT, is_current INTEGER);"
            "CREATE TABLE mart_delivery_performance(load_date TEXT, carrier TEXT, shipment_count INTEGER, delivered_count INTEGER, on_time_rate REAL, avg_weight_kg REAL, scan_count INTEGER);"
            "CREATE TABLE billing_export(load_date TEXT, carrier TEXT, billable_weight_kg REAL, amount REAL);"
        )
        last = TODAY.strftime("%Y-%m-%d")
        rows = [s for s in self.shipments if s["load_date"] <= last]
        db.executemany(f"INSERT INTO raw_shipments VALUES ({','.join('?' * 10)})", [[s[c] for c in SHIP_COLS] for s in rows])
        db.executemany("INSERT INTO raw_scan_events VALUES (?,?,?,?,?,?)", [[s[c] for c in SCAN_COLS] for s in sorted(self.scans, key=lambda s: s["ingested_at"])])
        db.executemany("INSERT INTO dim_carrier VALUES (?,?,?,?,?)", self.carriers)
        for day in DAYS:
            if day.day not in self.skip_mart_days:
                date = {"load_date": day.strftime("%Y-%m-%d")}
                db.execute(self.sql_by_day.get(day.day, REPO["sql/delivery_performance.sql"]), date)
                db.execute(REPO["sql/billing_export.sql"], date)
        db.commit()
        return db

    # -- rendering ---------------------------------------------------------

    def _runs(self, db: sqlite3.Connection) -> list[Run]:
        count = lambda sql, *p: db.execute(sql, p).fetchone()[0]  # noqa: E731
        by_hour = Counter(s["ingested_at"][:13] for s in self.scans)
        runs = []
        for day in DAYS:
            d = day.strftime("%Y-%m-%d")
            for hour in range(24):
                start = day + timedelta(hours=hour, minutes=5)
                if start < NOW - timedelta(minutes=30):
                    n = by_hour[(start - timedelta(hours=1)).strftime("%Y-%m-%dT%H")]
                    runs.append(Run("ingest_scans", start, self.rng.uniform(1.5, 3), n, n))
            ships = count("SELECT COUNT(*) FROM raw_shipments WHERE load_date=?", d)
            mart = count("SELECT COUNT(*) FROM mart_delivery_performance WHERE load_date=?", d)
            bill = count("SELECT COUNT(*) FROM billing_export WHERE load_date=?", d)
            runs.append(Run("load_shipments", day + timedelta(hours=2), self.rng.uniform(4, 6), ships, ships))
            runs.append(Run("transform_delivery", day + timedelta(hours=3), self.rng.uniform(7, 10), ships, mart))
            runs.append(Run("export_billing", day + timedelta(hours=4), self.rng.uniform(2, 3), mart, bill))
        for run in runs:
            for edit in self.run_edits:
                edit(run)
        return sorted(runs, key=lambda x: x.started)

    def _telemetry(self, db: sqlite3.Connection, path: Path) -> None:
        r = self.rng
        run_rows, metrics = [], list(self.metrics)

        def metric(t: datetime, service: str, name: str, value: float) -> None:
            for edit in self.metric_edits:
                value = edit(t, service, name, value)
            metrics.append((iso(t), service, name, round(value, 3)))

        runs = self._runs(db)
        # The scan run at five past the hour makes that hour's API requests, one for each page of 500.
        requests = {run.started.replace(minute=0): max(1, -(-(run.rows_in or 0) // 500)) for run in runs if run.pipeline == "ingest_scans"}
        for run in runs:
            rid = f"{run.pipeline}-{run.started:%Y%m%dT%H%M}"
            end = run.started + timedelta(minutes=run.minutes)
            run_rows.append((rid, run.pipeline, iso(run.started), iso(end), run.status, run.rows_in, run.rows_out, run.error))
            if not run.quiet:
                lines = [("INFO", f"run started version={self._version(run.started)}")]
                if r.random() < 0.05 and run.status == "SUCCESS" and not run.logs:
                    lines.append(("WARN", "transient connection reset by peer, retry 1 of 5 succeeded"))
                lines += run.logs
                lines.append(("INFO", f"rows_read={run.rows_in} rows_written={run.rows_out}") if run.status == "SUCCESS" else ("ERROR", f"run failed: {run.error}"))
                for i, (level, message) in enumerate(lines):
                    self.log(run.started + (end - run.started) * (i / max(1, len(lines) - 1)), run.pipeline, level, message, rid)
            metric(end, run.pipeline, "rows_written", run.rows_out or 0)
            metric(end, run.pipeline, "run_minutes", run.minutes)
        t = DAYS[0]
        while t <= NOW:
            metric(t, "worker-pool", "memory_used_mb", r.uniform(900, 1300))
            metric(t, "worker-pool", "disk_used_pct", r.uniform(38, 46))
            if t in requests:
                metric(t, "carrier-api", "requests", requests[t])
                metric(t, "carrier-api", "http_429", 0)
            metric(t, "bigquery", "slot_queue_seconds", r.uniform(0, 4))
            metric(t, "scan-events-sub", "redelivered_messages", r.randint(0, 2))
            t += timedelta(hours=1)
        for d, rate in db.execute("SELECT load_date, ROUND(SUM(on_time_rate*delivered_count)/SUM(delivered_count),3) FROM mart_delivery_performance GROUP BY 1"):
            metric(datetime.fromisoformat(d).replace(tzinfo=UTC) + timedelta(hours=3, minutes=15), "delivery-dashboard", "on_time_rate", rate or 0)

        path.unlink(missing_ok=True)
        out = sqlite3.connect(path)
        out.executescript(
            "CREATE TABLE logs(ts TEXT, service TEXT, level TEXT, message TEXT, run_id TEXT);"
            "CREATE TABLE metrics(ts TEXT, service TEXT, name TEXT, value REAL);"
            "CREATE TABLE pipeline_runs(run_id TEXT, pipeline TEXT, started TEXT, ended TEXT, status TEXT, rows_in INTEGER, rows_out INTEGER, error TEXT);"
            "CREATE TABLE platform_events(ts TEXT, actor TEXT, kind TEXT, resource TEXT, detail TEXT);"
            "CREATE TABLE lineage(upstream TEXT, downstream TEXT, via TEXT);"
            "CREATE TABLE schema_history(ts TEXT, table_name TEXT, change TEXT);"
            "CREATE TABLE past_incidents(id TEXT, opened TEXT, title TEXT, summary TEXT, root_cause TEXT, resolution TEXT);"
        )
        for name, rows in [("logs", sorted(self.logs, key=lambda x: x[0])), ("metrics", metrics), ("pipeline_runs", run_rows), ("platform_events", sorted(self.events)),
                           ("lineage", self.lineage), ("schema_history", sorted(self.schema_history)), ("past_incidents", self.incidents)]:
            if rows:
                out.executemany(f"INSERT INTO {name} VALUES ({','.join('?' * len(rows[0]))})", rows)
        out.commit()
        out.close()

    def _version(self, when: datetime) -> str:
        return f"r{sum(c[0] <= when for c in self._commits)}"

    def _git(self, path: Path) -> None:
        parts: list[bytes] = []
        for when, author, message, files in self._commits:
            who = f"{author} <{author.lower().replace(' ', '.')}@parcel.example> {int(when.timestamp())} +0000"
            msg = message.encode()
            parts.append(f"commit refs/heads/main\nauthor {who}\ncommitter {who}\ndata {len(msg)}\n".encode() + msg + b"\n")
            for name, text in files.items():
                body = text.encode()
                parts.append(f"M 100644 inline {name}\ndata {len(body)}\n".encode() + body + b"\n")
        run = lambda *a, **k: subprocess.run(["git", *a], check=True, capture_output=True, **k)  # noqa: E731
        run("init", "--bare", "-q", "--template=", "-b", "main", str(path))
        run("-C", str(path), "fast-import", "--quiet", input=b"".join(parts))

    def save(self, folder: Path, signal: dict) -> None:
        platform = folder / "platform"
        platform.mkdir(parents=True)
        db = self._warehouse()
        self._telemetry(db, platform / "telemetry.db")
        disk = sqlite3.connect(platform / "warehouse.db")
        db.backup(disk)
        disk.close()
        signal = {k: v(db) if callable(v) else v for k, v in signal.items()}
        db.close()
        self._git(platform / "repo.git")
        for name, text in self.docs.items():
            p = platform / "docs" / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8", newline="\n")
        (folder / "signal.json").write_text(json.dumps(signal, indent=2), encoding="utf-8")
