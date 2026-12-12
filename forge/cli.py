"""Command-line entry point: `forge` (TUI), `forge run "task"`, `forge sessions|show|undo`."""

from __future__ import annotations

import argparse
import datetime as dt
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from rich.console import Console
from rich.markup import escape
from rich.prompt import Confirm

from .agent.context import ContextManager, default_budget
from .agent.loop import Agent
from .agent.prompts import build_system_prompt
from .env import load_env
from .providers import ProviderError, make_provider
from .providers.base import Provider
from .sandbox.base import Executor
from .sandbox.docker import DEFAULT_IMAGE, DockerExecutor, docker_available
from .sandbox.local import LocalExecutor
from .session import SessionNotFound, SessionRecorder, SessionStore, begin_run, undo_run
from .sandbox.policy import Mode, PermissionGate, deny_without_terminal, load_policy, load_toml, user_config_path
from .tools import Tool, ToolContext, default_tools
from .ui import RichRenderer


PROVIDERS = ["anthropic", "openrouter", "openai", "ollama"]


def _add_data_option(p: argparse.ArgumentParser) -> None:
    p.add_argument("--data-collection", default="deny", choices=["deny", "allow"],
                   help="openrouter: may the host store prompts or train on them? (default deny; "
                        "free models often need allow)")


def _provider_kwargs(args: argparse.Namespace) -> dict[str, Any]:
    if args.provider == "anthropic":
        return {"effort": args.effort}
    if args.provider == "openrouter":
        return {"effort": args.effort, "data_collection": args.data_collection}
    return {"base_url": args.base_url} if args.base_url else {}


def add_agent_options(p: argparse.ArgumentParser) -> None:
    """Options shared by `forge run` and the TUI."""
    p.add_argument("--repo", default=".", help="repository root (default: current directory)")
    p.add_argument("--provider", default="anthropic", choices=PROVIDERS)
    p.add_argument("--model", default=None, help="model id (default: claude-sonnet-5-5 for anthropic, "
                        "anthropic/claude-haiku-5.5 for openrouter)")
    p.add_argument("--base-url", default=None, help="endpoint for the OpenAI-compatible provider")
    p.add_argument("--effort", default="medium", choices=["low", "medium", "high", "xhigh", "max"],
                   help="how much the model thinks (anthropic and openrouter)")
    _add_data_option(p)
    p.add_argument("--mode", default=None, choices=[m.value for m in Mode],
                   help="ask: confirm edits and commands; auto-edit: confirm commands; auto: allow all "
                        "in the sandbox (policy rules still ask). Default from config, else ask")
    p.add_argument("--sandbox", default="docker", choices=["docker", "none"],
                   help="where bash runs. 'none' runs on the host with no isolation")
    p.add_argument("--image", default=None, help=f"sandbox image (default {DEFAULT_IMAGE})")
    p.add_argument("--network", action="store_true", help="give the sandbox network access (off by default)")
    p.add_argument("--web", action="store_true", help="enable the fetch_url tool (asks before every fetch)")
    p.add_argument("--max-turns", type=int, default=60)
    p.add_argument("--context-budget", type=int, default=None,
                   help="tokens the conversation may use before it is compacted "
                        "(default: 200,000, or 100,000 for claude-haiku-5-5, capped at the model's window)")
    p.add_argument("--compact-at", type=float, default=0.8,
                   help="compact when the context passes this fraction of the budget (default 0.8)")
    p.add_argument("--resume", metavar="SESSION", default=None,
                   help="continue a stored session ('last' or an id prefix)")
    p.add_argument("--no-session", action="store_true", help="do not store the run in .forge/sessions.db")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="forge", description="A measured coding agent. With no command: the TUI.")
    sub = p.add_subparsers(dest="command")

    run = sub.add_parser("run", help="run one task in plain (script-friendly) mode")
    run.add_argument("task", help="what the agent should do (with --resume: the follow-up)")
    add_agent_options(run)
    run.add_argument("-v", "--verbose", action="store_true", help="show full tool output")

    tui = sub.add_parser("tui", help="the full-screen interface (same as plain `forge`)")
    add_agent_options(tui)

    ls = sub.add_parser("sessions", help="list stored sessions in a repository")
    ls.add_argument("--repo", default=".")
    ls.add_argument("-n", type=int, default=20, help="how many (default 20)")

    show = sub.add_parser("show", help="print a stored session with token counts per message")
    show.add_argument("session", nargs="?", default="last")
    show.add_argument("--repo", default=".")
    show.add_argument("-v", "--verbose", action="store_true", help="show full message content")

    bench = sub.add_parser("bench", help="run the benchmark, report on results, or make SWE-bench predictions")
    bsub = bench.add_subparsers(dest="bench_command", required=True)
    bsub.add_parser("list", help="list the tasks in the built-in suite")
    brun = bsub.add_parser("run", help="run a solver over the task suite")
    brun.add_argument("--solver", default="agent", choices=["agent", "oracle", "null"],
                      help="agent: forge with a model; oracle/null: check the tasks themselves (no model)")
    brun.add_argument("--suite", default=None, help="task directory (default: the built-in suite)")
    brun.add_argument("--tasks", default=None, help="comma-separated task ids (default: all)")
    brun.add_argument("--label", default=None, help="name of this configuration in reports")
    brun.add_argument("--attempts", type=int, default=1, help="attempts per task (default 1)")
    brun.add_argument("--jobs", type=int, default=1, help="attempts in parallel (default 1)")
    brun.add_argument("--out", default=None, help="result directory (default bench-results/<time>-<label>)")
    brun.add_argument("--yes", action="store_true", help="do not ask before calling a paid model")
    _add_bench_agent_options(brun)
    brep = bsub.add_parser("report", help="Markdown report from one or more result directories")
    brep.add_argument("results", nargs="+", help="result directories or results.jsonl files")
    brep.add_argument("--out", default=None, help="also write the report to this file")
    bswe = bsub.add_parser("swebench", help="make SWE-bench predictions (grade them with the swebench harness)")
    bswe.add_argument("--instances", required=True, help="local JSON/JSONL export of SWE-bench instances")
    bswe.add_argument("--ids", default=None, help="comma-separated instance ids")
    bswe.add_argument("--limit", type=int, default=None)
    bswe.add_argument("--out", default="bench-results/swebench")
    bswe.add_argument("--cache", default=None, help="where repository mirrors are kept (default <out>/cache)")
    bswe.add_argument("--yes", action="store_true", help="do not ask before calling a paid model")
    _add_bench_agent_options(bswe)

    undo = sub.add_parser("undo", help="restore the files the latest run of a session wrote")
    undo.add_argument("session", nargs="?", default="last")
    undo.add_argument("--repo", default=".")
    undo.add_argument("--run", type=int, default=None, help="undo this run number instead of the latest")
    return p


