import json

import pytest

from incident_agent.llm import ToolCall, Turn


class Scripted:
    """Plays back turns. A turn may be a function of the messages so far."""

    name, effort, max_tokens, seed = "scripted", "none", 0, "none"

    def __init__(self, *turns, reviews=()):
        self.turns, self.reviews, self.seen, self.n = list(turns), list(reviews), [], 0

    def call(self, system, messages, tools=None, schema=None):
        self.seen.append([dict(m) for m in messages])
        if schema:
            r = self.reviews.pop(0) if self.reviews else ok_review()
            return r if isinstance(r, Turn) else Turn(content=[], stop_reason="end_turn", final_text=json.dumps(r), usage={"output_tokens": 1})
        t = self.turns.pop(0) if self.turns else Turn(content=[], stop_reason="end_turn")
        if isinstance(t, Turn):
            return t
        calls = []
        for name, args in t:
            self.n += 1
            calls.append(ToolCall(f"t{self.n}", name, args))
        return Turn(content=[{"type": "tool_use", "id": c.id, "name": c.name, "input": c.input} for c in calls], stop_reason="tool_use", calls=calls, usage={"output_tokens": 1}, model="scripted")


def ok_review(**kw):
    return {"claims": [{"claim": "c", "support": "supported", "problem": ""}], "stronger_alternative": "", "material_gap": "", "accept": True, **kw}


def make_folder(parent):
    """The simplest thing a judge might hand over: loose files."""
    root = parent / "case"
    root.mkdir()
    (root / "app.log").write_text("09:00 INFO started\n09:05 ERROR disk quota exceeded on vol-7\n", encoding="utf-8")
    (root / "changes.txt").write_text("08:55 quota for vol-7 lowered from 100 to 10\n", encoding="utf-8")
    return root


@pytest.fixture
def folder(tmp_path):
    return make_folder(tmp_path)
