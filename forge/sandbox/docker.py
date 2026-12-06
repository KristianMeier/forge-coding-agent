"""Docker sandbox: the repo is bind-mounted at /workspace in a long-lived
container and every command runs there with `docker exec`.

What the container can reach:
- the repository (read-write) and nothing else from the host;
- no network unless explicitly enabled (``--network none``);
- capped memory, CPU and process count; no privilege escalation.

The container is removed when the executor closes.
"""

from __future__ import annotations

import os
import shlex
import subprocess
import sys
import uuid
from pathlib import Path

from .base import ExecResult, Executor

WORKDIR = "/workspace"
DEFAULT_IMAGE = "python:3.12-slim"


class DockerUnavailable(RuntimeError):
    pass


def docker_available() -> bool:
    try:
        r = subprocess.run(["docker", "info", "--format", "{{.ServerVersion}}"], capture_output=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return r.returncode == 0


class DockerExecutor(Executor):
    name = "docker"

    def __init__(
        self,
        root: Path,
        image: str = DEFAULT_IMAGE,
        network: bool = False,
        memory: str = "4g",
        cpus: str = "2",
        pids: int = 512,
    ) -> None:
        self.root = Path(root).resolve()
        self.image = image
        self.network = network
        self.memory = memory
        self.cpus = cpus
        self.pids = pids
        self.container = f"forge-{uuid.uuid4().hex[:12]}"
        self._started = False

    def run_args(self) -> list[str]:
        """The `docker run` command line (kept separate so it can be tested without a daemon)."""
        args = [
            "docker", "run", "-d", "--rm",
            "--name", self.container,
            "--mount", f"type=bind,source={self.root},target={WORKDIR}",
            "--workdir", WORKDIR,
            "--network", "bridge" if self.network else "none",
            "--memory", self.memory,
            "--cpus", self.cpus,
            "--pids-limit", str(self.pids),
            "--security-opt", "no-new-privileges",
            "--label", "forge=1",
        ]
        if sys.platform != "win32" and hasattr(os, "getuid"):
            # Files the agent creates should belong to the user, not root.
            args += ["--user", f"{os.getuid()}:{os.getgid()}", "--env", "HOME=/tmp"]
        args += [self.image, "sleep", "infinity"]
        return args

    def start(self) -> None:
        if self._started:
            return
        try:
            r = subprocess.run(self.run_args(), capture_output=True, text=True, timeout=300)
        except FileNotFoundError:
            raise DockerUnavailable("the docker CLI is not installed") from None
        if r.returncode != 0:
            raise DockerUnavailable(f"could not start the sandbox container: {r.stderr.strip()}")
        self._started = True

    def exec_args(self, command: str, timeout: float) -> list[str]:
        # `timeout` runs inside the container so a runaway process is really
        # killed there; killing the host-side `docker exec` would not stop it.
        inner = f"timeout --signal=KILL {int(timeout)}s bash -c {shlex.quote(command)}"
        return ["docker", "exec", "-i", self.container, "bash", "-c", inner]

    def run(self, command: str, timeout: float) -> ExecResult:
        self.start()
        try:
            r = subprocess.run(
                self.exec_args(command, timeout),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                timeout=timeout + 15,
            )
        except subprocess.TimeoutExpired as e:
            out = (e.stdout or b"").decode("utf-8", errors="replace")
            return ExecResult(-1, out, timed_out=True)
        out = r.stdout.decode("utf-8", errors="replace")
        if r.returncode == 137:  # SIGKILL from `timeout`
            return ExecResult(-1, out, timed_out=True)
        return ExecResult(r.returncode, out)

    def close(self) -> None:
        if self._started:
            subprocess.run(["docker", "rm", "-f", self.container], capture_output=True, timeout=60)
            self._started = False
