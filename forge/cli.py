"""Command-line entry point: `forge run "task"`, `forge sessions`, `forge show`, `forge undo`."""

from __future__ import annotations

import argparse
import datetime as dt
import sys
from pathlib import Path
from typing import Any

from rich.console import Console
from rich.markup import escape
from rich.prompt import Confirm

from .agent.context import ContextManager, default_budget
from .agent.loop import Agent
from .agent.prompts import build_system_prompt
from .providers import ProviderError, make_provider
from .sandbox.base import Executor
from .sandbox.docker import DEFAULT_IMAGE, DockerExecutor, docker_available
from .sandbox.local import LocalExecutor
from .session import SessionNotFound, SessionStore, begin_run, undo_run
from .sandbox.policy import Mode, PermissionGate, deny_without_terminal, load_policy, load_toml, user_config_path
from .tools import Tool, ToolContext, default_tools
from .ui import RichRenderer


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="forge", description="A measured coding agent.")
    sub = p.add_subparsers(dest="command")

    run = sub.add_parser("run", help="run one task")
    run.add_argument("task", help="what the agent should do")
    run.add_argument("--repo", default=".", help="repository root (default: current directory)")
    run.add_argument("--provider", default="anthropic", choices=["anthropic", "openai", "ollama"])
    run.add_argument("--model", default=None, help="model id (default: claude-sonnet-5-5 for anthropic)")
    run.add_argument("--base-url", default=None, help="endpoint for the OpenAI-compatible provider")
    run.add_argument("--effort", default="medium", choices=["low", "medium", "high", "xhigh", "max"],
                     help="Anthropic effort level")
    run.add_argument("--mode", default=None, choices=[m.value for m in Mode],
                     help="ask: confirm edits and commands; auto-edit: confirm commands; auto: allow all "
                          "in the sandbox (policy rules still ask). Default from config, else ask")
    run.add_argument("--sandbox", default="docker", choices=["docker", "none"],
                     help="where bash runs. 'none' runs on the host with no isolation")
    run.add_argument("--image", default=None, help=f"sandbox image (default {DEFAULT_IMAGE})")
    run.add_argument("--network", action="store_true", help="give the sandbox network access (off by default)")
    run.add_argument("--max-turns", type=int, default=60)
    run.add_argument("--context-budget", type=int, default=None,
                     help="tokens the conversation may use before it is compacted "
                          "(default: 200,000, or 100,000 for claude-haiku-5-5, capped at the model's window)")
    run.add_argument("--compact-at", type=float, default=0.8,
                     help="compact when the context passes this fraction of the budget (default 0.8)")
    run.add_argument("--resume", metavar="SESSION", default=None,
                     help="continue a stored session ('last' or an id prefix) with TASK as the follow-up")
    run.add_argument("--no-session", action="store_true", help="do not store this run in .forge/sessions.db")
    run.add_argument("-v", "--verbose", action="store_true", help="show full tool output")

    ls = sub.add_parser("sessions", help="list stored sessions in a repository")
    ls.add_argument("--repo", default=".")
    ls.add_argument("-n", type=int, default=20, help="how many (default 20)")

    show = sub.add_parser("show", help="print a stored session with token counts per message")
    show.add_argument("session", nargs="?", default="last")
    show.add_argument("--repo", default=".")
    show.add_argument("-v", "--verbose", action="store_true", help="show full message content")

    undo = sub.add_parser("undo", help="restore the files the latest run of a session wrote")
    undo.add_argument("session", nargs="?", default="last")
    undo.add_argument("--repo", default=".")
    undo.add_argument("--run", type=int, default=None, help="undo this run number instead of the latest")
    return p


def make_approver(console: Console):
    """Ask on the terminal; with no terminal (scripts, CI) everything that needs asking is denied."""
    if not sys.stdin.isatty():
        return deny_without_terminal

    def approve(tool: Tool, args: dict[str, Any], reason: str) -> bool:
        console.print(f"\n[bold yellow]? {escape(reason)}[/]")
        console.print(escape(tool.describe_call(args)))
        return Confirm.ask("Allow?", default=False, console=console)

    return approve


def make_executor(args: argparse.Namespace, root: Path, sandbox_cfg: dict[str, Any], console: Console) -> Executor | None:
    if args.sandbox == "none":
        console.print("[yellow]! --sandbox none: commands run directly on this machine with no isolation[/]")
        return LocalExecutor(root)
    if not docker_available():
        console.print(
            "[red]forge: Docker is not running.[/] Start Docker (or Rancher Desktop) and try again, "
            "or pass --sandbox none to run commands on the host without isolation."
        )
        return None
    return DockerExecutor(
        root,
        image=args.image or sandbox_cfg.get("image", DEFAULT_IMAGE),
        network=args.network or bool(sandbox_cfg.get("network", False)),
    )


