"""The full-screen interface (textual).

One conversation per window: every message you send continues the same
session, like ``forge run --resume``. The agent runs in a worker thread; the
UI only ever touches widgets from the main thread (``call_from_thread``).

Keys: Enter sends, Esc stops the agent at the next safe point, Ctrl+Q quits.
Commands: /new, /undo, /sessions, /help, /quit.
"""

from __future__ import annotations

import json
import threading
from typing import TYPE_CHECKING, Any

from rich.markup import escape
from textual import work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Input, RichLog, Static

from ..agent.loop import AgentEvent, RunResult
from ..providers.base import Message, ProviderError
from ..session import undo_run

if TYPE_CHECKING:
    from ..cli import Workspace

HELP = (
    "Type a task and press Enter. Follow-ups continue the same session.\n"
    "Esc stops the agent after the current step. Ctrl+Q quits.\n"
    "/new  start a new session    /undo  revert the file edits of the last run\n"
    "/sessions  list sessions     /help  this text    /quit  leave"
)


class ApproveScreen(ModalScreen[bool]):
    """Yes/no for a tool call the policy wants confirmed."""

    BINDINGS = [Binding("y", "answer(True)", "Allow"), Binding("n", "answer(False)", "Deny"),
                Binding("escape", "answer(False)", "Deny")]
    DEFAULT_CSS = """
    ApproveScreen { align: center middle; }
    #dialog { width: 90%; max-width: 110; height: auto; max-height: 80%; padding: 1 2;
              border: thick $warning; background: $surface; }
    #reason { color: $warning; text-style: bold; margin-bottom: 1; }
    #call { height: auto; max-height: 20; overflow-y: auto; }
    #buttons { height: auto; margin-top: 1; }
    #buttons Button { margin-right: 2; }
    """

    def __init__(self, reason: str, call: str) -> None:
        super().__init__()
        self.reason, self.call = reason, call

    def compose(self) -> ComposeResult:
        with Vertical(id="dialog"):
            yield Static(escape(self.reason), id="reason")
            yield Static(escape(self.call), id="call")
            with Horizontal(id="buttons"):
                yield Button("Allow (y)", id="yes", variant="success")
                yield Button("Deny (n)", id="no", variant="error")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "yes")

    def action_answer(self, allowed: bool) -> None:
        self.dismiss(allowed)


