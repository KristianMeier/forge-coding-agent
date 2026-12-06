"""bash: run a shell command in the sandbox with a timeout and an output cap."""

from __future__ import annotations

from typing import Any

from .base import Permission, Tool, ToolContext, ToolError, cap_output, obj_schema

DEFAULT_TIMEOUT = 120
MAX_TIMEOUT = 600
MAX_OUTPUT = 20_000


class Bash(Tool):
    name = "bash"
    description = (
        "Run a bash command in the repository root inside the sandbox. Use it to run tests, build, "
        "and inspect git state. Each call starts a fresh shell (no state carries over). "
        f"Default timeout {DEFAULT_TIMEOUT}s (max {MAX_TIMEOUT}s). Long output is truncated in the middle. "
        "Do not use it to read or edit files; use the file tools."
    )
    input_schema = obj_schema(
        {
            "command": {"type": "string", "minLength": 1},
            "timeout": {"type": "integer", "minimum": 1, "maximum": MAX_TIMEOUT},
        },
        ["command"],
    )
    permission = Permission.EXEC

    def describe_call(self, args: dict[str, Any]) -> str:
        return f"bash: {args.get('command', '')}"

    def execute(self, args: dict[str, Any], ctx: ToolContext) -> str:
        if ctx.executor is None:
            raise ToolError("no sandbox is configured; shell commands are unavailable")
        timeout = args.get("timeout", DEFAULT_TIMEOUT)
        res = ctx.executor.run(args["command"], timeout=timeout)
        out = cap_output(res.output.rstrip(), MAX_OUTPUT) or "(no output)"
        if res.timed_out:
            raise ToolError(f"command timed out after {timeout}s and was killed. Output so far:\n{out}")
        if res.exit_code != 0:
            # A failing command is information, not a harness error; is_error helps the model notice it.
            raise ToolError(f"exit code {res.exit_code}\n{out}")
        return out
