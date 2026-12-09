"""A scripted fake model for deterministic tests.

Each script step is either a ready ``Turn``-like spec or a callable that gets
the conversation so far and returns one. Helpers ``say`` and ``call`` build
steps tersely::

    FakeProvider([
        call("read_file", path="calc.py"),
        call("edit_file", path="calc.py", old="a - b", new="a + b"),
        say("Fixed."),
    ])
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from typing import Any, Callable

from .base import Message, OnEvent, Provider, StreamEvent, TextBlock, ToolUseBlock, Turn, Usage

_ids = itertools.count(1)


@dataclass
class Step:
    text: str = ""
    calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    stop_reason: str | None = None


def say(text: str) -> Step:
    return Step(text=text)


def call(name: str, text: str = "", **args: Any) -> Step:
    return Step(text=text, calls=[(name, args)])


def calls(*pairs: tuple[str, dict[str, Any]], text: str = "") -> Step:
    """Several tool calls in one turn (parallel tool use)."""
    return Step(text=text, calls=list(pairs))


ScriptItem = Step | Callable[[list[Message]], Step]


class ScriptExhausted(AssertionError):
    pass


class FakeProvider(Provider):
    name = "fake"
    model = "fake"

    def __init__(
        self,
        script: list[ScriptItem],
        prompt_tokens: Callable[[str, list[Message]], int] | None = None,
        model: str = "fake",
    ) -> None:
        """``prompt_tokens`` lets a test decide what the fake reports as the
        prompt size of each request (default: a flat 10)."""
        self.script = list(script)
        self.prompt_tokens = prompt_tokens
        self.model = model
        self.requests: list[list[Message]] = []  # what the loop sent, for assertions
        self.systems: list[str] = []

    def complete(self, system, messages, tools, on_event: OnEvent | None = None) -> Turn:
        self.requests.append(list(messages))
        self.systems.append(system)
        if not self.script:
            raise ScriptExhausted("the agent asked the fake model for more turns than scripted")
        item = self.script.pop(0)
        step = item(messages) if callable(item) else item
        content: list[Any] = []
        if step.text:
            content.append(TextBlock(step.text))
            if on_event:
                on_event(StreamEvent("text", text=step.text))
        for name, args in step.calls:
            content.append(ToolUseBlock(f"fake_{next(_ids)}", name, dict(args)))
            if on_event:
                on_event(StreamEvent("tool_use_start", tool_name=name))
        stop = step.stop_reason or ("tool_use" if step.calls else "end_turn")
        prompt = self.prompt_tokens(system, messages) if self.prompt_tokens else 10
        return Turn(Message("assistant", content), stop, Usage(input_tokens=prompt, output_tokens=5))  # type: ignore[arg-type]
