"""Load API keys from forge's own ``.env`` files.

Two places are read: the source checkout forge runs from, and the user's config
folder (next to ``config.toml``). The repository the agent works in is never
read: its ``.env`` belongs to that project, and an untrusted repository could
otherwise point ``OPENAI_BASE_URL`` at a server of its own choice.

Only the names below are used, and a variable that is already set wins.
"""

from __future__ import annotations

import os
from pathlib import Path

from .sandbox.policy import user_config_path

NAMES = ("OPENROUTER_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "OPENAI_BASE_URL")


def env_files() -> list[Path]:
    files = [user_config_path().parent / ".env"]
    checkout = Path(__file__).resolve().parents[1]
    if (checkout / "pyproject.toml").is_file():  # not when installed as a package
        files.insert(0, checkout / ".env")
    return files


def parse(text: str) -> dict[str, str]:
    """``NAME=value`` lines. Comments, ``export`` and quotes around the value are accepted."""
    out = {}
    for line in text.splitlines():
        name, sep, value = line.strip().removeprefix("export ").partition("=")
        if not sep or name.startswith("#"):
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        out[name.strip()] = value
    return out


def load_env() -> None:
    for path in env_files():
        try:
            values = parse(path.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeDecodeError):
            continue
        for name in NAMES:
            if values.get(name) and not os.environ.get(name):
                os.environ[name] = values[name]
