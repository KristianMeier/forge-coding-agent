"""The learning site's database: one SQLite file, kept in the project (data/forge.db).

The file is committed, so it follows the project between computers and survives
a Docker clean-up. That is why it uses SQLite's plain journal and not WAL: there
is nothing next to the file once a write is done.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from .demos import DEMOS
from .recorder import record_all

PACKAGE = Path(__file__).resolve().parent.parent
KEEP_CHECKS = 200


def fingerprint() -> str:
    """Changes when any of forge's code changes, so old recordings are replaced."""
    h = hashlib.sha256()
    for p in sorted([*PACKAGE.rglob("*.py"), *PACKAGE.rglob("*.sql")]):
        h.update(p.relative_to(PACKAGE).as_posix().encode())
        h.update(p.read_bytes().replace(b"\r\n", b"\n"))  # same result on Windows and in Docker
    return h.hexdigest()


class Store:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        """A connection for one piece of work, committed as a whole or not at all."""
        db = sqlite3.connect(self.path, timeout=10)
        try:
            db.row_factory = lambda cur, row: {c[0]: v for c, v in zip(cur.description, row)}
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("PRAGMA secure_delete = ON")  # the file is committed: deleted text must really be gone
            with db:
                yield db
        finally:
            db.close()

    def open(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        schema = (Path(__file__).parent / "schema.sql").read_text(encoding="utf-8")
        with self._db() as db:
            db.executescript(schema)

    def ping(self) -> None:
        with self._db() as db:
            db.execute("SELECT 1 FROM meta")

    # -- recordings --------------------------------------------------------
    def seed(self, base: Path | None = None, python: str = "python") -> bool:
        """Record the demos unless this version of the code already did.
        Everything is replaced in one transaction, so readers never see half."""
        want = fingerprint()
        with self._db() as db:
            row = db.execute("SELECT value FROM meta WHERE key = 'fingerprint'").fetchone()
            if row and row["value"] == want:
                return False
        recorded = record_all(DEMOS, base, python)
        with self._db() as db:
            db.execute("DELETE FROM demos")
            for pos, (d, runs) in enumerate(recorded):
                db.execute("INSERT INTO demos (id, position, title, intro, task, mode) VALUES (?, ?, ?, ?, ?, ?)",
                           (d.id, pos, d.title, d.intro, d.task, d.mode.value))
                for r in runs:
                    run = db.execute(
                        "INSERT INTO runs (demo_id, choice, status, turns, tool_calls, budget, threshold, diff) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?) RETURNING id",
                        (d.id, r.choice, r.status, r.turns, r.tool_calls, r.budget, r.threshold, r.diff)).fetchone()
                    db.executemany(
                        "INSERT INTO steps (run_id, n, turn, kind, title, explain, code, tokens, messages, data) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        [(run["id"], s.n, s.turn, s.kind, s.title, s.explain, s.code, s.tokens, s.messages,
                          json.dumps(s.data, ensure_ascii=False)) for s in r.steps])
            db.execute("INSERT INTO meta (key, value) VALUES ('fingerprint', ?) "
                       "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value", (want,))
        return True

    def demos(self) -> list[dict[str, Any]]:
        with self._db() as db:
            return db.execute("SELECT id, title, intro, task, mode FROM demos ORDER BY position").fetchall()

    def demo(self, demo_id: str) -> dict[str, Any] | None:
        with self._db() as db:
            demo = db.execute("SELECT id, title, intro, task, mode FROM demos WHERE id = ?", (demo_id,)).fetchone()
            if demo is None:
                return None
            runs = db.execute("SELECT id, choice, status, turns, tool_calls, budget, threshold, diff, recorded_at "
                              "FROM runs WHERE demo_id = ? ORDER BY id", (demo_id,)).fetchall()
            for r in runs:
                r["steps"] = db.execute("SELECT n, turn, kind, title, explain, code, tokens, messages, data "
                                        "FROM steps WHERE run_id = ? ORDER BY n", (r.pop("id"),)).fetchall()
                for step in r["steps"]:
                    step["data"] = json.loads(step["data"])
            return {**demo, "runs": runs}

    # -- policy playground ---------------------------------------------------
    def add_check(self, tool: str, value: str, mode: str, action: str, reason: str) -> dict[str, Any]:
        with self._db() as db:
            row = db.execute(
                "INSERT INTO policy_checks (tool, value, mode, action, reason) VALUES (?, ?, ?, ?, ?) "
                "RETURNING id, tool, value, mode, action, reason, created_at",
                (tool, value, mode, action, reason)).fetchone()
            db.execute("DELETE FROM policy_checks WHERE id <= ?", (row["id"] - KEEP_CHECKS,))
            return row

    def checks(self, limit: int = 8) -> list[dict[str, Any]]:
        with self._db() as db:
            return db.execute("SELECT id, tool, value, mode, action, reason, created_at FROM policy_checks "
                              "ORDER BY id DESC LIMIT ?", (limit,)).fetchall()

    def clear_checks(self) -> None:
        with self._db() as db:
            db.execute("DELETE FROM policy_checks")
