"""The agent loop.

model turn -> run every requested tool -> send all results back -> repeat,
until the model answers without tool calls or a limit is hit. A tool can never
crash the loop: every failure becomes an ``is_error`` tool result.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Literal

from ..providers.base import (
    MalformedToolInput,
    Message,
    Provider,
    ProviderError,
    StreamEvent,
    TextBlock,
    ToolResultBlock,
    ToolUseBlock,
    Usage,
)
from ..tools.base import Tool, ToolContext, ToolError
from .context import COMPACT_PROMPT, ContextManager, default_budget, extract_summary, fallback_summary, resume_message


@dataclass
class Decision:
    allowed: bool
    reason: str = ""


# A gate decides whether a tool call may run (permissions, policy, user prompt).
Gate = Callable[[Tool, dict[str, Any]], Decision]


def allow_all(tool: Tool, args: dict[str, Any]) -> Decision:
    return Decision(True)


@dataclass
class AgentEvent:
    kind: Literal["text", "tool_call", "tool_result", "turn", "notice", "context"]
    data: dict[str, Any] = field(default_factory=dict)


Status = Literal["done", "max_turns", "refused", "error", "interrupted"]


@dataclass
class RunResult:
    status: Status
    final_text: str
    turns: int
    tool_calls: int
    usage: Usage
    seconds: float
    error: str = ""
    compactions: int = 0
    peak_context: int = 0  # largest prompt the provider reported, in tokens


class Agent:
    MAX_MALFORMED_RETRIES = 2
    MAX_CONTINUATIONS = 3

    def __init__(
        self,
        provider: Provider,
        tools: list[Tool],
        ctx: ToolContext,
        system: str,
        gate: Gate = allow_all,
        max_turns: int = 60,
        on_event: Callable[[AgentEvent], None] | None = None,
        context: ContextManager | None = None,
        on_message: Callable[[Message], None] | None = None,
        on_compact: Callable[["Agent"], None] | None = None,
    ) -> None:
        self.provider = provider
        self.tools = {t.name: t for t in tools}
        self.ctx = ctx
        self.system = system
        self.gate = gate
        self.max_turns = max_turns
        self.on_event = on_event or (lambda e: None)
        self.context = context or ContextManager(default_budget(provider.model))
        self.messages: list[Message] = []
        self.usage = Usage()
        self.tool_calls = 0
        self.task = ""
        # Persistence hooks (the session recorder): every appended message, and
        # the moment right before a compaction replaces the history.
        self.on_message = on_message or (lambda m: None)
        self.on_compact = on_compact or (lambda a: None)
        self._cancel = threading.Event()

    def cancel(self) -> None:
        """Ask a running ``run`` (in another thread, e.g. the TUI) to stop at
        the next safe point: before the next model call or tool call."""
        self._cancel.set()

    # ------------------------------------------------------------------
    def _emit(self, kind, **data) -> None:
        self.on_event(AgentEvent(kind, data))

    def _stream(self, ev: StreamEvent) -> None:
        if ev.kind == "text":
            self._emit("text", text=ev.text)

    def _append(self, msg: Message, at_least: int = 0) -> None:
        self.messages.append(msg)
        self.context.count(msg, at_least)
        self.on_message(msg)

    def message_tokens(self) -> list[tuple[str, int, bool]]:
        """(role, tokens, measured) for every message in the current history."""
        return [(m.role, (c := self.context.count(m)).tokens, c.measured) for m in self.messages]

    def run(self, task: str, history: list[Message] | None = None) -> RunResult:
        """Run ``task``. With ``history`` (a resumed session), the task is a
        follow-up instruction appended to that conversation."""
        start = time.monotonic()
        self.task = task
        self._cancel.clear()
        if history:
            self.messages = list(history)
            for m in self.messages:
                self.context.count(m)
            if self.messages[-1].role == "user":
                # The last user message was never answered (the run stopped
                # after tool results): add the new instruction to it. The store
                # keeps it as its own row and merges the two when loading.
                last = self.messages.pop()
                self.messages.append(Message("user", [*last.content, TextBlock(task)]))
                self.context.count(self.messages[-1])
                self.on_message(Message("user", [TextBlock(task)]))
            else:
                self._append(Message("user", [TextBlock(task)]))
        else:
            self._append(Message("user", [TextBlock(task)]))
        specs = [t.spec() for t in self.tools.values()]
        malformed = continuations = 0
        turns = 0

        def result(status: Status, text: str = "", error: str = "") -> RunResult:
            return RunResult(status, text, turns, self.tool_calls, self.usage, time.monotonic() - start, error,
                             self.context.compactions, self.context.peak)

        while turns < self.max_turns:
            if self._cancel.is_set():
                return result("interrupted")
            turns += 1
            self._emit("turn", n=turns)
            if self.context.should_compact(self.messages, self.system, specs):
                try:
                    self._compact(specs)
                except KeyboardInterrupt:
                    return result("interrupted")
            sent = list(self.messages)
            try:
                turn = self.provider.complete(self.system, sent, specs, on_event=self._stream)
            except MalformedToolInput as e:
                malformed += 1
                if malformed > self.MAX_MALFORMED_RETRIES:
                    return result("error", error=f"model kept emitting unparseable tool input: {e}")
                self._emit("notice", text="model sent unparseable tool input; retrying the turn")
                continue
            except ProviderError as e:
                return result("error", error=str(e))
            except KeyboardInterrupt:
                return result("interrupted")
            malformed = 0
            self.context.record_request(sent, turn.usage)
            self._append(turn.message, at_least=turn.usage.output_tokens)
            self.usage += turn.usage
            self._emit("context", tokens=self.context.projected(self.messages), budget=self.context.budget,
                       threshold=self.context.threshold)

            if turn.stop_reason == "refusal":
                return result("refused", turn.message.text, "the model declined the request")

            uses = turn.message.tool_uses
            if not uses:
                if turn.stop_reason == "max_tokens" and continuations < self.MAX_CONTINUATIONS:
                    continuations += 1
                    self._append(Message("user", [TextBlock("Your reply was cut off. Continue where you stopped.")]))
                    continue
                return result("done", turn.message.text)

            if turn.stop_reason == "max_tokens":
                # A truncated tool input can parse as a valid-looking partial object: never run it.
                results = [
                    ToolResultBlock(u.id, "Not run: your output hit the token limit and this tool input was "
                                    "truncated. Send a smaller change (e.g. several edit_file calls).", True)
                    for u in uses
                ]
            else:
                try:
                    # Every tool_use needs a result, also the ones skipped after a cancel.
                    results = [ToolResultBlock(u.id, "cancelled by the user", True) if self._cancel.is_set()
                               else self._run_tool(u) for u in uses]
                except KeyboardInterrupt:
                    results = [ToolResultBlock(u.id, "interrupted by the user", True) for u in uses]
                    self._append(Message("user", results))
                    return result("interrupted")
            # All results for one assistant turn go back in a single user message.
            self._append(Message("user", results))

        return result("max_turns", error=f"stopped after {self.max_turns} turns")

    # ------------------------------------------------------------------
    def _compact(self, specs) -> None:
        """Summarize the history and continue from one message (see context.py).

        The summary request is the normal conversation plus one instruction,
        appended to the last user message, so it reuses the prompt cache and
        keeps every replayed thinking block valid."""
        before = self.context.projected(self.messages, self.system, specs)
        last = self.messages[-1]
        request = self.messages[:-1] + [Message("user", [*last.content, TextBlock(COMPACT_PROMPT)])]
        self._emit("notice", text=f"context at ~{before:,} tokens (budget {self.context.budget:,}); compacting")
        summary = None
        try:
            turn = self.provider.complete(self.system, request, specs)
            self.usage += turn.usage
            if not turn.message.tool_uses and turn.stop_reason != "refusal":
                summary = extract_summary(turn.message.text)
        except ProviderError as e:
            self._emit("notice", text=f"summary request failed ({e}); using an automatic record instead")
        if summary is None:
            summary = fallback_summary(self.messages)
        todos = list(getattr(self.ctx, "todos", None) or [])
        self.on_compact(self)
        self.messages = []
        self.context.reset()
        self._append(resume_message(self.task, summary, todos))
        after = self.context.projected(self.messages, self.system, specs)
        self._emit("notice", text=f"compacted: ~{before:,} -> ~{after:,} tokens")

    def _run_tool(self, use: ToolUseBlock) -> ToolResultBlock:
        self.tool_calls += 1
        tool = self.tools.get(use.name)
        self._emit("tool_call", id=use.id, name=use.name, input=use.input)
        if tool is None:
            content, is_error = f"unknown tool '{use.name}'. Available: {', '.join(self.tools)}", True
        else:
            try:
                tool.validate(use.input)
                decision = self.gate(tool, use.input)
                if not decision.allowed:
                    raise ToolError(f"not allowed: {decision.reason or 'denied'}")
                content, is_error = tool.execute(use.input, self.ctx), False
            except ToolError as e:
                content, is_error = str(e), True
            except Exception as e:  # noqa: BLE001 - a tool bug must never kill the loop
                content, is_error = f"internal error in {use.name}: {type(e).__name__}: {e}", True
        content = self.context.fit_tool_result(content)
        self._emit("tool_result", id=use.id, name=use.name, content=content, is_error=is_error)
        return ToolResultBlock(use.id, content, is_error)
