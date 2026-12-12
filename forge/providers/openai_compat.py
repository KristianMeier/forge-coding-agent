"""OpenAI-compatible adapter (Chat Completions with tools, streaming).

Works with anything that speaks the Chat Completions wire format: Ollama
(``http://localhost:11434/v1``), LM Studio, vLLM, LiteLLM and other gateways.
"""

from __future__ import annotations

import json
import os
from typing import Any

import openai

from .base import (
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

_STOP = {"stop": "end_turn", "tool_calls": "tool_use", "length": "max_tokens", "content_filter": "refusal"}


def _usage(u: Any) -> Usage:
    """``prompt_tokens`` includes cached tokens; forge counts them separately."""
    details = u.prompt_tokens_details
    read = (getattr(details, "cached_tokens", None) or 0) if details else 0
    write = (getattr(details, "cache_write_tokens", None) or 0) if details else 0
    return Usage(
        input_tokens=max(0, (u.prompt_tokens or 0) - read - write),
        output_tokens=u.completion_tokens or 0,
        cache_read_input_tokens=read,
        cache_creation_input_tokens=write,
        cost=getattr(u, "cost", None),  # OpenRouter reports the price of the request
    )


class OpenAICompatProvider(Provider):
    name = "openai"
    label = "OpenAI-compatible"  # used in error messages

    def __init__(
        self,
        model: str,
        base_url: str | None = None,
        api_key: str | None = None,
        max_tokens: int = 16000,
        client: openai.OpenAI | None = None,
    ) -> None:
        self.model = model
        self.max_tokens = max_tokens
        self.client = client or openai.OpenAI(
            base_url=base_url or os.environ.get("OPENAI_BASE_URL"),
            # Local servers such as Ollama ignore the key but the SDK wants one.
            api_key=api_key or os.environ.get("OPENAI_API_KEY") or "not-needed",
        )

    # -- what a gateway can add (see openrouter.py) ----------------------------
    def _extra(self) -> dict[str, Any]:
        """Extra arguments for the request."""
        return {}

    def _assistant_extra(self, m: Message) -> dict[str, Any]:
        """Extra fields on an assistant message that is sent back."""
        return {}

    def _raw(self, deltas: list[Any]) -> Any:
        """Vendor data from the stream that must be kept with the message."""
        return None

    def _hint(self, status: int) -> str:
        return ""

    def _to_wire(self, system: str, messages: list[Message]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = [{"role": "system", "content": system}]
        for m in messages:
            if m.role == "assistant":
                msg: dict[str, Any] = {"role": "assistant", "content": m.text or None}
                calls = [
                    {
                        "id": b.id,
                        "type": "function",
                        "function": {"name": b.name, "arguments": json.dumps(b.input)},
                    }
                    for b in m.tool_uses
                ]
                if calls:
                    msg["tool_calls"] = calls
                msg.update(self._assistant_extra(m))
                out.append(msg)
                continue
            texts = []
            for b in m.content:
                if isinstance(b, ToolResultBlock):
                    content = b.content or "(no output)"
                    if b.is_error:
                        content = "ERROR: " + content
                    out.append({"role": "tool", "tool_call_id": b.tool_use_id, "content": content})
                elif isinstance(b, TextBlock):
                    texts.append(b.text)
            if texts:
                out.append({"role": "user", "content": "\n".join(texts)})
        return out

    def complete(self, system, messages, tools: list[ToolSpec], on_event: OnEvent | None = None) -> Turn:
        try:
            stream = self.client.chat.completions.create(
                model=self.model,
                messages=self._to_wire(system, messages),
                tools=[
                    {
                        "type": "function",
                        "function": {"name": t.name, "description": t.description, "parameters": t.input_schema},
                    }
                    for t in tools
                ],
                max_tokens=self.max_tokens,
                stream=True,
                stream_options={"include_usage": True},
                **self._extra(),
            )
            text_parts: list[str] = []
            calls: dict[int, dict[str, str]] = {}
            deltas: list[Any] = []
            finish = None
            usage = Usage()
            for chunk in stream:
                if chunk.usage:
                    usage = _usage(chunk.usage)
                if not chunk.choices:
                    continue
                choice = chunk.choices[0]
                delta = choice.delta
                deltas.append(delta)
                if delta.content:
                    text_parts.append(delta.content)
                    if on_event:
                        on_event(StreamEvent("text", text=delta.content))
                for tc in delta.tool_calls or []:
                    slot = calls.setdefault(tc.index, {"id": "", "name": "", "args": ""})
                    if tc.id:
                        slot["id"] = tc.id
                    if tc.function and tc.function.name:
                        slot["name"] += tc.function.name
                        if on_event:
                            on_event(StreamEvent("tool_use_start", tool_name=slot["name"]))
                    if tc.function and tc.function.arguments:
                        slot["args"] += tc.function.arguments
                        if on_event:
                            on_event(StreamEvent("tool_input", text=tc.function.arguments))
                if choice.finish_reason:
                    finish = choice.finish_reason
        except openai.APIStatusError as e:
            raise ProviderError(
                f"{self.label} API error {e.status_code}: {e.message}{self._hint(e.status_code)}") from e
        except openai.APIConnectionError as e:
            raise ProviderError(f"Could not reach the {self.label} endpoint: {e}") from e
        except openai.APIError as e:  # an error sent in the middle of the stream
            raise ProviderError(f"{self.label} stream failed: {e.message}") from e
        if finish == "error":
            raise ProviderError(f"{self.label} stream failed: the model's host stopped with an error")

        content: list[Any] = []
        if text_parts:
            content.append(TextBlock("".join(text_parts)))
        for i in sorted(calls):
            c = calls[i]
            try:
                args = json.loads(c["args"]) if c["args"].strip() else {}
            except json.JSONDecodeError:
                # Hand the raw text to the loop; schema validation turns it into
                # an error result the model can correct.
                args = {"__invalid_json__": c["args"]}
            content.append(ToolUseBlock(c["id"] or f"call_{i}", c["name"], args if isinstance(args, dict) else {}))
        stop = _STOP.get(finish or "", "other")
        if content and any(isinstance(b, ToolUseBlock) for b in content) and stop == "end_turn":
            stop = "tool_use"  # some servers report "stop" even when calling tools
        raw = self._raw(deltas)
        message = Message("assistant", content, raw=raw, raw_provider=self.name if raw is not None else None)
        return Turn(message, stop, usage)  # type: ignore[arg-type]