def _add_bench_agent_options(p: argparse.ArgumentParser) -> None:
    p.add_argument("--provider", default="anthropic", choices=PROVIDERS)
    p.add_argument("--model", default=None)
    p.add_argument("--base-url", default=None)
    p.add_argument("--effort", default="medium", choices=["low", "medium", "high", "xhigh", "max"])
    _add_data_option(p)
    p.add_argument("--sandbox", default="docker", choices=["docker", "none"])
    p.add_argument("--image", default=None)
    p.add_argument("--max-turns", type=int, default=40)
    p.add_argument("--context-budget", type=int, default=None)
    p.add_argument("--compact-at", type=float, default=0.8)
    p.add_argument("--web", action="store_true")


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


class SetupError(Exception):
    def __init__(self, message: str, code: int = 2) -> None:
        super().__init__(message)
        self.code = code


@dataclass
class Workspace:
    """Everything a run needs, built once from the command line. The TUI keeps
    one for its whole lifetime and runs many tasks in it."""

    root: Path
    provider: Provider
    policy: Any
    executor: Executor
    ctx: ToolContext
    system: str
    tools: list[Tool]
    budget: int
    compact_at: float
    max_turns: int
    store: SessionStore | None = None

    @property
    def status_line(self) -> str:
        net = " +net" if self.executor.network else ""
        web = " +web" if any(t.name == "fetch_url" for t in self.tools) else ""
        return (f"forge | {self.provider.name}/{self.provider.model} | mode {self.policy.mode.value} | "
                f"sandbox {self.executor.name}{net}{web}")

    def make_agent(self, approver, on_event=None, recorder: SessionRecorder | None = None) -> Agent:
        self.ctx.before_write = recorder.before_write if recorder else None
        return Agent(
            self.provider,
            self.tools,
            self.ctx,
            system=self.system,
            gate=PermissionGate(self.policy, self.root, approver),
            max_turns=self.max_turns,
            on_event=on_event,
            context=ContextManager(self.budget, compact_at=self.compact_at),
            on_message=recorder.on_message if recorder else None,
            on_compact=recorder.on_compact if recorder else None,
        )

    def begin(self, task: str, resume: str | None) -> tuple[SessionRecorder | None, list, bool]:
        if self.store is None:
            if resume:
                raise SetupError("--resume needs the session store; drop --no-session")
            return None, [], False
        try:
            return begin_run(self.store, self.root, task, self.provider.name, self.provider.model, self.system,
                             resume=resume)
        except SessionNotFound as e:
            raise SetupError(str(e)) from None

    def finish(self, recorder: SessionRecorder | None, agent: Agent, result) -> None:
        if self.store is not None and recorder is not None:
            recorder.sync_tokens(agent)
            self.store.finish_run(recorder.session_id, result)

    def close(self) -> None:
        self.executor.close()
        if self.store is not None:
            self.store.close()


