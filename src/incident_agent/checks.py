"""Rules the model cannot talk its way around."""

from __future__ import annotations

from .evidence import EvidenceStore
from .models import Citation, Claim, Diagnosis, Hypothesis, Review, Triage

ORDER = ["low", "medium", "high"]


def _check(where: str, citations: list[Citation], store: EvidenceStore, required: bool = True) -> list[str]:
    if required and not citations:
        return [f"{where}: no citation"]
    out = []
    for c in citations:
        if store.get(c.evidence_id) is None:
            out.append(f"{where}: {c.evidence_id} was never retrieved")
        elif not store.has_quote(c.evidence_id, c.quote):
            out.append(f"{where}: the quote {c.quote[:80]!r} does not appear in {c.evidence_id}; copy the text exactly")
    return out


def triage_errors(t: Triage, store: EvidenceStore) -> list[str]:
    return _check("triage", t.citations, store)


def hypothesis_errors(hyps: list[Hypothesis], store: EvidenceStore) -> list[str]:
    out = []
    if len({h.id for h in hyps}) != len(hyps):
        out.append("hypothesis ids must be unique")
    for h in hyps:
        out += [f"{h.id}: {e} was never retrieved" for e in h.evidence_for + h.evidence_against if store.get(e) is None]
        if h.status == "refuted" and not h.evidence_against:
            out.append(f"{h.id}: refuted without evidence against it")
        if h.status == "supported" and not h.evidence_for:
            out.append(f"{h.id}: supported without evidence for it")
    return out


def claims(d: Diagnosis) -> list[tuple[str, Claim]]:
    return [("root_cause", d.root_cause), *((f"causal_chain[{i}]", c) for i, c in enumerate(d.causal_chain))]


def citation_errors(d: Diagnosis, store: EvidenceStore, triage: Triage | None, hyps: list[Hypothesis]) -> list[str]:
    out = []
    if triage is None:
        out.append("record a triage first")
    if len(hyps) < 2:
        out.append("record at least two competing hypotheses first")
    for where, claim in claims(d):
        out += _check(where, claim.citations, store)
    for i, t in enumerate(d.timeline):
        out += _check(f"timeline[{i}]", t.citations, store)
    if d.status == "inconclusive":
        if not d.missing_evidence:
            out.append("an inconclusive diagnosis must list the missing evidence")
    else:
        if not d.causal_chain:
            out.append("causal_chain is empty")
        if d.verdict == "unclear":
            out.append("an unclear verdict needs status 'inconclusive'")
        if not any(c.evidence_id != "E000" for _, cl in claims(d) for c in cl.citations):
            out.append("the signal alone cannot support a root cause")
    if d.verdict == "false_alarm" and d.severity != "none":
        out.append("a false alarm has severity 'none'")
    return out


def confidence_ceiling(d: Diagnosis, store: EvidenceStore, hyps: list[Hypothesis], review: Review | None) -> tuple[str, list[str]]:
    """Highest confidence the evidence allows, with the reasons for any limit."""
    limits: list[tuple[str, str]] = []
    if d.status == "inconclusive":
        limits.append(("low", "the diagnosis is inconclusive"))
    if d.status == "probable":
        limits.append(("medium", "the cause is probable, not established"))
    sources = {store.get(c.evidence_id).source for _, cl in claims(d) for c in cl.citations if store.get(c.evidence_id)} - {"signal"}
    if len(sources) < 2:
        limits.append(("medium", "the claims rest on fewer than two kinds of source"))
    if not any(h.status == "refuted" for h in hyps):
        limits.append(("medium", "no rival hypothesis was ruled out"))
    if review is None:
        limits.append(("medium", "no independent review completed"))
    else:
        support = {c.support for c in review.claims}
        if "unsupported" in support:
            limits.append(("low", "the reviewer found an unsupported claim"))
        elif "partial" in support:
            limits.append(("medium", "the reviewer found a partly supported claim"))
        if review.stronger_alternative:
            limits.append(("medium", "the reviewer found a rival explanation still open"))
        if review.material_gap:
            limits.append(("medium", "the reviewer found a material gap"))
        if not review.accept:
            limits.append(("medium", "the reviewer did not accept the diagnosis"))
    ceiling = min((lv for lv, _ in limits), key=ORDER.index, default="high")
    return ceiling, [why for _, why in limits]


def lower(a: str, b: str) -> str:
    return min(a, b, key=ORDER.index)
