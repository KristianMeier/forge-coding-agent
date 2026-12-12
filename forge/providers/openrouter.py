"""OpenRouter adapter: one key and one endpoint for models from many vendors.

OpenRouter speaks Chat Completions, so this builds on the OpenAI-compatible
adapter and adds what OpenRouter does differently (docs read 2026-12-12):

- ``usage.cost`` is the actual price of the request in USD. Reports use it
  instead of estimating from a price list.
- Reasoning models return ``reasoning_details``. They have to be sent back
  unchanged in the next request, or the model loses its train of thought
  between tool calls.
- Claude models only use the prompt cache when asked to (``cache_control``).
- The same model is served by many hosts. ``session_id`` keeps a conversation
  on one host, so its cache is hit. ``data_collection: deny`` skips hosts that
  store prompts or train on them, since the prompts contain the user's code.
"""

from __future__ import annotations

import os
import uuid
from typing import Any

import openai

from .base import Message
from .openai_compat import OpenAICompatProvider

BASE_URL = "https://openrouter.ai/api/v1"
DEFAULT_MODEL = "anthropic/claude-haiku-5.5"
# The part of each reasoning block that is streamed in pieces.
_STREAMED = {"reasoning.text": "text", "reasoning.summary": "summary"}


def merge_reasoning(parts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Join streamed fragments into whole blocks, in the order they came."""
    out: list[dict[str, Any]] = []
    for part in parts:
        field = _STREAMED.get(part.get("type", ""))
        last = out[-1] if out else None
        if field and last and last.get("type") == part["type"] and last.get("index") == part.get("index"):
            text = (last.get(field) or "") + (part.get(field) or "")
            last.update({k: v for k, v in part.items() if v is not None})  # the signature comes last
            last[field] = text
        else:
            out.append(dict(part))
    return out


class OpenRouterProvider(OpenAICompatProvider):
    name = "openrouter"
    label = "OpenRouter"

    def __init__(
        self,
        model: str = DEFAULT_MODEL,
        api_key: str | None = None,
        effort: str | None = "medium",
        data_collection: str = "deny",
        max_tokens: int = 16000,
        client: openai.OpenAI | None = None,
    ) -> None:
        key = api_key or os.environ.get("OPENROUTER_API_KEY")
        if client is None and not key:
            raise ValueError("no OpenRouter key found. Put OPENROUTER_API_KEY in .env (see .env.example)")
        super().__init__(model, max_tokens=max_tokens,
                         client=client or openai.OpenAI(base_url=BASE_URL, api_key=key, max_retries=8))  # waits about 40 s in all
        self.effort = effort
        self.data_collection = data_collection
        self.session_id = f"forge-{uuid.uuid4().hex}"

    def _extra(self) -> dict[str, Any]:
        body: dict[str, Any] = {
            "session_id": self.session_id,
            "provider": {"data_collection": self.data_collection, "require_parameters": True},
        }
        if self.effort:
            body["reasoning"] = {"effort": self.effort}
        if self.model.lstrip("~").startswith("anthropic/"):
            body["cache_control"] = {"type": "ephemeral"}
        return {"extra_body": body}

    def _assistant_extra(self, m: Message) -> dict[str, Any]:
        return dict(m.raw) if m.raw and m.raw_provider == self.name else {}

    def _raw(self, deltas: list[Any]) -> Any:
        parts = [p for d in deltas for p in (getattr(d, "reasoning_details", None) or [])]
        return {"reasoning_details": merge_reasoning(parts)} if parts else None

    def _hint(self, status: int) -> str:
        return {
            401: " Check OPENROUTER_API_KEY.",
            402: " The credits or the key's spending limit are used up: https://openrouter.ai/settings/credits",
            404: " If the model exists, no host fits the data rules. Free models often need --data-collection allow.",
            429: " Too many requests for this model right now. Free models have a low limit; wait, or use a paid one.",
        }.get(status, "")