def prepare(args: argparse.Namespace, console: Console) -> Workspace:
    root = Path(args.repo).resolve()
    if not root.is_dir():
        raise SetupError(f"{root} is not a directory")
    try:
        provider = make_provider(args.provider, args.model, **_provider_kwargs(args))
        policy = load_policy(root, mode=args.mode)
    except (ValueError, OSError) as e:
        raise SetupError(str(e)) from None
    sandbox_cfg = load_toml(user_config_path()).get("sandbox", {})
    executor = make_executor(args, root, sandbox_cfg, console)
    if executor is None:
        raise SetupError("no sandbox")
    return Workspace(
        root=root,
        provider=provider,
        policy=policy,
        executor=executor,
        ctx=ToolContext(root=root, executor=executor),
        system=build_system_prompt(root, sandbox=executor.name, network=executor.network),
        tools=default_tools(web=args.web),
        budget=args.context_budget or default_budget(provider.model),
        compact_at=args.compact_at,
        max_turns=args.max_turns,
        store=None if args.no_session else SessionStore.for_repo(root),
    )


def cmd_run(args: argparse.Namespace) -> int:
    console = Console(highlight=False)
    try:
        ws = prepare(args, console)
    except SetupError as e:
        if str(e) != "no sandbox":
            print(f"forge: {e}", file=sys.stderr)
        return e.code
    try:
        recorder, history, stripped = ws.begin(args.task, args.resume)
    except SetupError as e:
        print(f"forge: {e}", file=sys.stderr)
        ws.close()
        return e.code
    renderer = RichRenderer(console=console, verbose=args.verbose)
    console.print(f"[dim]{ws.status_line}[/]")
    if recorder is not None:
        label = "resumed" if args.resume else "session"
        console.print(f"[dim]{label} {recorder.session_id} (run {recorder.run})[/]")
    if stripped:
        console.print("[yellow]! model, provider or system prompt changed since the last run: earlier "
                      "reasoning blocks are dropped, the conversation itself is kept[/]")
    agent = ws.make_agent(make_approver(console), on_event=renderer, recorder=recorder)
    try:
        result = agent.run(args.task, history=history or None)
        ws.finish(recorder, agent, result)
    except ProviderError as e:
        print(f"forge: {e}", file=sys.stderr)
        return 1
    finally:
        ws.close()
    renderer.summary(result)
    if recorder is not None:
        console.print(f"[dim]continue with: forge run --resume {recorder.session_id} \"...\"; "
                      f"revert file edits with: forge undo {recorder.session_id}[/]")
    return 0 if result.status == "done" else 1


def cmd_tui(args: argparse.Namespace) -> int:
    console = Console(highlight=False)
    try:
        ws = prepare(args, console)
    except SetupError as e:
        if str(e) != "no sandbox":
            print(f"forge: {e}", file=sys.stderr)
        return e.code
    from .tui import ForgeApp  # textual is only imported for the TUI

    try:
        ForgeApp(ws, resume=args.resume).run()
    finally:
        ws.close()
    return 0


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


def _bench_solver(args: argparse.Namespace):
    """The agent solver for `forge bench run|swebench`, or None after a refusal."""
    from .bench.runner import AgentSolver

    kwargs = _provider_kwargs(args)
    try:
        probe = make_provider(args.provider, args.model, **kwargs)  # fail early on bad options
    except ValueError as e:
        print(f"forge: {e}", file=sys.stderr)
        raise SystemExit(2) from None
    solver = AgentSolver(lambda: make_provider(args.provider, args.model, **kwargs),
                         effort=kwargs.get("effort", ""), max_turns=args.max_turns,
                         budget=args.context_budget, compact_at=args.compact_at, web=args.web)
    return solver, probe.name, probe.model


