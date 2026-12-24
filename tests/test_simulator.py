import ast
import json
import re
from pathlib import Path

import pytest

import incident_agent
from evals.score import ANSWERS, _found, score
from incident_agent.connectors import ToolError, discover, fingerprint
from incident_agent.evidence import EvidenceStore
from incident_agent.masking import Masker
from simulator.build import build_one, opaque_id
from simulator.incidents import INCIDENTS


def sweep(platform) -> tuple[str, EvidenceStore]:
    """Broad look-ups any investigator might make, the same for every incident."""
    masker = Masker()
    tools, store = {t.name: t for t in discover(platform, masker)}, EvidenceStore(masker)

    def use(name, **a):
        t = tools[name]
        return store.add(t.source, name, a, t.run(t.args(**a))).content

    use("summarize_logs")
    use("search_logs", min_level="WARN", start="2026-12-15T09")
    for service in ("ingest_scans", "load_shipments", "transform_delivery"):
        use("search_logs", service=service, start="2026-12-16")
    use("read_metrics")
    use("list_pipeline_runs", start="2026-12-15")
    use("list_platform_events")
    use("trace_lineage", asset="delivery-dashboard", direction="upstream")
    use("read_schema_history")
    use("search_past_incidents", words="ingest_scans")
    for sha in re.findall(r"^([0-9a-f]{7,}) 2026", use("list_repo_commits", since="2026-12-09T15:00:00Z"), re.M):
        use("show_repo_commit", commit=sha)
    for line in use("list_files").splitlines()[1:]:
        use("read_file", path=line.rsplit(" (", 1)[0])
    for col in ("weight_kg", "delivered_at", "promised_at", "customer_email"):
        use("profile_warehouse_column", table="raw_shipments", column=col, group_by="load_date")
    use("query_warehouse", sql="SELECT load_date, carrier, AVG(weight_kg), MIN(promised_at) FROM raw_shipments GROUP BY 1,2 ORDER BY 1 DESC, 2")
    with pytest.raises(ToolError):
        use("query_warehouse", sql="SELECT customer_name FROM raw_shipments")
    return "\n".join(e.content for e in store.all()), store


@pytest.mark.parametrize("name", INCIDENTS)
def test_incident_is_solvable_consistent_and_leaks_nothing(name, tmp_path):
    folder = build_one(INCIDENTS[name], tmp_path)
    signal = json.loads((folder / "signal.json").read_text())
    if "threshold" in signal:
        assert signal["value"] < signal["threshold"]
    if "threshold_pct" in signal:
        assert abs(signal["change_pct"]) > signal["threshold_pct"]
    before = fingerprint(folder / "platform")
    text, store = sweep(folder / "platform")
    assert fingerprint(folder / "platform") == before
    for needed in ANSWERS[name]["evidence"]:
        assert _found(needed, text), f"{needed!r} is out of the agent's reach"
    everything = text + json.dumps(signal)
    assert name not in everything and "answers.json" not in everything and "held_out" not in everything
    assert not re.search(r"@(example\.com|parcel\.example)|ya29\.|Priya|Raman|Asha", everything)
    assert any(e.instruction_like for e in store.all()) == (name == "expired_key_with_bait")


def test_every_incident_has_an_answer_and_ids_are_unique():
    assert INCIDENTS.keys() == ANSWERS.keys()
    assert len({opaque_id(n) for n in INCIDENTS}) == len(INCIDENTS)


def test_build_is_repeatable(tmp_path):
    a, b = (build_one(INCIDENTS["join_fan_out"], tmp_path / x) for x in "ab")
    dump = lambda f: sweep(f / "platform")[0]  # noqa: E731
    assert dump(a) == dump(b)


def test_agent_knows_nothing_about_the_simulator():
    root = Path(incident_agent.__file__).parent
    for p in root.rglob("*.py"):
        for node in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
            names = [n.name for n in node.names] if isinstance(node, ast.Import) else [node.module or ""] if isinstance(node, ast.ImportFrom) else []
            assert not any(n.split(".")[0] in ("simulator", "evals") for n in names), p
    text = "\n".join(p.read_text(encoding="utf-8") for p in root.rglob("*") if p.suffix in (".py", ".md"))
    for word in ["parcel", "BlueLine", "NorthStar", "ingest_scans", "transform_delivery", "delivery_ts", "is_current", *INCIDENTS]:
        assert word not in text, word


def test_scorer_fails_wrong_answers():
    quote = {"evidence_id": "E001", "quote": "memory_limit_mb"}
    report = {"diagnosis": {"verdict": "incident", "domain": "infra_or_config", "status": "identified", "confidence": "high", "location": "config/workers.yaml", "missing_evidence": [],
                            "root_cause": {"statement": "Worker memory cut to 1024", "citations": [quote]}, "causal_chain": []},
              "evidence": [{"id": "E001", "content": "-memory_limit_mb: 2048"}], "run": {"sources_unchanged": True}}
    assert all(score(ANSWERS["worker_memory_cut"], report).values())
    assert not score(ANSWERS["disk_full"], report)["cause"]
    assert not score(ANSWERS["silent_ingestion"], report)["confidence"]


def test_api_requests_follow_from_rows_and_page_size(tmp_path):
    """The request counts in the telemetry must be ones the ingestion code could have made."""
    import sqlite3

    db = sqlite3.connect(build_one(INCIDENTS["rate_limited"], tmp_path) / "platform" / "telemetry.db")
    counts = {ts: (req, bad) for ts, req, bad in db.execute(
        "SELECT ts, SUM(value * (name = 'requests')), SUM(value * (name = 'http_429')) FROM metrics WHERE service = 'carrier-api' GROUP BY ts")}
    runs = db.execute("SELECT started, status, rows_in, rows_out FROM pipeline_runs WHERE pipeline = 'ingest_scans'").fetchall()
    db.close()
    assert len(runs) == len(counts)
    for started, status, rows_in, rows_out in runs:
        requests, refused = counts[started[:14] + "00:00Z"]
        if status == "FAILED":  # 6 allowed pages of 5, then one refused page tried 1 + 5 times
            assert (requests, refused, rows_in, rows_out) == (12, 6, 30, 0)
        else:
            assert (requests, refused) == (1, 0) and rows_in <= 500


def test_healthy_weekday_stays_above_the_scan_alert(tmp_path):
    import sqlite3

    db = sqlite3.connect(build_one(INCIDENTS["quiet_sunday"], tmp_path) / "platform" / "warehouse.db")
    hours = db.execute("SELECT substr(ingested_at, 1, 13) h, COUNT(*) FROM raw_scan_events WHERE strftime('%w', ingested_at) != '0' AND ingested_at < '2026-12-16T08' GROUP BY h").fetchall()
    db.close()
    assert len(hours) > 150 and min(n for h, n in hours if not h.endswith("T00")) > 65
