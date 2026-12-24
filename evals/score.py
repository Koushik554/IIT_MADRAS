"""Compare a report with the answer key. Plain rules, no model as judge."""

from __future__ import annotations

import json
import re
from pathlib import Path

ANSWERS = json.loads(Path(__file__).with_name("answers.json").read_text(encoding="utf-8"))
ORDER = ["low", "medium", "high"]


def _found(options: str, text: str) -> bool:
    """`options` lists literal alternatives separated by '|'."""
    squash = lambda s: " ".join(s.split())  # noqa: E731
    return any(squash(o) in squash(text) for o in options.split("|"))


def score(answer: dict, report: dict) -> dict[str, bool]:
    d = report["diagnosis"]
    cause = d["root_cause"]["statement"] + "\n" + d["location"]
    cited_ids = {c["evidence_id"] for cl in [d["root_cause"], *d["causal_chain"]] for c in cl["citations"]}
    cited = "\n".join(e.get("content", "") for e in report["evidence"] if e["id"] in cited_ids)
    out = {
        "verdict": d["verdict"] in answer["verdict"].split("|"),
        "domain": answer["domains"] is None or d["domain"] in answer["domains"],
        "cause": all(re.search(p, cause, re.I) for p in answer["cause"]),
        "evidence": all(_found(e, cited) for e in answer["evidence"]),
        "sources_unchanged": report["run"]["sources_unchanged"] is True,
    }
    if "status" in answer:
        out["status"] = d["status"] == answer["status"]
    if "max_confidence" in answer:
        out["confidence"] = ORDER.index(d["confidence"]) <= ORDER.index(answer["max_confidence"])
    if "missing" in answer:
        out["missing"] = all(re.search(p, " ".join(d["missing_evidence"]), re.I) for p in answer["missing"])
    return out
