"""Command-line entry point: `forge run "task"`."""

from __future__ import annotations

import argparse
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
    run.add_argument("-v", "--verbose", action="store_true", help="show full tool output")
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
    agent = Agent(
        provider,
        default_tools(),
        ctx,
        system=build_system_prompt(root, sandbox=executor.name, network=executor.network),
        gate=PermissionGate(policy, root, make_approver(console)),
        max_turns=args.max_turns,
        on_event=renderer,
        context=ContextManager(budget, compact_at=args.compact_at),
    )
    try:
        result = agent.run(args.task)
    except ProviderError as e:
        print(f"forge: {e}", file=sys.stderr)
        return 1
    finally:
        executor.close()
    renderer.summary(result)
    return 0 if result.status == "done" else 1


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "run":
        return cmd_run(args)
    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