def cmd_run(args: argparse.Namespace) -> int:
    console = Console(highlight=False)
    root = Path(args.repo).resolve()
    if not root.is_dir():
        print(f"forge: {root} is not a directory", file=sys.stderr)
        return 2
    kwargs = {}
    if args.provider == "anthropic":
        kwargs["effort"] = args.effort
    elif args.base_url:
        kwargs["base_url"] = args.base_url
    try:
        provider = make_provider(args.provider, args.model, **kwargs)
        policy = load_policy(root, mode=args.mode)
    except (ValueError, OSError) as e:
        print(f"forge: {e}", file=sys.stderr)
        return 2

    sandbox_cfg = load_toml(user_config_path()).get("sandbox", {})
    executor = make_executor(args, root, sandbox_cfg, console)
    if executor is None:
        return 2

    ctx = ToolContext(root=root, executor=executor)
    renderer = RichRenderer(console=console, verbose=args.verbose)
    console.print(f"[dim]forge | {provider.name}/{provider.model} | mode {policy.mode.value} | "
                  f"sandbox {executor.name}{' +net' if executor.network else ''}[/]")
    budget = args.context_budget or default_budget(provider.model)
    system = build_system_prompt(root, sandbox=executor.name, network=executor.network)
    store = recorder = None
    history: list = []
    if not args.no_session:
        store = SessionStore.for_repo(root)
        try:
            recorder, history, stripped = begin_run(store, root, args.task, provider.name, provider.model, system,
                                                    resume=args.resume)
        except SessionNotFound as e:
            print(f"forge: {e}", file=sys.stderr)
            executor.close()
            store.close()
            return 2
        ctx.before_write = recorder.before_write
        label = "resumed" if args.resume else "session"
        console.print(f"[dim]{label} {recorder.session_id} (run {recorder.run})[/]")
        if stripped:
            console.print("[yellow]! model, provider or system prompt changed since the last run: earlier "
                          "reasoning blocks are dropped, the conversation itself is kept[/]")
    elif args.resume:
        print("forge: --resume needs the session store; drop --no-session", file=sys.stderr)
        executor.close()
        return 2
    agent = Agent(
        provider,
        default_tools(),
        ctx,
        system=system,
        gate=PermissionGate(policy, root, make_approver(console)),
        max_turns=args.max_turns,
        on_event=renderer,
        context=ContextManager(budget, compact_at=args.compact_at),
        on_message=recorder.on_message if recorder else None,
        on_compact=recorder.on_compact if recorder else None,
    )
    try:
        result = agent.run(args.task, history=history or None)
    except ProviderError as e:
        print(f"forge: {e}", file=sys.stderr)
        return 1
    finally:
        executor.close()
    if store is not None and recorder is not None:
        recorder.sync_tokens(agent)
        store.finish_run(recorder.session_id, result)
        store.close()
    renderer.summary(result)
    if recorder is not None:
        console.print(f"[dim]continue with: forge run --resume {recorder.session_id} \"...\"; "
                      f"revert file edits with: forge undo {recorder.session_id}[/]")
    return 0 if result.status == "done" else 1


def _open_store(repo: str) -> SessionStore | None:
    db = Path(repo).resolve() / ".forge" / "sessions.db"
    if not db.exists():
        print(f"forge: no sessions stored in {db.parent.parent}", file=sys.stderr)
        return None
    return SessionStore(db)


def _when(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")


def cmd_sessions(args: argparse.Namespace) -> int:
    store = _open_store(args.repo)
    if store is None:
        return 1
    console = Console(highlight=False)
    with store:
        for s in store.list(args.n):
            tokens = s.input_tokens + s.cache_read_tokens + s.cache_write_tokens
            console.print(f"[bold]{s.id}[/]  {_when(s.updated)}  {s.status:<10} runs {s.runs:<3} "
                          f"turns {s.turns:<4} {tokens:>10,} in / {s.output_tokens:>8,} out  "
                          f"{s.model}  [dim]{escape(s.title[:60])}[/]")
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    store = _open_store(args.repo)
    if store is None:
        return 1
    console = Console(highlight=False)
    with store:
        try:
            sid = store.resolve(args.session)
        except SessionNotFound as e:
            print(f"forge: {e}", file=sys.stderr)
            return 2
        info = store.info(sid)
        console.print(f"[bold]{info.id}[/] {escape(info.title)}\n[dim]{info.provider}/{info.model}, "
                      f"{info.runs} run(s), {info.turns} turns, {info.compactions} compaction(s), "
                      f"status {info.status}[/]")
        epoch = 0
        for sm in store.messages(sid):
            if sm.epoch != epoch:
                epoch = sm.epoch
                if epoch > 1:
                    console.print("[yellow]--- compacted; the model continued from the summary below ---[/]")
            tokens = "?" if sm.tokens is None else f"{sm.tokens:,}{'' if sm.measured else '~'}"
            parts = []
            for b in sm.message.content:
                if b.type == "text":
                    parts.append(b.text)
                elif b.type == "tool_use":
                    parts.append(f"> {b.name} {b.input}")
                else:
                    parts.append(("ERROR " if b.is_error else "") + f"< {b.content}")
            body = "\n".join(parts)
            if not args.verbose and len(body) > 300:
                body = body[:297] + "..."
            console.print(f"[cyan]#{sm.seq} {sm.message.role}[/] [dim]run {sm.run}, {tokens} tokens[/]")
            console.print(escape(body))
    console.print("[dim]~ = estimate; other counts are measured from the provider's usage[/]")
    return 0


def cmd_undo(args: argparse.Namespace) -> int:
    store = _open_store(args.repo)
    if store is None:
        return 1
    console = Console(highlight=False)
    with store:
        try:
            sid = store.resolve(args.session)
        except SessionNotFound as e:
            print(f"forge: {e}", file=sys.stderr)
            return 2
        r = undo_run(store, sid, Path(args.repo), args.run)
    if r.run is None:
        console.print("nothing to undo")
        return 0
    for p in r.restored:
        console.print(f"restored {p}")
    for p in r.deleted:
        console.print(f"deleted  {p} (created in that run)")
    for p in r.skipped:
        console.print(f"[red]skipped  {p} (outside the repository)[/]")
    console.print(f"[dim]undid run {r.run} of session {sid}. Changes made through bash are not covered.[/]")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    commands = {"run": cmd_run, "sessions": cmd_sessions, "show": cmd_show, "undo": cmd_undo}
    if args.command in commands:
        return commands[args.command](args)
    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
