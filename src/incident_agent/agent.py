"""The investigation loop. It knows nothing about any particular kind of failure."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from importlib.resources import files

from pydantic import BaseModel, ValidationError

from . import checks
from .connectors import Tool, ToolError
from .evidence import EvidenceStore
from .llm import Model, ToolCall, Turn
from .models import Claim, Citation, Diagnosis, Hypothesis, HypothesisBoard, Review, Triage
from .trace import Trace


def prompt(name: str) -> str:
    return files("incident_agent").joinpath("prompts", f"{name}.md").read_text(encoding="utf-8")


@dataclass(frozen=True)
class Limits:
    turns: int = 40
    tool_calls: int = 90
    rejected_submissions: int = 4
    nudges: int = 2


@dataclass
class Outcome:
    triage: Triage | None
    hypotheses: list[Hypothesis]
    diagnosis: Diagnosis
    review: Review | None
    confidence: str
    confidence_limits: list[str]
    stopped_because: str
    usage: dict[str, int]
    models_served: list[str]
    tool_calls: dict[str, int] = field(default_factory=dict)


RECORDERS: dict[str, tuple[type[BaseModel], str]] = {
    "record_triage": (Triage, "Record whether this is an incident, its failure domain and its severity."),
    "update_hypotheses": (HypothesisBoard, "Replace the list of competing explanations with its current state."),
    "submit_diagnosis": (Diagnosis, "Submit the final diagnosis. It is rejected if a quote does not match its evidence."),
}


def _recorder_specs() -> list[dict]:
    return [{"name": n, "description": d, "input_schema": m.model_json_schema()} for n, (m, d) in RECORDERS.items()]


class Investigator:
    def __init__(self, model: Model, tools: list[Tool], store: EvidenceStore, trace: Trace, limits: Limits = Limits()) -> None:
        self.model, self.store, self.trace, self.limits = model, store, trace, limits
        self.tools = {t.name: t for t in tools}
        if len(self.tools) != len(tools) or self.tools.keys() & RECORDERS.keys():
            raise ValueError("tool names must be unique")
        self.triage: Triage | None = None
        self.hypotheses: list[Hypothesis] = []
        self.accepted: Diagnosis | None = None
        self.review: Review | None = None
        self.challenged = False
        self.rejections = 0
        self.usage: dict[str, int] = {}
        self.served: list[str] = []
        self.counts: dict[str, int] = {}

    # -- model calls -------------------------------------------------------

    def _call(self, role: str, system: str, messages: list[dict], **kw) -> Turn:
        for attempt in (1, 2):
            turn = self.model.call(system, messages, **kw)
            for k, v in turn.usage.items():
                self.usage[k] = self.usage.get(k, 0) + v
            self.usage["model_calls"] = self.usage.get("model_calls", 0) + 1
            if turn.model and turn.model not in self.served:
                self.served.append(turn.model)
            self.trace.add(
                "model", role=role, thinking=self.store.masker.mask(turn.thinking), text=self.store.masker.mask(turn.text),
                stop_reason=turn.stop_reason, model=turn.model, request_id=turn.request_id, usage=turn.usage,
            )
            # These responses are unusable and never enter the conversation.
            if turn.stop_reason not in ("max_tokens", "schema_enforcement_failed"):
                break
        return turn

    # -- tools -------------------------------------------------------------

    def _read(self, call: ToolCall) -> tuple[ToolCall, dict, str | None, str | None]:
        tool = self.tools[call.name]
        try:
            args = tool.args.model_validate(call.input)
            return call, args.model_dump(exclude_none=True), tool.run(args), None
        except ValidationError as e:
            return call, {}, None, _problems(e)
        except ToolError as e:
            return call, args.model_dump(exclude_none=True), None, str(e)
        except Exception as e:  # a broken source must not end the investigation
            return call, {}, None, f"the source failed: {type(e).__name__}: {e}"

    def _run_calls(self, calls: list[ToolCall]) -> list[dict]:
        results: dict[str, tuple[str, bool]] = {}
        for call, args, text, error in [self._read(c) for c in calls if c.name in self.tools]:
            self.counts[call.name] = self.counts.get(call.name, 0) + 1
            if error is not None:
                error = self.store.masker.mask(error)
                self.trace.add("tool_error", tool=call.name, args=_masked(self.store, args or call.input), error=error)
                results[call.id] = (error, True)
                continue
            ev = self.store.add(self.tools[call.name].source, call.name, _masked(self.store, args), text or "(empty)")
            self.trace.add("evidence", id=ev.id, tool=ev.tool, args=ev.args, content=ev.content, instruction_like=ev.instruction_like)
            results[call.id] = (ev.render(), False)
        for call in calls:
            if call.id not in results:
                results[call.id] = self._record(call) if call.name in RECORDERS else (f"no tool named {call.name!r}", True)
        return [
            {"type": "tool_result", "tool_use_id": c.id, "content": results[c.id][0], **({"is_error": True} if results[c.id][1] else {})}
            for c in calls
        ]

    def _record(self, call: ToolCall) -> tuple[str, bool]:
        try:
            value = RECORDERS[call.name][0].model_validate(call.input)
        except ValidationError as e:
            return self._reject(call.name, [_problems(e)])
        if isinstance(value, Triage):
            if errors := checks.triage_errors(value, self.store):
                return self._reject(call.name, errors)
            self.triage = value
        elif isinstance(value, HypothesisBoard):
            if errors := checks.hypothesis_errors(value.hypotheses, self.store):
                return self._reject(call.name, errors)
            self.hypotheses = value.hypotheses
        else:
            return self._submit(value)
        self.trace.add(call.name, **value.model_dump())
        return "recorded", False

    def _reject(self, name: str, errors: list[str]) -> tuple[str, bool]:
        errors = [self.store.masker.mask(e) for e in errors]
        if name == "submit_diagnosis":
            self.rejections += 1
        self.trace.add("rejected", what=name, errors=errors)
        return "Not accepted. Fix these and call it again:\n- " + "\n- ".join(errors), True

    def _submit(self, d: Diagnosis) -> tuple[str, bool]:
        if errors := checks.citation_errors(d, self.store, self.triage, self.hypotheses):
            return self._reject("submit_diagnosis", errors)
        self.review = self._ask_reviewer(d)
        if self.review and not self.review.accept and not self.challenged:
            self.challenged = True
            points = [f"{c.support}: {c.claim} ({c.problem})" for c in self.review.claims if c.support != "supported"]
            points += [f"rival explanation: {self.review.stronger_alternative}"] if self.review.stronger_alternative else []
            points += [f"gap: {self.review.material_gap}"] if self.review.material_gap else []
            self.trace.add("challenged", points=points)
            return (
                "An independent reviewer did not accept this. Investigate the points below, then submit again. "
                "If you disagree, submit with better evidence; if they are right, change the diagnosis or its status.\n- "
                + "\n- ".join(points or ["no reason given"]),
                True,
            )
        self.accepted = d
        self.trace.add("submit_diagnosis", **d.model_dump())
        return "accepted", False

    # -- review ------------------------------------------------------------

    def _ask_reviewer(self, d: Diagnosis) -> Review | None:
        """A fresh context, so the reviewer does not inherit the investigator's assumptions."""
        cited = {c.evidence_id for _, cl in checks.claims(d) for c in cl.citations} | {c.evidence_id for t in d.timeline for c in t.citations}
        cited |= {e for h in self.hypotheses for e in h.evidence_for + h.evidence_against} | {"E000"}
        body = "\n\n".join(
            [
                "# Diagnosis\n" + d.model_dump_json(indent=1),
                "# Hypotheses\n" + HypothesisBoard(hypotheses=self.hypotheses).model_dump_json(indent=1),
                "# All look-ups made\n" + "\n".join(f"{e.id} {e.tool} {json.dumps(e.args)}" for e in self.store.all()),
                "# Evidence cited\n" + "\n\n".join(self.store.get(i).render() for i in sorted(cited)),
            ]
        )
        turn = self._call("reviewer", prompt("reviewer"), [{"role": "user", "content": body}], schema=Review.model_json_schema())
        if turn.stop_reason != "end_turn":
            return None
        try:
            review = Review.model_validate_json(turn.final_text)
        except ValueError:
            return None
        self.trace.add("review", **review.model_dump())
        return review

    # -- loop --------------------------------------------------------------

    def run(self, signal: str) -> Outcome:
        ev = self.store.add("signal", "signal", {}, signal)
        self.trace.add("signal", id=ev.id, content=ev.content, instruction_like=ev.instruction_like)
        system = prompt("investigator")
        specs = [t.spec() for t in self.tools.values()] + _recorder_specs()
        messages: list[dict] = [{"role": "user", "content": "Investigate this signal.\n\n" + ev.render()}]
        nudges, warned, why = 0, False, "turn limit reached"

        for turn_no in range(1, self.limits.turns + 1):
            turn = self._call("investigator", system, messages, tools=specs)
            if turn.stop_reason == "refusal":
                why = "the model declined to continue"
                break
            if turn.stop_reason in ("max_tokens", "schema_enforcement_failed"):
                why = f"the model's reply was unusable ({turn.stop_reason})"
                break
            messages.append({"role": "assistant", "content": turn.content})
            if turn.stop_reason == "pause_turn":
                continue
            if turn.stop_reason != "tool_use" or not turn.calls:
                nudges += 1
                if nudges > self.limits.nudges:
                    why = "the model stopped without a diagnosis"
                    break
                messages.append({"role": "user", "content": "Nothing is submitted yet. Continue, or call submit_diagnosis with what the evidence supports."})
                continue
            content = self._run_calls(turn.calls)
            if self.accepted:
                why = "diagnosis accepted"
                break
            if self.rejections >= self.limits.rejected_submissions:
                why = "too many rejected submissions"
                break
            used = sum(self.counts.values())
            if used >= self.limits.tool_calls + 10:
                why = "tool-call limit reached"
                break
            if not warned and (used >= self.limits.tool_calls or turn_no >= self.limits.turns - 6):
                warned = True
                content.append({"type": "text", "text": "The look-up budget is nearly spent. Submit the best diagnosis the evidence supports now, and list what is missing."})
            messages.append({"role": "user", "content": content})

        diagnosis = self.accepted or self._fallback(why)
        ceiling, limits = checks.confidence_ceiling(diagnosis, self.store, self.hypotheses, self.review if self.accepted else None)
        final = checks.lower(diagnosis.confidence, ceiling)
        self.trace.add("finished", because=why, stated_confidence=diagnosis.confidence, final_confidence=final, limits=limits)
        return Outcome(
            self.triage, self.hypotheses, diagnosis, self.review if self.accepted else None, final, limits, why, self.usage, self.served, self.counts
        )

    def _fallback(self, why: str) -> Diagnosis:
        """No accepted answer: say so plainly instead of guessing."""
        signal = self.store.get("E000")
        first = next((ln.strip() for ln in signal.content.splitlines() if len(ln.strip()) >= 3), signal.content)
        open_ones = [h for h in self.hypotheses if h.status != "refuted"]
        leads = "; ".join(f"{h.id} ({h.status}): {h.statement}" for h in open_ones) or "none recorded"
        t = self.triage
        return Diagnosis(
            verdict="unclear", status="inconclusive", domain=t.domain if t else "other", domain_label="not determined",
            severity=t.severity if t else "sev3", severity_rationale="From triage; not confirmed." if t else "Not assessed; treat as real until checked.",
            root_cause=Claim(statement=f"Not determined: {why}. Open leads: {leads}", citations=[Citation(evidence_id="E000", quote=first)]),
            location="not determined", causal_chain=[], timeline=[], affected_assets=[], confidence="low",
            confidence_rationale=f"The investigation ended early: {why}.",
            missing_evidence=[h.next_check for h in open_ones if h.next_check] or ["A completed investigation"],
        )


def _masked(store: EvidenceStore, args) -> dict:
    return json.loads(store.masker.mask(json.dumps(args, ensure_ascii=False))) if isinstance(args, dict) else {"raw": store.masker.mask(str(args))}


def _problems(e: ValidationError) -> str:
    return "; ".join(f"{'.'.join(map(str, p['loc'])) or 'input'}: {p['msg']}" for p in e.errors()[:10])


def prompt_versions() -> dict[str, str]:
    return {n: hashlib.sha256(prompt(n).encode()).hexdigest()[:12] for n in ("investigator", "reviewer")}
