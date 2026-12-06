"""Command-line entry point: `forge run "task"`."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .agent.loop import Agent
from .agent.prompts import build_system_prompt
from .providers import ProviderError, make_provider
from .sandbox.local import LocalExecutor
from .tools import ToolContext, default_tools
from .ui import RichRenderer


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="forge", description="A measured coding agent.")
    sub = p.add_subparsers(dest="command")

    run = sub.add_parser("run", help="run one task non-interactively")
    run.add_argument("task", help="what the agent should do")
    run.add_argument("--repo", default=".", help="repository root (default: current directory)")
    run.add_argument("--provider", default="anthropic", choices=["anthropic", "openai", "ollama"])
    run.add_argument("--model", default=None, help="model id (default: claude-sonnet-5-5 for anthropic)")
    run.add_argument("--base-url", default=None, help="endpoint for the OpenAI-compatible provider")
    run.add_argument("--effort", default="medium", choices=["low", "medium", "high", "xhigh", "max"],
                     help="Anthropic effort level")
    run.add_argument("--max-turns", type=int, default=60)
    run.add_argument("-v", "--verbose", action="store_true", help="show full tool output")
    return p


def cmd_run(args: argparse.Namespace) -> int:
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
    except ValueError as e:
        print(f"forge: {e}", file=sys.stderr)
        return 2

    executor = LocalExecutor(root)
    ctx = ToolContext(root=root, executor=executor)
    renderer = RichRenderer(verbose=args.verbose)
    agent = Agent(
        provider,
        default_tools(),
        ctx,
        system=build_system_prompt(root, sandbox=executor.name, network=executor.network),
        max_turns=args.max_turns,
        on_event=renderer,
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
