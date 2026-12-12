"""Provider-neutral message types and the Provider interface.

Every model adapter translates between these types and its own wire format.
The agent loop only ever sees these types, which is what lets the same loop run
against Anthropic, an OpenAI-compatible gateway, or a scripted fake model.
"""

from __future__ import annotations

import abc
from dataclasses import dataclass, field
from typing import Any, Callable, Literal

Role = Literal["user", "assistant"]


@dataclass
class TextBlock:
    text: str
    type: Literal["text"] = "text"


@dataclass
class ToolUseBlock:
    id: str
    name: str
    input: dict[str, Any]
    type: Literal["tool_use"] = "tool_use"


@dataclass
class ToolResultBlock:
    tool_use_id: str
    content: str
    is_error: bool = False
    type: Literal["tool_result"] = "tool_result"


Block = TextBlock | ToolUseBlock | ToolResultBlock


@dataclass
class Message:
    role: Role
    content: list[Block]
    # Provider-specific raw content for assistant turns. Anthropic requires its
    # own blocks (thinking, fallback, ...) to be sent back byte-for-byte, so the
    # adapter stashes them here and replays them when the same provider is used.
    raw: Any = None
    raw_provider: str | None = None

    @property
    def text(self) -> str:
        return "".join(b.text for b in self.content if isinstance(b, TextBlock))

    @property
    def tool_uses(self) -> list[ToolUseBlock]:
        return [b for b in self.content if isinstance(b, ToolUseBlock)]


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_input_tokens: int = 0
    cache_creation_input_tokens: int = 0
    cost: float | None = None  # USD, when the provider reports it

    def __iadd__(self, other: "Usage") -> "Usage":
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
        self.cache_read_input_tokens += other.cache_read_input_tokens
        self.cache_creation_input_tokens += other.cache_creation_input_tokens
        if other.cost is not None:
            self.cost = (self.cost or 0.0) + other.cost
        return self


StopReason = Literal["end_turn", "tool_use", "max_tokens", "refusal", "error", "other"]


@dataclass
class Turn:
    """One complete assistant response."""

    message: Message
    stop_reason: StopReason
    usage: Usage = field(default_factory=Usage)


@dataclass
class ToolSpec:
    name: str
    description: str
    input_schema: dict[str, Any]


@dataclass
class StreamEvent:
    """Incremental output while a turn is generated (for the UI)."""

    kind: Literal["text", "tool_use_start", "tool_input"]
    text: str = ""
    tool_name: str = ""


OnEvent = Callable[[StreamEvent], None]


class ProviderError(RuntimeError):
    """A model call failed in a way the loop cannot recover from."""


class MalformedToolInput(ProviderError):
    """The model emitted tool-input JSON that could not be parsed at all.
    The loop re-issues the turn (bounded) instead of giving up."""


class Provider(abc.ABC):
    name: str = "provider"
    model: str = ""

    @abc.abstractmethod
    def complete(
        self,
        system: str,
        messages: list[Message],
        tools: list[ToolSpec],
        on_event: OnEvent | None = None,
    ) -> Turn:
        """Stream one assistant turn, calling on_event for partial output,
        and return the complete turn."""
