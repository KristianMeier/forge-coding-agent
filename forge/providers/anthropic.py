"""Anthropic adapter (Messages API, streaming, client-side tools).

Notes on the current API that shape this adapter:
- Assistant content is replayed exactly as returned (``Message.raw``). Recent
  models tie thinking blocks to the conversation, so the harness must be
  append-only and must not rebuild those blocks itself.
- Forced ``tool_choice`` (any/tool) is rejected on Sonnet 5.5, so we use auto.
- Thinking cannot be turned off on Sonnet 5.5; ``effort`` is the knob.
- ``eager_input_streaming`` streams large tool inputs (file bodies) as they are
  generated; the loop validates every input against its schema before running.
- ``fallbacks="default"`` re-runs a policy-declined request on the server's
  default fallback model inside the same call.
"""

from __future__ import annotations

from typing import Any

import anthropic

from .base import (
    MalformedToolInput,
    Message,
    OnEvent,
    Provider,
    ProviderError,
    StreamEvent,
    TextBlock,
    ToolResultBlock,
    ToolSpec,
    ToolUseBlock,
    Turn,
    Usage,
)

FALLBACK_BETA = "server-side-fallback-2026-07-01"

_STOP = {
    "end_turn": "end_turn",
    "stop_sequence": "end_turn",
    "tool_use": "tool_use",
    "max_tokens": "max_tokens",
    "model_context_window_exceeded": "max_tokens",
    "refusal": "refusal",
}


class AnthropicProvider(Provider):
    name = "anthropic"

    def __init__(
        self,
        model: str = "claude-sonnet-5-5",
        max_tokens: int = 64000,
        effort: str | None = "medium",
        fallbacks: bool = True,
        client: anthropic.Anthropic | None = None,
    ) -> None:
        self.model = model
        self.max_tokens = max_tokens
        self.effort = effort
        self.fallbacks = fallbacks
        self.client = client or anthropic.Anthropic()

    # -- conversion -------------------------------------------------------
    def _to_wire(self, messages: list[Message]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for m in messages:
            if m.role == "assistant" and m.raw is not None and m.raw_provider == self.name:
                out.append({"role": "assistant", "content": m.raw})
                continue
            blocks: list[dict[str, Any]] = []
            for b in m.content:
                if isinstance(b, TextBlock):
                    if b.text:
                        blocks.append({"type": "text", "text": b.text})
                elif isinstance(b, ToolUseBlock):
                    blocks.append({"type": "tool_use", "id": b.id, "name": b.name, "input": b.input})
                elif isinstance(b, ToolResultBlock):
                    blocks.append(
                        {
                            "type": "tool_result",
                            "tool_use_id": b.tool_use_id,
                            "content": b.content or "(no output)",
                            "is_error": b.is_error,
                        }
                    )
            out.append({"role": m.role, "content": blocks})
        return out

    def _tools(self, tools: list[ToolSpec]) -> list[dict[str, Any]]:
        return [
            {
                "name": t.name,
                "description": t.description,
                "input_schema": t.input_schema,
                "eager_input_streaming": True,
            }
            for t in tools
        ]

    # -- call -------------------------------------------------------------
    def complete(self, system, messages, tools, on_event: OnEvent | None = None) -> Turn:
        kwargs: dict[str, Any] = dict(
            model=self.model,
            max_tokens=self.max_tokens,
            system=system,
            messages=self._to_wire(messages),
            tools=self._tools(tools),
            # Automatic prompt caching: the growing transcript is a stable prefix.
            cache_control={"type": "ephemeral"},
        )
        if self.effort:
            kwargs["output_config"] = {"effort": self.effort}
        if self.fallbacks:
            kwargs["betas"] = [FALLBACK_BETA]
            kwargs["fallbacks"] = "default"

        try:
            with self.client.beta.messages.stream(**kwargs) as stream:
                for event in stream:
                    if on_event is None:
                        continue
                    if event.type == "text":
                        on_event(StreamEvent("text", text=event.text))
                    elif event.type == "content_block_start" and event.content_block.type == "tool_use":
                        on_event(StreamEvent("tool_use_start", tool_name=event.content_block.name))
                    elif event.type == "input_json":
                        on_event(StreamEvent("tool_input", text=event.partial_json))
                final = stream.get_final_message()
        except ValueError as e:
            # Eager input streaming: the SDK could not parse a tool input at all.
            # No tool_use_id exists to answer, so the loop re-issues the turn.
            raise MalformedToolInput(str(e)) from e
        except anthropic.APIStatusError as e:
            raise ProviderError(f"Anthropic API error {e.status_code}: {e.message}") from e
        except anthropic.APIConnectionError as e:
            raise ProviderError(f"Could not reach the Anthropic API: {e}") from e
        except TypeError as e:
            if "authentication" not in str(e):
                raise
            raise ProviderError(
                "No Anthropic credentials found. Run `ant auth login`, or set ANTHROPIC_API_KEY."
            ) from e

        content = []
        for b in final.content:
            if b.type == "text":
                content.append(TextBlock(b.text))
            elif b.type == "tool_use":
                content.append(ToolUseBlock(b.id, b.name, b.input if isinstance(b.input, dict) else {}))
        raw = [b.to_dict(mode="json", exclude_none=True) for b in final.content]
        u = final.usage
        usage = Usage(
            input_tokens=u.input_tokens or 0,
            output_tokens=u.output_tokens or 0,
            cache_read_input_tokens=getattr(u, "cache_read_input_tokens", 0) or 0,
            cache_creation_input_tokens=getattr(u, "cache_creation_input_tokens", 0) or 0,
        )
        return Turn(
            message=Message("assistant", content, raw=raw, raw_provider=self.name),
            stop_reason=_STOP.get(final.stop_reason or "", "other"),  # type: ignore[arg-type]
            usage=usage,
        )
