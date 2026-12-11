"""Short excerpts of forge's own source, shown next to each step.

A reference names a function and, for long ones, the first and last line to
show (by content, not number), so it keeps working when the file changes. A
test resolves every reference: a refactor that breaks one fails there.
"""

from __future__ import annotations

import inspect
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..agent.context import ContextManager
from ..agent.loop import Agent
from ..providers.base import ToolUseBlock
from ..sandbox.docker import DockerExecutor
from ..sandbox.policy import PermissionGate, Policy
from ..tools.base import ToolContext
from ..tools.files import EditFile, ReadFile, WriteFile
from ..tools.shell import Bash

PACKAGE = Path(__file__).resolve().parent.parent
REPO_URL = "https://github.com/KristianMeier/forge-coding-agent/blob/main"


@dataclass(frozen=True)
class CodeRef:
    obj: Any
    first: str = ""  # start at the first line containing this ...
    last: str = ""  # ... and stop after the next line containing this


REFS: dict[str, CodeRef] = {
    "append": CodeRef(Agent._append),
    "send": CodeRef(Agent.run, "while turns < self.max_turns", "turn = self.provider.complete"),
    "tool_use": CodeRef(ToolUseBlock),
    "evaluate": CodeRef(Policy.evaluate),
    "check_path": CodeRef(Policy.check_path),
    "check_command": CodeRef(Policy.check_command),
    "gate": CodeRef(PermissionGate.__call__),
    "run_tool": CodeRef(Agent._run_tool),
    "read_file": CodeRef(ReadFile.execute, "def execute", "header ="),
    "edit_file": CodeRef(EditFile.execute),
    "write_file": CodeRef(WriteFile.execute),
    "bash": CodeRef(Bash.execute),
    "should_compact": CodeRef(ContextManager.should_compact),
    "compact": CodeRef(Agent._compact),
    "done": CodeRef(Agent.run, "uses = turn.message.tool_uses", 'return result("done"'),
    "docker": CodeRef(DockerExecutor.run_args),
    "resolve": CodeRef(ToolContext.resolve),
}


def excerpt(name: str) -> dict[str, Any]:
    ref = REFS[name]
    lines, start = inspect.getsourcelines(ref.obj)
    if ref.first:
        i = next(k for k, ln in enumerate(lines) if ref.first in ln)
        j = next(k for k, ln in enumerate(lines) if k >= i and ref.last in ln)
        lines, start = lines[i:j + 1], start + i
    path = "forge/" + Path(inspect.getsourcefile(ref.obj)).resolve().relative_to(PACKAGE).as_posix()
    return {
        "ref": name,
        "path": path,
        "symbol": ref.obj.__qualname__,
        "start": start,
        "lines": inspect.cleandoc("\n" + "".join(lines)).splitlines(),
        "url": f"{REPO_URL}/{path}#L{start}-L{start + len(lines) - 1}",
    }
