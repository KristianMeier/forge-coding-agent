"""Executor interface: where shell commands actually run."""

from __future__ import annotations

import abc
from dataclasses import dataclass


@dataclass
class ExecResult:
    exit_code: int
    output: str  # stdout and stderr interleaved
    timed_out: bool = False


class Executor(abc.ABC):
    name: str = "executor"
    network: bool = False

    @abc.abstractmethod
    def run(self, command: str, timeout: float) -> ExecResult: ...

    def close(self) -> None:  # noqa: B027 - optional hook
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
