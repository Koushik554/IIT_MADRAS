"""Google Gemini behind the same interface as Claude, through the Interactions API.

The agent keeps its conversation in one neutral shape. This file translates it to Gemini's
steps and back. Gemini's own steps, including its signed reasoning, are returned unchanged.
"""

from __future__ import annotations

import os
import re
import sys
import time
from typing import Any

from .llm import MAX_TOKENS, ModelError, ToolCall, Turn

LEVELS = ("minimal", "low", "medium", "high", "xhigh")
SEED = 20261216
RATE_LIMIT_WAITS = 8  # a free key allows few requests a minute, so waiting is normal
LONGEST_WAIT = 120

# https://ai.google.dev/gemini-api/docs/api-errors
BLOCKED = {"safety", "recitation", "language", "prohibited_content", "spii", "blocklist", "content_blocked"}
BAD_OUTPUT = {"malformed_function_call", "malformed_tool_call", "unexpected_tool_call", "too_many_tool_calls", "missing_thought_signature"}


class GeminiModel:
    max_tokens = MAX_TOKENS
    seed: int | str = SEED

    def __init__(self, name: str, effort: str = "high") -> None:
        if effort not in LEVELS:
            raise ValueError(f"Gemini has no effort level {effort!r}; choose from {', '.join(LEVELS)}")
        if not (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")):
            raise ValueError("No Gemini key found. Create one at https://aistudio.google.com/apikey and set GEMINI_API_KEY.")
        from google import genai
        from google.genai import types

        self.name, self.effort = name, effort
        # 429 is left out: the SDK gives up after seconds, and per-minute limits need longer.
        retry = types.HttpRetryOptions(attempts=5, http_status_codes=[408, 500, 502, 503, 504])
        self.client = genai.Client(http_options=types.HttpOptions(timeout=600_000, retry_options=retry))

    def call(self, system: str, messages: list[dict], tools: list[dict] | None = None, schema: dict | None = None) -> Turn:
        request: dict[str, Any] = {
            "model": self.name,
            "store": False,
            "system_instruction": system,
            "input": to_steps(messages),
            "generation_config": {
                "max_output_tokens": self.max_tokens, "thinking_level": self.effort, "thinking_summaries": "auto", "seed": SEED,
            },
        }
        if tools:
            request["tools"] = [{"type": "function", "name": t["name"], "description": t["description"], "parameters": t["input_schema"]} for t in tools]
        if schema:
            request["response_format"] = {"type": "text", "mime_type": "application/json", "schema": schema}
        try:
            return self._turn(self._send(request))
        except _Unusable as e:
            return Turn(content=[], stop_reason=e.stop_reason, model=self.name)

    def _send(self, request: dict):
        for attempt in range(RATE_LIMIT_WAITS + 1):
            try:
                return self.client.interactions.create(**request)
            except Exception as e:
                status = getattr(e, "status_code", None)
                if status is None:
                    raise ModelError(f"Gemini could not be reached: {type(e).__name__}: {e}") from e
                code, message = _error(e)
                _raise_unusable(code)
                wait = _wait(e, message)
                if status != 429 or code == "quota_exceeded" or wait > LONGEST_WAIT or attempt == RATE_LIMIT_WAITS:
                    hint = " The free daily limit resets at midnight Pacific time." if code == "quota_exceeded" else ""
                    raise ModelError(f"Gemini refused the request ({status} {code}): {message}{hint}") from e
                print(f"Gemini rate limit reached; waiting {wait:.0f}s", file=sys.stderr, flush=True)
                time.sleep(wait)

    def _turn(self, r) -> Turn:
        steps = [s.model_dump(mode="json", by_alias=True, exclude_none=True) for s in r.steps or []]
        calls = [ToolCall(s["id"], s["name"], s["arguments"]) for s in steps if s["type"] == "function_call"]
        texts = [c["text"] for s in steps if s["type"] == "model_output" for c in s.get("content", []) if c.get("type") == "text"]
        thoughts = [c["text"] for s in steps if s["type"] == "thought" for c in s.get("summary", []) if c.get("type") == "text"]
        if r.status == "incomplete":
            stop = "max_tokens"
        elif r.status in ("completed", "requires_action"):
            stop = "tool_use" if calls else "end_turn"
        else:
            errors = r.errors or []
            for e in errors:
                _raise_unusable(_short(e.code))
            raise ModelError(f"Gemini ended with status {r.status}: {'; '.join(e.message or e.code or '' for e in errors) or 'no reason given'}")
        u = r.usage
        cached = (u and u.total_cached_tokens) or 0
        return Turn(
            content=steps,
            stop_reason=stop,
            text="\n".join(texts),
            final_text="".join(texts) if stop == "end_turn" else "",
            thinking="\n".join(thoughts),
            calls=calls,
            # Same meaning as for Claude: input excludes cached tokens, output includes reasoning.
            usage={
                "input_tokens": ((u and u.total_input_tokens) or 0) - cached,
                "output_tokens": ((u and u.total_output_tokens) or 0) + ((u and u.total_thought_tokens) or 0),
                "cache_read_input_tokens": cached,
                "cache_creation_input_tokens": 0,
            },
            model=str(r.model or self.name),
            request_id=r.id or "",
        )


def to_steps(messages: list[dict]) -> list[dict]:
    steps: list[dict] = []
    names: dict[str, str] = {}
    for m in messages:
        if m["role"] == "assistant":
            steps += m["content"]
            names |= {s["id"]: s["name"] for s in m["content"] if s["type"] == "function_call"}
            continue
        blocks = [{"type": "text", "text": m["content"]}] if isinstance(m["content"], str) else m["content"]
        for b in blocks:
            if b["type"] == "tool_result":
                result = {"type": "function_result", "call_id": b["tool_use_id"], "name": names[b["tool_use_id"]], "result": [{"type": "text", "text": b["content"]}]}
                steps.append(result | ({"is_error": True} if b.get("is_error") else {}))
            else:
                steps.append({"type": "user_input", "content": [{"type": "text", "text": b["text"]}]})
    return steps


class _Unusable(Exception):
    def __init__(self, stop_reason: str) -> None:
        self.stop_reason = stop_reason


def _short(code: Any) -> str:
    return str(code or "").rsplit("/", 1)[-1].lower()


def _raise_unusable(code: str) -> None:
    if code in BLOCKED:
        raise _Unusable("refusal")
    if code in BAD_OUTPUT:
        raise _Unusable("schema_enforcement_failed")


def _error(e: Exception) -> tuple[str, str]:
    body = getattr(e, "body", None)
    inner = body.get("error", body) if isinstance(body, dict) else {}
    inner = inner if isinstance(inner, dict) else {}
    return _short(inner.get("code")), str(inner.get("message") or e)


def _wait(e: Exception, message: str) -> float:
    header = getattr(getattr(e, "response", None), "headers", {}).get("retry-after", "")
    found = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*", header) or re.search(r"retry in (\d+(?:\.\d+)?)\s*s", message, re.I)
    return float(found[1]) + 1 if found else 60.0
