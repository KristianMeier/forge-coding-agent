"""File tools: read_file, write_file, edit_file, list_dir, glob."""

from __future__ import annotations

import difflib
from typing import Any

from .base import Permission, Tool, ToolContext, ToolError, cap_output, obj_schema

MAX_READ_CHARS = 60_000
IGNORED_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", ".mypy_cache", ".pytest_cache", ".ruff_cache"}


def _read_text(p) -> str:
    try:
        data = p.read_bytes()
    except FileNotFoundError:
        raise ToolError(f"file not found: {p.name}") from None
    except IsADirectoryError:
        raise ToolError(f"{p.name} is a directory; use list_dir") from None
    if b"\x00" in data[:8192]:
        raise ToolError("file looks binary; refusing to read it as text")
    return data.decode("utf-8", errors="replace")


class ReadFile(Tool):
    name = "read_file"
    description = (
        "Read a text file from the repository. Lines are numbered (N|line). "
        "Use start_line/end_line (1-based, inclusive) to read part of a large file; a file too large to show "
        "whole comes back as an outline of its definitions plus the first lines. "
        "Always read a file before editing it."
    )
    input_schema = obj_schema(
        {
            "path": {"type": "string", "description": "Path relative to the repository root"},
            "start_line": {"type": "integer", "minimum": 1},
            "end_line": {"type": "integer", "minimum": 1},
        },
        ["path"],
    )

    def execute(self, args: dict[str, Any], ctx: ToolContext) -> str:
        p = ctx.resolve(args["path"])
        if p.is_dir():
            raise ToolError(f"{args['path']} is a directory; use list_dir")
        lines = _read_text(p).splitlines()
        start = args.get("start_line", 1)
        end = args.get("end_line", len(lines))
        if lines and start > len(lines):
            raise ToolError(f"start_line {start} is past the end of the file ({len(lines)} lines)")
        if end < start:
            raise ToolError("end_line must be >= start_line")
        width = len(str(min(end, len(lines)) or 1))
        body = "\n".join(f"{i:>{width}}|{lines[i - 1]}" for i in range(start, min(end, len(lines)) + 1))
        ctx.state.setdefault("read_files", set()).add(ctx.rel(p))
        header = f"{ctx.rel(p)} ({len(lines)} lines)"
        whole = "start_line" not in args and "end_line" not in args
        if whole and len(body) + len(header) > MAX_READ_CHARS:
            from ..agent.context import excerpt  # lazy: forge.agent imports the tools package

            return f"{header}\n{excerpt(lines, MAX_READ_CHARS - len(header) - 1, width)}"
        if start != 1 or end < len(lines):
            header += f", showing {start}-{min(end, len(lines))}"
        return cap_output(f"{header}\n{body}" if body else f"{header}\n(empty file)", MAX_READ_CHARS)


class WriteFile(Tool):
    name = "write_file"
    description = (
        "Create a new file or completely overwrite an existing one. "
        "Prefer edit_file for changes to existing files."
    )
    input_schema = obj_schema(
        {"path": {"type": "string"}, "content": {"type": "string", "description": "Full file contents"}},
        ["path", "content"],
    )
    permission = Permission.EDIT

    def describe_call(self, args: dict[str, Any]) -> str:
        content = args.get("content", "")
        preview = "\n".join(content.splitlines()[:15])
        more = content.count("\n") - 15
        return f"write_file {args.get('path')} ({content.count(chr(10)) + 1} lines)\n{preview}" + (
            f"\n... {more} more lines" if more > 0 else ""
        )

    def execute(self, args: dict[str, Any], ctx: ToolContext) -> str:
        p = ctx.resolve(args["path"])
        if p.is_dir():
            raise ToolError(f"{args['path']} is a directory")
        existed = p.exists()
        ctx.will_write(p)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(args["content"], encoding="utf-8", newline="")
        n = args["content"].count("\n") + (0 if args["content"].endswith("\n") or not args["content"] else 1)
        return f"{'Overwrote' if existed else 'Created'} {ctx.rel(p)} ({n} lines)"


