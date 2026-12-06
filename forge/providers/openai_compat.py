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


class OpenAICompatProvider(Provider):
    name = "openai"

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
            )
            text_parts: list[str] = []
            calls: dict[int, dict[str, str]] = {}
            finish = None
            usage = Usage()
            for chunk in stream:
                if chunk.usage:
                    usage = Usage(
                        input_tokens=chunk.usage.prompt_tokens or 0,
                        output_tokens=chunk.usage.completion_tokens or 0,
                    )
                if not chunk.choices:
                    continue
                choice = chunk.choices[0]
                delta = choice.delta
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
            raise ProviderError(f"OpenAI-compatible API error {e.status_code}: {e.message}") from e
        except openai.APIConnectionError as e:
            raise ProviderError(f"Could not reach the OpenAI-compatible endpoint: {e}") from e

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
        return Turn(Message("assistant", content), stop, usage)  # type: ignore[arg-type]
