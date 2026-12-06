"""Run commands directly on the host. Only for development and tests.

There is no isolation here: a command can touch anything the user can. The
CLI only uses this with an explicit ``--sandbox none``.
"""

from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import sys
from pathlib import Path

from .base import ExecResult, Executor

_SECRET = re.compile(r"(API_KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL)", re.IGNORECASE)


def find_bash() -> str:
    if sys.platform != "win32":
        return shutil.which("bash") or "/bin/bash"
    # On Windows, System32\bash.exe is the WSL launcher, not what we want.
    git = shutil.which("git")
    candidates = []
    if git:
        root = Path(git).resolve().parent.parent
        candidates += [root / "bin" / "bash.exe", root / "usr" / "bin" / "bash.exe"]
    candidates += [Path(r"C:\Program Files\Git\bin\bash.exe")]
    for c in candidates:
        if c.exists():
            return str(c)
    found = shutil.which("bash")
    if found and "system32" not in found.lower():
        return found
    raise RuntimeError("bash not found; install Git for Windows or use the Docker sandbox")


def scrubbed_env() -> dict[str, str]:
    """The host environment minus anything that looks like a credential."""
    return {k: v for k, v in os.environ.items() if not _SECRET.search(k)}


class LocalExecutor(Executor):
    name = "local"
    network = True  # nothing stops it

    def __init__(self, root: Path) -> None:
        self.root = Path(root).resolve()
        self.bash = find_bash()

    def run(self, command: str, timeout: float) -> ExecResult:
        kwargs: dict = {}
        if sys.platform == "win32":
            kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            kwargs["start_new_session"] = True
        proc = subprocess.Popen(
            [self.bash, "-c", command],
            cwd=self.root,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=scrubbed_env(),
            **kwargs,
        )
        try:
            out, _ = proc.communicate(timeout=timeout)
            return ExecResult(proc.returncode, out.decode("utf-8", errors="replace"))
        except subprocess.TimeoutExpired:
            self._kill(proc)
            out, _ = proc.communicate()
            return ExecResult(-1, out.decode("utf-8", errors="replace"), timed_out=True)

    @staticmethod
    def _kill(proc: subprocess.Popen) -> None:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
        else:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