class EditFile(Tool):
    name = "edit_file"
    description = (
        "Replace an exact piece of text in a file. old_string must match the file exactly "
        "(including whitespace) and must occur exactly once, unless replace_all is true. "
        "Include enough surrounding lines to make it unique. Do not include the N| line-number prefix from read_file."
    )
    input_schema = obj_schema(
        {
            "path": {"type": "string"},
            "old_string": {"type": "string", "minLength": 1},
            "new_string": {"type": "string"},
            "replace_all": {"type": "boolean"},
        },
        ["path", "old_string", "new_string"],
    )
    permission = Permission.EDIT

    def describe_call(self, args: dict[str, Any]) -> str:
        diff = difflib.unified_diff(
            args.get("old_string", "").splitlines(), args.get("new_string", "").splitlines(), lineterm="", n=1
        )
        body = "\n".join(list(diff)[2:])  # drop the ---/+++ header
        return f"edit_file {args.get('path')}\n{body}"

    def execute(self, args: dict[str, Any], ctx: ToolContext) -> str:
        p = ctx.resolve(args["path"])
        text = _read_text(p)
        old, new = args["old_string"], args["new_string"]
        if old == new:
            raise ToolError("old_string and new_string are identical; nothing to change")
        # Files with CRLF endings: match what the model sends (usually LF).
        crlf = "\r\n" in text and "\r\n" not in old
        work = text.replace("\r\n", "\n") if crlf else text
        count = work.count(old)
        if count == 0:
            raise ToolError(f"old_string not found in {ctx.rel(p)}. Read the file again and copy the text exactly.")
        if count > 1 and not args.get("replace_all"):
            raise ToolError(
                f"old_string occurs {count} times in {ctx.rel(p)}; add surrounding context to make it unique "
                "or set replace_all=true"
            )
        work = work.replace(old, new) if args.get("replace_all") else work.replace(old, new, 1)
        if crlf:
            work = work.replace("\n", "\r\n")
        ctx.will_write(p)
        p.write_text(work, encoding="utf-8", newline="")
        return f"Edited {ctx.rel(p)}: replaced {count if args.get('replace_all') else 1} occurrence(s)"


class ListDir(Tool):
    name = "list_dir"
    description = "List the entries of a directory in the repository (directories end with /)."
    input_schema = obj_schema({"path": {"type": "string", "description": "Defaults to the repo root"}}, [])

    def execute(self, args: dict[str, Any], ctx: ToolContext) -> str:
        p = ctx.resolve(args.get("path") or ".")
        if not p.is_dir():
            raise ToolError(f"not a directory: {args.get('path')}")
        entries = sorted(p.iterdir(), key=lambda e: (not e.is_dir(), e.name.lower()))
        lines = [e.name + ("/" if e.is_dir() else "") for e in entries if e.name not in IGNORED_DIRS]
        return "\n".join(lines) or "(empty directory)"


class Glob(Tool):
    name = "glob"
    description = "Find files by glob pattern, e.g. '**/*.py' or 'src/**/test_*.py'. Returns paths relative to the repo."
    input_schema = obj_schema(
        {"pattern": {"type": "string"}, "path": {"type": "string", "description": "Directory to search from"}},
        ["pattern"],
    )
    MAX = 500

    def execute(self, args: dict[str, Any], ctx: ToolContext) -> str:
        base = ctx.resolve(args.get("path") or ".")
        pattern = args["pattern"]
        if pattern.startswith("/") or ".." in pattern.split("/"):
            raise ToolError("pattern must be relative and stay inside the repository")
        out = []
        for m in base.glob(pattern):
            rel = m.relative_to(ctx.root)
            if any(part in IGNORED_DIRS for part in rel.parts) or not m.is_file():
                continue
            out.append(rel.as_posix())
            if len(out) >= self.MAX:
                break
        out.sort()
        suffix = f"\n[stopped at {self.MAX} results]" if len(out) >= self.MAX else ""
        return ("\n".join(out) or "no matches") + suffix
