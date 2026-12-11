"""The Tool interface: a schema, a permission level and an execute method."""

from __future__ import annotations

import abc
import os
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

import jsonschema

from ..providers.base import ToolSpec

if TYPE_CHECKING:
    from ..sandbox.base import Executor


class Permission(str, Enum):
    READ = "read"  # never needs confirmation
    EDIT = "edit"  # changes files in the repo
    EXEC = "exec"  # runs a command


class ToolError(Exception):
    """An expected failure. The message goes back to the model as an error result."""


class PathOutsideRepo(ToolError):
    pass


@dataclass
class ToolContext:
    root: Path
    executor: "Executor | None" = None
    todos: list[dict[str, str]] = field(default_factory=list)
    # Extra state tools may share during a run (e.g. files read so far).
    state: dict[str, Any] = field(default_factory=dict)
    # Called with the resolved path right before an edit tool writes a file
    # (the session recorder snapshots it there, for `forge undo`).
    before_write: Callable[[Path], None] | None = None

    def will_write(self, p: Path) -> None:
        if self.before_write is not None:
            self.before_write(p)

    def __post_init__(self) -> None:
        self.root = Path(self.root).resolve()

    def resolve(self, path: str) -> Path:
        """Resolve a model-supplied path and refuse anything outside the repo.

        Handles ``..``, absolute paths, drive letters and symlinks that point
        out of the tree (``resolve()`` follows them before the check).
        """
        if not isinstance(path, str) or not path.strip():
            raise ToolError("path must be a non-empty string")
        p = Path(os.path.expanduser(path))
        if not p.is_absolute():
            p = self.root / p
        resolved = p.resolve()
        if not resolved.is_relative_to(self.root):
            raise PathOutsideRepo(f"'{path}' is outside the repository ({self.root}); access denied")
        return resolved

    def rel(self, p: Path) -> str:
        return p.relative_to(self.root).as_posix() or "."


class Tool(abc.ABC):
    name: str
    description: str
    input_schema: dict[str, Any]
    permission: Permission = Permission.READ

    def spec(self) -> ToolSpec:
        return ToolSpec(self.name, self.description, self.input_schema)

    def validate(self, args: Any) -> None:
        if not isinstance(args, dict):
            raise ToolError(f"tool input must be a JSON object, got {type(args).__name__}")
        if "__invalid_json__" in args:
            raise ToolError(f"tool input was not valid JSON: {args['__invalid_json__'][:500]}")
        try:
            jsonschema.validate(args, self.input_schema)
        except jsonschema.ValidationError as e:
            where = "/".join(str(p) for p in e.absolute_path) or "input"
            raise ToolError(f"invalid input for {self.name} ({where}): {e.message}") from None

    def describe_call(self, args: dict[str, Any]) -> str:
        """One line shown to the user when asking for confirmation."""
        return f"{self.name}({', '.join(f'{k}={str(v)[:60]!r}' for k, v in args.items())})"

    @abc.abstractmethod
    def execute(self, args: dict[str, Any], ctx: ToolContext) -> str: ...


def obj_schema(properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": required, "additionalProperties": False}


def cap_output(text: str, limit: int) -> str:
    """Keep the head and tail of long output; the middle is usually noise."""
    if len(text) <= limit:
        return text
    head = limit * 2 // 3
    tail = limit - head
    dropped = len(text) - limit
    return f"{text[:head]}\n\n[... {dropped} characters truncated ...]\n\n{text[-tail:]}"