def _confirm_paid(args: argparse.Namespace, provider: str, runs: int) -> bool:
    if provider in ("fake", "ollama") or args.yes:
        return True
    if not sys.stdin.isatty():
        print(f"forge: this would call the {provider} API for {runs} agent run(s), which costs money. "
              "Pass --yes to go ahead.", file=sys.stderr)
        return False
    return Confirm.ask(f"This calls the {provider} API for {runs} agent run(s), which costs money. Continue?",
                       default=False)


def _dir_name(label: str) -> str:
    """OpenRouter model ids contain / and :, which cannot be part of a folder name."""
    return re.sub(r"[^\w.+-]+", "_", label)


def cmd_bench(args: argparse.Namespace) -> int:
    from .bench import report as bench_report
    from .bench.runner import NullSolver, OracleSolver, SandboxSpec, load_records, run_suite
    from .bench.suite import load_suite

    console = Console(highlight=False)
    if args.bench_command == "list":
        for t in load_suite():
            console.print(f"[bold]{t.id:<20}[/] {t.category:<11} [dim]{escape(t.prompt[:80])}...[/]")
        return 0
    if args.bench_command == "report":
        records = [r for path in args.results for r in load_records(Path(path))]
        md = bench_report.markdown(records)
        print(md)
        if args.out:
            Path(args.out).write_text(md, encoding="utf-8")
        return 0

    sandbox = SandboxSpec(args.sandbox, args.image)
    if args.sandbox == "docker" and not docker_available():
        print("forge: Docker is not running (or pass --sandbox none: no isolation)", file=sys.stderr)
        return 2

    if args.bench_command == "swebench":
        from .bench import swebench

        instances = swebench.load_instances(Path(args.instances), args.ids.split(",") if args.ids else None,
                                            args.limit)
        solver, provider_name, model = _bench_solver(args)
        if not _confirm_paid(args, provider_name, len(instances)):
            return 1
        out = Path(args.out)
        preds = swebench.predict(
            instances, solver, sandbox, out, f"forge/{model}", Path(args.cache) if args.cache else out / "cache",
            on_done=lambda p: console.print(f"{p.instance_id}: {p.status} ({p.seconds:.0f}s, "
                                            f"{len(p.model_patch.splitlines())} patch lines) {escape(p.error)}"))
        console.print(f"\npredictions: {preds}\ngrade with:  {swebench.eval_command(preds)}")
        return 0

    tasks = load_suite(Path(args.suite) if args.suite else None, args.tasks.split(",") if args.tasks else None)
    model = effort = ""
    if args.solver == "agent":
        solver, provider_name, model = _bench_solver(args)
        effort = solver.effort
        if not _confirm_paid(args, provider_name, len(tasks) * args.attempts):
            return 1
    else:
        solver = OracleSolver() if args.solver == "oracle" else NullSolver()
    label = args.label or (f"{model}-{effort}".strip("-") if args.solver == "agent" else args.solver)
    out = Path(args.out) if args.out else Path("bench-results") / f"{time.strftime('%Y%m%d-%H%M%S')}-{_dir_name(label)}"

    def progress(r) -> None:
        mark = "[green]solved[/]" if r.resolved else "[red]failed[/]"
        console.print(f"{r.task:<20} #{r.attempt} {mark} [dim]{r.status}, {r.turns} turns, {r.seconds:.0f}s[/]")

    records = run_suite(tasks, solver, out, attempts=args.attempts, sandbox=sandbox, label=label, model=model,
                        effort=effort, jobs=args.jobs, on_record=progress)
    md = bench_report.markdown(records, title=f"forge bench: {label}")
    (out / "report.md").write_text(md, encoding="utf-8")
    print("\n" + md)
    console.print(f"[dim]results in {out}[/]")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    commands = {"run": cmd_run, "tui": cmd_tui, "sessions": cmd_sessions, "show": cmd_show, "undo": cmd_undo,
                "bench": cmd_bench}
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or (argv[0] not in commands and argv[0] not in ("-h", "--help")):
        argv = ["tui", *argv]  # plain `forge [options]` opens the TUI
    args = parser.parse_args(argv)
    load_env()
    return commands[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
