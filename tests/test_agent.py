import json

import pytest

from conftest import Scripted, ok_review
from incident_agent.agent import Limits
from incident_agent.cli import investigate
from incident_agent.llm import Turn

READ = [("read_file", {"path": "app.log"}), ("read_file", {"path": "changes.txt"})]
TRIAGE = ("record_triage", {"verdict": "incident", "domain": "infra_or_config", "severity": "sev2", "rationale": "r", "citations": [{"evidence_id": "E001", "quote": "disk quota exceeded"}]})
HYPS = ("update_hypotheses", {"hypotheses": [
    {"id": "H1", "statement": "quota lowered", "status": "supported", "evidence_for": ["E002"], "evidence_against": [], "next_check": ""},
    {"id": "H2", "statement": "usage grew", "status": "refuted", "evidence_for": [], "evidence_against": ["E002"], "next_check": ""}]})


def diagnosis(**kw):
    log = {"evidence_id": "E001", "quote": "ERROR disk quota exceeded on vol-7"}
    change = {"evidence_id": "E002", "quote": "quota for vol-7 lowered from 100 to 10"}
    return ("submit_diagnosis", {
        "verdict": "incident", "status": "identified", "domain": "infra_or_config", "domain_label": "disk quota", "severity": "sev2", "severity_rationale": "s",
        "root_cause": {"statement": "The quota was lowered", "citations": [change]}, "location": "vol-7", "causal_chain": [{"statement": "Writes failed", "citations": [log]}],
        "timeline": [{"time": "08:55", "event": "lowered", "citations": [change]}], "affected_assets": ["vol-7"], "confidence": "high", "confidence_rationale": "c", "missing_evidence": [], **kw})


def go(folder, tmp_path, model, **limits):
    out = tmp_path / "out"
    r = investigate("writes failing on vol-7", folder, out, model, "case-1", limits=Limits(**limits))
    return r, [json.loads(x) for x in (out / "trace.jsonl").read_text(encoding="utf-8").splitlines()], (out / "report.md").read_text(encoding="utf-8")


def last_results(model):
    return [b for m in model.seen[-1] if m["role"] == "user" and isinstance(m["content"], list) for b in m["content"]]


def test_accepted_diagnosis_is_reported(folder, tmp_path):
    r, trace, md = go(folder, tmp_path, Scripted(READ, [TRIAGE, HYPS], [diagnosis()]))
    assert r["diagnosis"]["verdict"] == "incident" and r["run"]["sources_unchanged"] is True
    assert r["diagnosis"]["confidence"] == "medium"  # one kind of source only
    assert r["diagnosis"]["confidence_limits"] == ["the claims rest on fewer than two kinds of source"]
    assert r["remediation"] is None and r["run"]["tool_calls"]["total"] == 2
    assert "Real incident" in md and "quota for vol-7 lowered" in md
    assert [e["kind"] for e in trace][-1] == "finished"


@pytest.mark.parametrize("quote,evidence_id", [("quota for vol-7 lowered from 100 to 1000", "E002"), ("quota", "E077")])
def test_invented_evidence_is_rejected_then_corrected(folder, tmp_path, quote, evidence_id):
    bad = diagnosis(root_cause={"statement": "x", "citations": [{"evidence_id": evidence_id, "quote": quote}]})
    m = Scripted(READ, [TRIAGE, HYPS], [bad], [diagnosis()])
    r, trace, _ = go(folder, tmp_path, m)
    assert any(e["kind"] == "rejected" for e in trace)
    assert r["diagnosis"]["root_cause"]["statement"] == "The quota was lowered"


def test_never_valid_ends_inconclusive(folder, tmp_path):
    bad = diagnosis(root_cause={"statement": "x", "citations": []})
    r, _, _ = go(folder, tmp_path, Scripted(READ, [TRIAGE, HYPS], *[[bad]] * 9))
    assert r["diagnosis"]["status"] == "inconclusive" and r["diagnosis"]["confidence"] == "low"
    assert "too many rejected" in r["run"]["stopped_because"]


@pytest.mark.parametrize("turns", [[], [Turn(content=[], stop_reason="refusal")], [READ, Turn(content=[], stop_reason="max_tokens"), Turn(content=[], stop_reason="max_tokens")]])
def test_stall_refusal_and_cut_off_are_honest(folder, tmp_path, turns):
    r, _, md = go(folder, tmp_path, Scripted(*turns))
    assert r["diagnosis"]["verdict"] == "unclear" and r["diagnosis"]["missing_evidence"] and "Not determined" in md


def test_diagnosis_needs_triage_and_rivals(folder, tmp_path):
    m = Scripted(READ, [diagnosis()])
    go(folder, tmp_path, m)
    text = json.dumps(last_results(m))
    assert "record a triage first" in text and "two competing hypotheses" in text


def test_reviewer_challenge_gives_one_more_chance_and_caps_confidence(folder, tmp_path):
    no = ok_review(accept=False, claims=[{"claim": "c", "support": "unsupported", "problem": "p"}])
    m = Scripted(READ, [TRIAGE, HYPS], [diagnosis()], [diagnosis()], reviews=[no, no])
    r, trace, _ = go(folder, tmp_path, m)
    assert sum(e["kind"] == "challenged" for e in trace) == 1
    assert r["diagnosis"]["stated_confidence"] == "high" and r["diagnosis"]["confidence"] == "low"


def test_unusable_review_caps_confidence(folder, tmp_path):
    r, _, _ = go(folder, tmp_path, Scripted(READ, [TRIAGE, HYPS], [diagnosis()], reviews=[Turn(content=[], stop_reason="end_turn", final_text="{")]))
    assert "no independent review completed" in r["diagnosis"]["confidence_limits"]


def test_bad_calls_come_back_as_errors(folder, tmp_path):
    m = Scripted([("read_file", {"path": "nope"}), ("read_file", {"wrong": 1}), ("delete_everything", {})])
    go(folder, tmp_path, m)
    results = [b for b in last_results(m) if b["type"] == "tool_result"]
    assert len(results) == 3 and all(b["is_error"] for b in results)


def test_budget_warns_then_stops(folder, tmp_path):
    m = Scripted(*[[("list_files", {})]] * 50)
    r, _, _ = go(folder, tmp_path, m, tool_calls=3)
    assert r["run"]["stopped_because"] == "tool-call limit reached" and r["run"]["tool_calls"]["total"] == 13
    assert "budget is nearly spent" in json.dumps(last_results(m))


def test_secrets_reach_neither_model_nor_disk(folder, tmp_path):
    (folder / "env.txt").write_text("DB_PASSWORD=s3cretvalue\ncontact ravi@x.com\n")
    m = Scripted([("read_file", {"path": "env.txt"})])
    go(folder, tmp_path, m)
    everything = json.dumps(m.seen) + "".join(p.read_text(encoding="utf-8") for p in (tmp_path / "out").iterdir())
    assert "s3cretvalue" not in everything and "ravi@x.com" not in everything and "[SECRET_1]" in everything


def test_output_inside_the_investigated_folder_is_refused(folder):
    with pytest.raises(ValueError):
        investigate("x", folder, folder / "out", Scripted(), "c")
