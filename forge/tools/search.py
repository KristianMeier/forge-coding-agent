"""Search tools: grep (ripgrep, with a pure-Python fallback) and find_symbol."""

from __future__ import annotations

import re
import shutil
import subprocess
from typing import Any

from .base import Tool, ToolContext, ToolError, cap_output, obj_schema
from .files import IGNORED_DIRS

MAX_MATCHES = 200
MAX_CHARS = 30_000


def _python_grep(ctx: ToolContext, base, regex: re.Pattern, file_glob: str | None) -> list[str]:
    out: list[str] = []
    files = base.rglob(file_glob or "*") if base.is_dir() else [base]
    for f in files:
        if not f.is_file() or any(part in IGNORED_DIRS for part in f.relative_to(ctx.root).parts):
            continue
        try:
            text = f.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for n, line in enumerate(text.splitlines(), 1):
            if regex.search(line):
                out.append(f"{f.relative_to(ctx.root).as_posix()}:{n}:{line}")
                if len(out) >= MAX_MATCHES:
                    return out
    return out


def grep(ctx: ToolContext, pattern: str, path: str = ".", file_glob: str | None = None, ignore_case: bool = False) -> list[str]:
    base = ctx.resolve(path)
    try:
        regex = re.compile(pattern, re.IGNORECASE if ignore_case else 0)
    except re.error as e:
        raise ToolError(f"invalid regex: {e}") from None
    rg = shutil.which("rg")
    if rg is None:
        return _python_grep(ctx, base, regex, file_glob)
    cmd = [rg, "--line-number", "--no-heading", "--color=never", "--max-columns=400", "--sort=path"]
    if ignore_case:
        cmd.append("-i")
    if file_glob:
        cmd += ["--glob", file_glob]
    cmd += ["--", pattern, str(base)]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=ctx.root, timeout=60)
    if proc.returncode == 2:
        raise ToolError(proc.stderr.strip() or "ripgrep failed")
    lines = []
    root = str(ctx.root)
    for line in proc.stdout.splitlines():
        if line.startswith(root):
            line = line[len(root):].lstrip("\\/")
        lines.append(line.replace("\\", "/", line.find(":")) if ":" in line else line)
        if len(lines) >= MAX_MATCHES:
            break
    return lines


class Grep(Tool):
    name = "grep"
    description = (
        "Search file contents with a regular expression (ripgrep syntax). Returns path:line:text. "
        "Use file_glob (e.g. '*.py') to narrow the search. Respects .gitignore."
    )
    input_schema = obj_schema(
        {
            "pattern": {"type": "string"},
            "path": {"type": "string", "description": "File or directory; defaults to the repo root"},
            "file_glob": {"type": "string"},
            "ignore_case": {"type": "boolean"},
        },
        ["pattern"],
    )

    def execute(self, args: dict[str, Any], ctx: ToolContext) -> str:
        lines = grep(ctx, args["pattern"], args.get("path") or ".", args.get("file_glob"), bool(args.get("ignore_case")))
        if not lines:
            return "no matches"
        more = f"\n[stopped at {MAX_MATCHES} matches; narrow the search]" if len(lines) >= MAX_MATCHES else ""
        return cap_output("\n".join(lines), MAX_CHARS) + more


class FindSymbol(Tool):
    name = "find_symbol"
    description = (
        "Find where a function, class, method or variable is defined (Python, JS/TS, Go, Rust, Java and similar). "
        "Faster and more precise than grep for definitions."
    )
    input_schema = obj_schema({"name": {"type": "string", "pattern": r"^[A-Za-z_$][\w$]*$"}}, ["name"])

    def execute(self, args: dict[str, Any], ctx: ToolContext) -> str:
        n = re.escape(args["name"])
        pattern = (
            rf"^\s*(async\s+)?(def|class)\s+{n}\b"  # python
            rf"|\b(function\*?|class|interface|type|enum)\s+{n}\b"  # js/ts
            rf"|\b(const|let|var)\s+{n}\s*[=:]"  # js/ts bindings
            rf"|^\s*func\s+(\([^)]*\)\s*)?{n}\s*\("  # go
            rf"|\b(fn|struct|trait|impl)\s+{n}\b"  # rust
            rf"|^{n}\s*="  # module-level assignment
        )
        lines = grep(ctx, pattern)
        return "\n".join(lines) if lines else f"no definition of '{args['name']}' found"
