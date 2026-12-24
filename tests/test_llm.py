"""Exercise the real SDK client against a local server that speaks the API's stream format."""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from incident_agent.llm import ClaudeModel
from incident_agent.models import Review

seen = []


class Fake(BaseHTTPRequestHandler):
    def do_POST(self):
        seen.append((self.path, dict(self.headers), json.loads(self.rfile.read(int(self.headers["content-length"])))))
        events = [
            {"type": "message_start", "message": {"id": "msg_1", "type": "message", "role": "assistant", "model": "served-model", "content": [], "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 10, "output_tokens": 1, "cache_read_input_tokens": 5}}},
            {"type": "content_block_start", "index": 0, "content_block": {"type": "thinking", "thinking": "", "signature": ""}},
            {"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": "look first"}},
            {"type": "content_block_delta", "index": 0, "delta": {"type": "signature_delta", "signature": "sig"}},
            {"type": "content_block_stop", "index": 0},
            {"type": "content_block_start", "index": 1, "content_block": {"type": "tool_use", "id": "toolu_1", "name": "list_files", "input": {}}},
            {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": '{"a": 1}'}},
            {"type": "content_block_stop", "index": 1},
            {"type": "message_delta", "delta": {"stop_reason": "tool_use", "stop_sequence": None}, "usage": {"output_tokens": 7}},
            {"type": "message_stop"},
        ]
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("request-id", "req_1")
        self.end_headers()
        for e in events:
            self.wfile.write(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n".encode())

    def log_message(self, *a):
        pass


@pytest.fixture
def model(monkeypatch):
    server = HTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-value")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", f"http://127.0.0.1:{server.server_port}")
    seen.clear()
    yield ClaudeModel("some-model", "high")
    server.shutdown()


def test_turn_round_trip(model):
    messages = [{"role": "user", "content": "hi"}]
    t = model.call("sys", messages, tools=[{"name": "list_files", "description": "d", "input_schema": {"type": "object", "properties": {}}}])
    assert (t.stop_reason, t.thinking, t.model, t.request_id) == ("tool_use", "look first", "served-model", "req_1")
    assert (t.calls[0].name, t.calls[0].input) == ("list_files", {"a": 1})
    assert t.usage["output_tokens"] == 7 and t.usage["cache_read_input_tokens"] == 5
    messages += [{"role": "assistant", "content": t.content}, {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "toolu_1", "content": "ok"}]}]
    model.call("sys", messages, schema=Review.model_json_schema())
    body = seen[1][2]
    assert body["messages"][1]["content"][0]["signature"] == "sig"  # reasoning goes back unchanged
    assert body["output_config"]["format"]["type"] == "json_schema" and body["output_config"]["effort"] == "high"
    assert "temperature" not in body and body["fallbacks"] == "default"
    assert "server-side-fallback-2026-07-01" in seen[1][1].get("anthropic-beta", "")
