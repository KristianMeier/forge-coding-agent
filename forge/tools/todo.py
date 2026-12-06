"""todo_write: the agent's own task list for multi-step work."""

from __future__ import annotations

from typing import Any

from .base import Tool, ToolContext, ToolError, obj_schema

_MARK = {"pending": "[ ]", "in_progress": "[~]", "done": "[x]"}


class TodoWrite(Tool):
    name = "todo_write"
    description = (
        "Replace your task list. Use it for work with three or more steps: write the plan, mark one item "
        "in_progress while you work on it and mark items done as you finish. Send the whole list every time."
    )
    input_schema = obj_schema(
        {
            "todos": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "content": {"type": "string", "minLength": 1},
                        "status": {"type": "string", "enum": list(_MARK)},
                    },
                    "required": ["content", "status"],
                    "additionalProperties": False,
                },
            }
        },
        ["todos"],
    )

    def execute(self, args: dict[str, Any], ctx: ToolContext) -> str:
        todos = args["todos"]
        if sum(t["status"] == "in_progress" for t in todos) > 1:
            raise ToolError("only one item may be in_progress at a time")
        ctx.todos[:] = [dict(t) for t in todos]
        return "\n".join(f"{_MARK[t['status']]} {t['content']}" for t in todos) or "(empty list)"
