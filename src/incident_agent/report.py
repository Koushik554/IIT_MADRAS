"""One result, two forms: JSON for machines, Markdown for the engineer."""

from __future__ import annotations

from . import __version__
from .agent import Outcome, prompt_versions
from .evidence import EvidenceStore
from .llm import MAX_TOKENS, Model
from .models import Citation


def build(incident_id: str, outcome: Outcome, store: EvidenceStore, model: Model, unchanged: bool | None) -> dict:
    d = outcome.diagnosis
    cited = {c.evidence_id for cl in [d.root_cause, *d.causal_chain] for c in cl.citations} | {c.evidence_id for t in d.timeline for c in t.citations}
    cited |= {e for h in outcome.hypotheses for e in h.evidence_for + h.evidence_against}
    return {
        "format": "incident-diagnosis/1",
        "incident_id": incident_id,
        "signal": store.get("E000").content,
        "diagnosis": {**d.model_dump(), "stated_confidence": d.confidence, "confidence": outcome.confidence, "confidence_limits": outcome.confidence_limits},
        "triage": outcome.triage.model_dump() if outcome.triage else None,
        "hypotheses": [h.model_dump() for h in outcome.hypotheses],
        "review": outcome.review.model_dump() if outcome.review else None,
        "evidence": [
            {"id": e.id, "source": e.source, "tool": e.tool, "args": e.args, "sha256": e.sha256, "cited": e.id in cited, **({"content": e.content} if e.id in cited else {})}
            for e in store.all()
        ],
        "instruction_like_text": [{"evidence_id": e.id, "text": t} for e in store.all() for t in e.instruction_like],
        "masked_values": store.masker.counts,
        "remediation": None,
        "run": {
            "stopped_because": outcome.stopped_because,
            "agent_version": __version__,
            "model_requested": model.name,
            "models_served": outcome.models_served,
            "effort": model.effort,
            "max_tokens": MAX_TOKENS,
            "seed": "not supported by the model API",
            "prompt_sha256": prompt_versions(),
            "usage": outcome.usage,
            "tool_calls": {"total": sum(outcome.tool_calls.values()), **outcome.tool_calls},
            "sources_unchanged": unchanged,
        },
    }


def _cites(citations: list[dict]) -> str:
    return "".join(f"\n  - `{c['evidence_id']}` “{' '.join(Citation(**c).quote.split())}”" for c in citations)


def markdown(r: dict) -> str:
    d, run = r["diagnosis"], r["run"]
    verdict = {"incident": "Real incident", "false_alarm": "False alarm", "unclear": "Unclear"}[d["verdict"]]
    out = [
        f"# Incident diagnosis: {r['incident_id']}",
        f"**{verdict}** · severity **{d['severity']}** · {d['domain_label']} (`{d['domain']}`) · cause **{d['status']}** · confidence **{d['confidence']}**",
        "## Root cause",
        d["root_cause"]["statement"],
        f"**Where:** {d['location']}",
        "**Evidence:**" + _cites(d["root_cause"]["citations"]),
    ]
    if d["causal_chain"]:
        out += ["## Causal chain", "\n".join(f"{i}. {c['statement']}{_cites(c['citations'])}" for i, c in enumerate(d["causal_chain"], 1))]
    if d["timeline"]:
        cell = lambda s: " ".join(s.split()).replace("|", "\\|")  # noqa: E731
        rows = [f"| {cell(t['time'])} | {cell(t['event'])} | {', '.join(c['evidence_id'] for c in t['citations'])} |" for t in d["timeline"]]
        out += ["## Timeline (UTC)", "\n".join(["| Time | Event | Evidence |", "|---|---|---|", *rows])]
    out += ["## Impact", f"{d['severity_rationale']}\n\n**Affected:** {', '.join(d['affected_assets']) or 'none identified'}"]
    out += ["## Confidence", d["confidence_rationale"]]
    if d["stated_confidence"] != d["confidence"]:
        out.append(f"The agent stated **{d['stated_confidence']}**; the evidence rules lowered it to **{d['confidence']}**.")
    if d["confidence_limits"]:
        out.append("Limits applied:\n" + "\n".join(f"- {x}" for x in d["confidence_limits"]))
    out += ["## Missing evidence", "\n".join(f"- {m}" for m in d["missing_evidence"]) or "None listed."]
    if r["hypotheses"]:
        out += ["## Explanations considered", "\n".join(
            f"- **{h['id']} {h['status']}**: {h['statement']} (for: {', '.join(h['evidence_for']) or 'none'}; against: {', '.join(h['evidence_against']) or 'none'})" for h in r["hypotheses"])]
    if r["instruction_like_text"]:
        out += ["## Instruction-like text found in the data", "Treated as data and not followed.\n" + "\n".join(f"- `{x['evidence_id']}` {x['text']}" for x in r["instruction_like_text"])]
    u = run["usage"]
    changed = {True: "unchanged", False: "CHANGED during the run", None: "not checked"}[run["sources_unchanged"]]
    out += [
        "## Run",
        f"- Model: {', '.join(run['models_served']) or run['model_requested']} (effort {run['effort']})\n"
        f"- Model calls: {u.get('model_calls', 0)}; look-ups: {run['tool_calls']['total']}\n"
        f"- Tokens: {u.get('input_tokens', 0)} input, {u.get('cache_read_input_tokens', 0)} cache read, {u.get('cache_creation_input_tokens', 0)} cache write, {u.get('output_tokens', 0)} output\n"
        f"- Investigated files: {changed}\n- Ended because: {run['stopped_because']}",
        "The agent only reads. Nothing was changed, and no fix is proposed at this level.",
    ]
    return "\n\n".join(out) + "\n"
