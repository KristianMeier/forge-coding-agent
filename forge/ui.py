"""Simple rich renderer for `forge run` (the plain, script-friendly mode)."""

from __future__ import annotations

import json

from rich.console import Console
from rich.markup import escape

from .agent.loop import AgentEvent, RunResult


class RichRenderer:
    def __init__(self, console: Console | None = None, verbose: bool = False) -> None:
        self.console = console or Console(highlight=False)
        self.verbose = verbose
        self._in_text = False

    def _end_text(self) -> None:
        if self._in_text:
            self.console.print()
            self._in_text = False

    def __call__(self, ev: AgentEvent) -> None:
        c = self.console
        if ev.kind == "text":
            c.print(escape(ev.data["text"]), end="")
            self._in_text = True
        elif ev.kind == "tool_call":
            self._end_text()
            args = json.dumps(ev.data["input"], ensure_ascii=False)
            if len(args) > 160 and not self.verbose:
                args = args[:157] + "..."
            c.print(f"[bold cyan]> {ev.data['name']}[/] [dim]{escape(args)}[/]")
        elif ev.kind == "tool_result":
            lines = ev.data["content"].splitlines() or [""]
            shown = lines if self.verbose else lines[:6]
            style = "red" if ev.data["is_error"] else "dim"
            for line in shown:
                c.print(f"  [{style}]{escape(line[:200])}[/]")
            if len(shown) < len(lines):
                c.print(f"  [dim]... {len(lines) - len(shown)} more lines[/]")
        elif ev.kind == "context":
            if self.verbose:
                self._end_text()
                d = ev.data
                c.print(f"[dim]context ~{d['tokens']:,} / {d['budget']:,} tokens "
                        f"({d['tokens'] / max(d['budget'], 1):.0%}; compacts at {d['threshold']:,})[/]")
        elif ev.kind == "notice":
            self._end_text()
            c.print(f"[yellow]! {escape(ev.data['text'])}[/]")

    def summary(self, r: RunResult) -> None:
        self._end_text()
        color = {"done": "green", "max_turns": "yellow"}.get(r.status, "red")
        u = r.usage
        c = self.console
        c.print(
            f"\n[{color}]{r.status}[/] - {r.turns} turns, {r.tool_calls} tool calls, "
            f"{u.input_tokens + u.cache_read_input_tokens + u.cache_creation_input_tokens:,} in / "
            f"{u.output_tokens:,} out tokens (cache read {u.cache_read_input_tokens:,}), {r.seconds:.1f}s"
            + (f", ${u.cost:.4f}" if u.cost is not None else "")
        )
        if r.peak_context or r.compactions:
            c.print(f"[dim]largest prompt {r.peak_context:,} tokens, {r.compactions} compaction(s)[/]")
        if r.error:
            c.print(f"[red]{escape(r.error)}[/]")
