"""Exercise Google's real SDK against a local server that answers like the Interactions API."""

import base64
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from conftest import ok_review
from incident_agent import gemini
from incident_agent.agent import Limits
from incident_agent.cli import investigate, main
from incident_agent.llm import ClaudeModel, ModelError, create_model
from incident_agent.models import Review

SIGNATURE = base64.b64encode(b"\xff\xfe signed").decode()
USAGE = {"total_input_tokens": 100, "total_cached_tokens": 40, "total_output_tokens": 7, "total_thought_tokens": 5, "total_tokens": 112}


def reply(*steps, status=None, **kw):
    calls = any(s["type"] == "function_call" for s in steps)
    return 200, {"id": "int_1", "object": "interaction", "model": "gemini-helium", "status": status or ("requires_action" if calls else "completed"), "steps": list(steps), "usage": USAGE, **kw}


def thought(text="look first"):
    return {"type": "thought", "signature": SIGNATURE, "summary": [{"type": "text", "text": text}]}


def call(name, args, id="c1"):
    return {"type": "function_call", "id": id, "name": name, "arguments": args}


def says(text):
    return {"type": "model_output", "content": [{"type": "text", "text": text}]}


def error(status, code, message="m", headers=()):
    return status, {"error": {"code": code, "message": message}}, dict(headers)


@pytest.fixture
def api(monkeypatch):
    class Api:
        replies, seen, waits = [], [], []

    Api.replies, Api.seen, Api.waits = [], [], []

    class Fake(BaseHTTPRequestHandler):
        def do_POST(self):
            Api.seen.append((self.path, {k.lower(): v for k, v in self.headers.items()}, json.loads(self.rfile.read(int(self.headers["content-length"])))))
            status, body, *headers = Api.replies.pop(0)
            data = json.dumps(body).encode()
            self.send_response(status)
            for k, v in {"content-type": "application/json", "content-length": str(len(data)), **(headers[0] if headers else {})}.items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *a):
            pass

    server = HTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "test-value")
    monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setattr(gemini.time, "sleep", Api.waits.append)
    yield Api
    server.shutdown()


TOOL = {"name": "list_files", "description": "d", "input_schema": {"type": "object", "properties": {"a": {"type": "integer"}}}}


def test_turn_round_trip(api):
    api.replies = [reply(thought(), call("list_files", {"a": 1})), reply(says('{"accept": true}'))]
    model = create_model("gemini-helium")
    messages = [{"role": "user", "content": "hi"}]
    t = model.call("sys", messages, tools=[TOOL])
    assert (t.stop_reason, t.thinking, t.model, t.request_id) == ("tool_use", "look first", "gemini-helium", "int_1")
    assert (t.calls[0].id, t.calls[0].name, t.calls[0].input) == ("c1", "list_files", {"a": 1})
    assert t.usage == {"input_tokens": 60, "output_tokens": 12, "cache_read_input_tokens": 40, "cache_creation_input_tokens": 0}

    messages += [{"role": "assistant", "content": t.content}, {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "c1", "content": "no such file", "is_error": True}, {"type": "text", "text": "hurry"}]}]
    t2 = model.call("sys", messages, schema=Review.model_json_schema())
    assert (t2.stop_reason, t2.final_text) == ("end_turn", '{"accept": true}')

    path, headers, first = api.seen[0]
    assert path.endswith("/interactions") and headers["x-goog-api-key"] == "test-value"
    assert first["store"] is False and first["system_instruction"] == "sys" and first["tools"][0]["parameters"] == TOOL["input_schema"]
    assert first["generation_config"] == {"max_output_tokens": 32000, "thinking_level": "high", "thinking_summaries": "auto", "seed": gemini.SEED}
    second = api.seen[1][2]
    assert second["input"][1:3] == [thought(), call("list_files", {"a": 1})]  # signed reasoning goes back unchanged
    assert second["input"][3] == {"type": "function_result", "call_id": "c1", "name": "list_files", "is_error": True, "result": [{"type": "text", "text": "no such file"}]}
    assert second["input"][4] == {"type": "user_input", "content": [{"type": "text", "text": "hurry"}]}
    assert second["response_format"]["schema"] == Review.model_json_schema()


def test_waits_for_the_minute_limit(api):
    api.replies = [error(429, "rate_limit_exceeded", headers={"retry-after": "7"}), error(429, "rate_limit_exceeded", "Please retry in 12.5s."),
                   error(429, "too_many_requests"), reply(says("ok"))]
    assert create_model("gemini-helium").call("s", [{"role": "user", "content": "x"}]).text == "ok"
    assert api.waits == [8, 13.5, 60]


@pytest.mark.parametrize("response,words", [
    (error(429, "quota_exceeded", "daily quota"), "midnight Pacific"),
    (error(429, "rate_limit_exceeded", headers={"retry-after": "40000"}), "429"),
    (error(401, "authentication", "bad key"), "bad key"),
    (error(404, "model_not_found", "no such model"), "no such model"),
    (reply(status="failed", errors=[{"code": "api_error", "message": "broke"}]), "broke"),
])
def test_stops_with_a_clear_message(api, response, words):
    api.replies = [response]
    with pytest.raises(ModelError, match=words):
        create_model("gemini-helium").call("s", [{"role": "user", "content": "x"}])
    assert not api.waits and len(api.seen) == 1


@pytest.mark.parametrize("response,stop", [
    (error(400, "prohibited_content"), "refusal"),
    (reply(status="failed", errors=[{"code": "malformed_function_call", "message": "m"}]), "schema_enforcement_failed"),
    (reply(says("half"), status="incomplete"), "max_tokens"),
])
def test_unusable_replies_use_the_agents_own_words(api, response, stop):
    api.replies = [response]
    assert create_model("gemini-helium").call("s", [{"role": "user", "content": "x"}]).stop_reason == stop


def test_whole_investigation(api, folder, tmp_path):
    from test_agent import HYPS, READ, TRIAGE, diagnosis

    def turn(*calls):
        return reply(thought(), *[call(n, a, f"c{i}") for i, (n, a) in enumerate(calls)])

    api.replies = [turn(*READ), turn(TRIAGE, HYPS), turn(diagnosis()), reply(says(json.dumps(ok_review())))]
    r = investigate("writes failing on vol-7", folder, tmp_path / "out", create_model("gemini-helium"), "case-1", limits=Limits())
    assert r["diagnosis"]["root_cause"]["statement"] == "The quota was lowered" and r["review"]["accept"]
    assert r["run"]["models_served"] == ["gemini-helium"] and r["run"]["seed"] == gemini.SEED
    assert r["run"]["usage"]["model_calls"] == 4


def test_choosing_a_model(monkeypatch, capsys, folder, tmp_path):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-value")
    assert isinstance(create_model("claude-opus-5-6"), ClaudeModel)
    monkeypatch.setenv("GEMINI_API_KEY", "test-value")
    with pytest.raises(ValueError, match="max"):
        create_model("gemini-helium", "max")
    monkeypatch.delenv("GEMINI_API_KEY")
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    assert main(["investigate", "--signal", "x", "--platform", str(folder), "--out", str(tmp_path / "o"), "--model", "gemini-helium"]) == 2
    assert "GEMINI_API_KEY" in capsys.readouterr().out