class ForgeApp(App):
    TITLE = "forge"
    CSS = """
    #status { height: 1; background: $primary-background; color: $text-muted; padding: 0 1; }
    #log { height: 1fr; padding: 0 1; }
    #live { height: auto; max-height: 8; padding: 0 1; color: $text; }
    #context { height: 1; color: $text-muted; padding: 0 1; }
    #prompt { dock: bottom; }
    """
    BINDINGS = [Binding("escape", "stop", "Stop agent"), Binding("ctrl+q", "quit", "Quit")]

    def __init__(self, ws: "Workspace", resume: str | None = None) -> None:
        super().__init__()
        self.ws = ws
        self.session_id: str | None = None
        self.pending_resume = resume
        self.memory: list[Message] = []  # history when sessions are off (--no-session)
        self.agent = None
        self.busy = False
        self._text = ""
        self.last_result: RunResult | None = None

    # -- layout -----------------------------------------------------------
    def compose(self) -> ComposeResult:
        yield Static(escape(self.ws.status_line), id="status")
        yield RichLog(id="log", wrap=True, markup=True, highlight=False)
        yield Static("", id="live")
        yield Static("", id="context")
        yield Input(placeholder="What should forge do?  (/help)", id="prompt")

    def on_mount(self) -> None:
        self.log_line(f"[dim]{escape(HELP)}[/]")
        if self.pending_resume:
            self.log_line(f"[dim]your first message continues session '{escape(self.pending_resume)}'[/]")
        self.query_one("#prompt", Input).focus()

    # -- helpers (main thread) ----------------------------------------------
    def log_line(self, text: str) -> None:
        self.query_one("#log", RichLog).write(text)

    def flush_text(self) -> None:
        if self._text.strip():
            self.log_line(escape(self._text.rstrip()))
        self._text = ""
        self.query_one("#live", Static).update("")

    def set_context(self, text: str) -> None:
        self.query_one("#context", Static).update(text)

    # -- input --------------------------------------------------------------
    def on_input_submitted(self, event: Input.Submitted) -> None:
        text = event.value.strip()
        event.input.value = ""
        if not text:
            return
        if text.startswith("/"):
            self.command(text)
            return
        if self.busy:
            self.notify("forge is still working. Press Esc to stop it first.", severity="warning")
            return
        self.log_line(f"\n[bold]you>[/] {escape(text)}")
        self.busy = True
        self.run_task(text)

    def command(self, text: str) -> None:
        cmd = text.split()[0].lower()
        if cmd in ("/quit", "/exit"):
            self.exit()
        elif cmd == "/help":
            self.log_line(escape(HELP))
        elif self.busy:
            self.notify("wait for the agent to finish (or press Esc)", severity="warning")
        elif cmd == "/new":
            self.session_id, self.pending_resume, self.memory = None, None, []
            self.log_line("[dim]--- new session ---[/]")
            self.set_context("")
        elif cmd == "/undo":
            if self.ws.store is None or self.session_id is None:
                self.log_line("[yellow]nothing to undo in this window[/]")
                return
            r = undo_run(self.ws.store, self.session_id, self.ws.root)
            if r.run is None:
                self.log_line("nothing left to undo")
            else:
                for p in r.restored:
                    self.log_line(f"restored {escape(p)}")
                for p in r.deleted:
                    self.log_line(f"deleted {escape(p)}")
                self.log_line(f"[dim]undid run {r.run} (changes made through bash are not covered)[/]")
        elif cmd == "/sessions":
            if self.ws.store is None:
                self.log_line("[yellow]sessions are off (--no-session)[/]")
                return
            for s in self.ws.store.list(10):
                mark = "*" if s.id == self.session_id else " "
                self.log_line(f"{mark} {s.id}  {s.status:<10} runs {s.runs:<3} {escape(s.title[:60])}")
        else:
            self.log_line(f"[yellow]unknown command {escape(cmd)}[/] (try /help)")

    def action_stop(self) -> None:
        if self.agent is not None:
            self.agent.cancel()
            self.log_line("[yellow]stopping after the current step...[/]")

    # -- the agent (worker thread) -------------------------------------------
    @work(thread=True, exclusive=True, exit_on_error=False)
    def run_task(self, text: str) -> None:
        from ..cli import SetupError

        try:
            try:
                rec, history, stripped = self.ws.begin(text, self.session_id or self.pending_resume)
            except SetupError as e:
                self.call_from_thread(self.log_line, f"[red]{escape(str(e))}[/]")
                return
            self.pending_resume = None
            if rec is not None:
                if self.session_id != rec.session_id:
                    self.call_from_thread(self.log_line, f"[dim]session {rec.session_id} (run {rec.run})[/]")
                self.session_id = rec.session_id
            else:
                history = self.memory
            if stripped:
                self.call_from_thread(self.log_line, "[yellow]model or system prompt changed: earlier reasoning "
                                                     "blocks dropped, conversation kept[/]")
            agent = self.ws.make_agent(self.approve, on_event=self._event_from_thread, recorder=rec)
            self.agent = agent
            try:
                result = agent.run(text, history=history or None)
                self.ws.finish(rec, agent, result)
            except ProviderError as e:
                self.call_from_thread(self.log_line, f"[red]{escape(str(e))}[/]")
                return
            if rec is None:
                self.memory = list(agent.messages)
            self.last_result = result
            self.call_from_thread(self.show_result, result)
        finally:
            self.agent = None
            self.busy = False

    def _event_from_thread(self, ev: AgentEvent) -> None:
        self.call_from_thread(self.on_agent_event, ev)

    def approve(self, tool, args: dict[str, Any], reason: str) -> bool:
        """Called by the permission gate in the worker thread; blocks until the
        user answers the dialog (or the run is stopped)."""
        done = threading.Event()
        answer = [False]

        def on_answer(ok: bool | None) -> None:
            answer[0] = bool(ok)
            done.set()

        self.call_from_thread(self.flush_text)
        self.call_from_thread(self.push_screen, ApproveScreen(reason, tool.describe_call(args)), on_answer)
        while not done.wait(0.1):
            agent = self.agent
            if agent is not None and agent._cancel.is_set():
                return False
        return answer[0]

    # -- rendering (main thread) ----------------------------------------------
    def on_agent_event(self, ev: AgentEvent) -> None:
        d = ev.data
        if ev.kind == "text":
            self._text += d["text"]
            tail = "\n".join(self._text.rstrip().splitlines()[-6:])
            self.query_one("#live", Static).update(escape(tail))
            return
        self.flush_text()
        if ev.kind == "tool_call":
            args = json.dumps(d["input"], ensure_ascii=False)
            self.log_line(f"[bold cyan]> {d['name']}[/] [dim]{escape(args[:200])}[/]")
        elif ev.kind == "tool_result":
            lines = d["content"].splitlines() or [""]
            style = "red" if d["is_error"] else "dim"
            for line in lines[:6]:
                self.log_line(f"  [{style}]{escape(line[:200])}[/]")
            if len(lines) > 6:
                self.log_line(f"  [dim]... {len(lines) - 6} more lines[/]")
        elif ev.kind == "notice":
            self.log_line(f"[yellow]! {escape(d['text'])}[/]")
        elif ev.kind == "context":
            pct = d["tokens"] / max(d["budget"], 1)
            sid = f" | session {self.session_id}" if self.session_id else ""
            self.set_context(f"context ~{d['tokens']:,} / {d['budget']:,} tokens ({pct:.0%}){sid}")

    def show_result(self, r: RunResult) -> None:
        self.flush_text()
        color = {"done": "green", "max_turns": "yellow", "interrupted": "yellow"}.get(r.status, "red")
        u = r.usage
        tokens = u.input_tokens + u.cache_read_input_tokens + u.cache_creation_input_tokens
        self.log_line(f"[{color}]{r.status}[/] [dim]- {r.turns} turns, {r.tool_calls} tool calls, "
                      f"{tokens:,} in / {u.output_tokens:,} out, {r.seconds:.1f}s"
                      f"{f', ${u.cost:.4f}' if u.cost is not None else ''}"
                      f"{f', {r.compactions} compaction(s)' if r.compactions else ''}[/]")
        if r.error:
            self.log_line(f"[red]{escape(r.error)}[/]")
