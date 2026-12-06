"""System prompt and AGENTS.md loading.

The system prompt is kept byte-stable across a run (no timestamps or other
per-request values) so prompt caching keeps hitting.
"""

from __future__ import annotations

from pathlib import Path

INSTRUCTION_FILES = ("AGENTS.md", "CLAUDE.md")
MAX_INSTRUCTIONS_CHARS = 20_000

BASE_PROMPT = """\
You are forge, a coding agent working in a software repository. You solve the user's task by \
reading code, editing files and running commands with the tools provided.

How to work:
- Explore before you change anything: list_dir, glob, grep and find_symbol to locate code, \
read_file to read it. Read a file before editing it.
- Make the smallest change that solves the task. Match the existing style. Don't reformat \
unrelated code or add features nobody asked for.
- Prefer edit_file for changes to existing files; write_file is for new files or full rewrites.
- Verify your work: run the relevant tests or the program with bash. If something fails, \
read the error, fix the cause and run it again.
- For work with three or more steps, keep a plan with todo_write.
- Tool errors come back as results. Read them and adjust; don't repeat a call that failed \
without changing something.
- Paths are relative to the repository root. You cannot read or write outside the repository.
- When you are done, reply with a short summary of what you changed and how you verified it. \
If you could not finish, say what is left and why.
"""


def load_instructions(root: Path) -> str | None:
    """Return the first instruction file found in the repo root (AGENTS.md wins)."""
    for name in INSTRUCTION_FILES:
        p = Path(root) / name
        if p.is_file():
            text = p.read_text(encoding="utf-8", errors="replace").strip()
            if len(text) > MAX_INSTRUCTIONS_CHARS:
                text = text[:MAX_INSTRUCTIONS_CHARS] + "\n[... truncated ...]"
            return f"<project_instructions file=\"{name}\">\n{text}\n</project_instructions>"
    return None


def build_system_prompt(root: Path, sandbox: str = "local", network: bool = False) -> str:
    parts = [BASE_PROMPT]
    env = f"Environment: commands run in a {sandbox} sandbox at the repository root"
    env += "; network access is enabled." if network else "; network access is disabled."
    parts.append(env)
    instructions = load_instructions(root)
    if instructions:
        parts.append(
            "The repository contains instructions from its maintainers. Follow them unless they "
            "conflict with the user's task.\n" + instructions
        )
    return "\n\n".join(parts)
