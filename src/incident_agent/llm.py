"""The model interface, and Claude behind it. Gemini is in gemini.py."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

DEFAULT_MODEL = "claude-opus-5-6"
MAX_TOKENS = 32_000


class ModelError(Exception):
    """The model could not answer. The message is written for the person running the agent."""


@dataclass
class ToolCall:
    id: str
    name: str
    input: Any


@dataclass
class Turn:
    content: list[Any]  # returned to the API unchanged on the next request
    stop_reason: str
    text: str = ""
    final_text: str = ""  # last text block: holds the JSON when a schema was requested
    thinking: str = ""
    calls: list[ToolCall] = field(default_factory=list)
    usage: dict[str, int] = field(default_factory=dict)
    model: str = ""
    request_id: str = ""


class Model(Protocol):
    name: str
    effort: str
    max_tokens: int
    seed: int | str

    def call(self, system: str, messages: list[dict], tools: list[dict] | None = None, schema: dict | None = None) -> Turn: ...


class ClaudeModel:
    max_tokens = MAX_TOKENS
    seed = "not supported by the model API"

    def __init__(self, name: str = DEFAULT_MODEL, effort: str = "high") -> None:
        import anthropic

        self.name, self.effort = name, effort
        self.client = anthropic.Anthropic(max_retries=4)

    def call(self, system: str, messages: list[dict], tools: list[dict] | None = None, schema: dict | None = None) -> Turn:
        output: dict[str, Any] = {"effort": self.effort}
        if schema:
            output["format"] = {"type": "json_schema", "schema": schema}
        extra = {"tools": tools} if tools else {}
        with self.client.beta.messages.stream(
            model=self.name,
            max_tokens=self.max_tokens,
            system=system,
            messages=messages,
            thinking={"type": "adaptive", "display": "summarized"},
            output_config=output,
            cache_control={"type": "ephemeral"},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            **extra,
        ) as stream:
            m = stream.get_final_message()
            request_id = stream.request_id
        u = m.usage
        return Turn(
            content=m.content,
            stop_reason=m.stop_reason or "",
            text="\n".join(b.text for b in m.content if b.type == "text"),
            final_text=next((b.text for b in reversed(m.content) if b.type == "text"), ""),
            thinking="\n".join(b.thinking for b in m.content if b.type == "thinking" and b.thinking),
            calls=[ToolCall(b.id, b.name, b.input) for b in m.content if b.type == "tool_use"],
            usage={
                "input_tokens": u.input_tokens,
                "output_tokens": u.output_tokens,
                "cache_read_input_tokens": u.cache_read_input_tokens or 0,
                "cache_creation_input_tokens": u.cache_creation_input_tokens or 0,
            },
            model=m.model,
            request_id=request_id or "",
        )


def create_model(name: str, effort: str = "high") -> Model:
    if name.startswith("gemini"):
        from .gemini import GeminiModel

        return GeminiModel(name, effort)
    return ClaudeModel(name, effort)
