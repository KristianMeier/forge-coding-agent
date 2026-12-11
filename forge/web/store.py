"""PostgreSQL access for the learning site."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from .demos import DEMOS
from .recorder import record_all

PACKAGE = Path(__file__).resolve().parent.parent
KEEP_CHECKS = 200


def fingerprint() -> str:
    """Changes when any of forge's code changes, so old recordings are replaced."""
    h = hashlib.sha256()
    for p in sorted([*PACKAGE.rglob("*.py"), *PACKAGE.rglob("*.sql")]):
        h.update(p.relative_to(PACKAGE).as_posix().encode())
        h.update(p.read_bytes())
    return h.hexdigest()


class Store:
    def __init__(self, dsn: str) -> None:
        self.pool = ConnectionPool(dsn, min_size=1, max_size=8, open=False, kwargs={"row_factory": dict_row})

    def open(self, timeout: float = 30) -> None:
        self.pool.open(wait=True, timeout=timeout)
        schema = (Path(__file__).parent / "schema.sql").read_text(encoding="utf-8")
        with self.pool.connection() as db:
            db.execute(schema)

    def close(self) -> None:
        self.pool.close()

    def ping(self) -> None:
        with self.pool.connection(timeout=3) as db:
            db.execute("SELECT 1")

    # -- recordings --------------------------------------------------------
    def seed(self, base: Path | None = None, python: str = "python") -> bool:
        """Record the demos unless this version of the code already did.
        Everything is replaced in one transaction, so readers never see half."""
        want = fingerprint()
        with self.pool.connection() as db:
            row = db.execute("SELECT value FROM meta WHERE key = 'fingerprint'").fetchone()
            if row and row["value"] == want:
                return False
        recorded = record_all(DEMOS, base, python)
        with self.pool.connection() as db:
            db.execute("DELETE FROM demos")
            for pos, (d, runs) in enumerate(recorded):
                db.execute("INSERT INTO demos (id, position, title, intro, task, mode) VALUES (%s, %s, %s, %s, %s, %s)",
                           (d.id, pos, d.title, d.intro, d.task, d.mode.value))
                for r in runs:
                    run = db.execute(
                        "INSERT INTO runs (demo_id, choice, status, turns, tool_calls, budget, threshold, diff) "
                        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
                        (d.id, r.choice, r.status, r.turns, r.tool_calls, r.budget, r.threshold, r.diff)).fetchone()
                    with db.cursor() as cur:
                        cur.executemany(
                            "INSERT INTO steps (run_id, n, turn, kind, title, explain, code, tokens, messages, data) "
                            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                            [(run["id"], s.n, s.turn, s.kind, s.title, s.explain, s.code, s.tokens, s.messages,
                              Jsonb(s.data)) for s in r.steps])
            db.execute("INSERT INTO meta (key, value) VALUES ('fingerprint', %s) "
                       "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value", (want,))
        return True

    def demos(self) -> list[dict[str, Any]]:
        with self.pool.connection() as db:
            return db.execute("SELECT id, title, intro, task, mode FROM demos ORDER BY position").fetchall()

    def demo(self, demo_id: str) -> dict[str, Any] | None:
        with self.pool.connection() as db:
            demo = db.execute("SELECT id, title, intro, task, mode FROM demos WHERE id = %s", (demo_id,)).fetchone()
            if demo is None:
                return None
            runs = db.execute("SELECT id, choice, status, turns, tool_calls, budget, threshold, diff, recorded_at "
                              "FROM runs WHERE demo_id = %s ORDER BY id", (demo_id,)).fetchall()
            for r in runs:
                r["steps"] = db.execute("SELECT n, turn, kind, title, explain, code, tokens, messages, data "
                                        "FROM steps WHERE run_id = %s ORDER BY n", (r.pop("id"),)).fetchall()
            return {**demo, "runs": runs}

    # -- policy playground ---------------------------------------------------
    def add_check(self, tool: str, value: str, mode: str, action: str, reason: str) -> dict[str, Any]:
        with self.pool.connection() as db:
            row = db.execute(
                "INSERT INTO policy_checks (tool, value, mode, action, reason) VALUES (%s, %s, %s, %s, %s) "
                "RETURNING id, tool, value, mode, action, reason, created_at",
                (tool, value, mode, action, reason)).fetchone()
            db.execute("DELETE FROM policy_checks WHERE id <= %s", (row["id"] - KEEP_CHECKS,))
            return row

    def checks(self, limit: int = 8) -> list[dict[str, Any]]:
        with self.pool.connection() as db:
            return db.execute("SELECT id, tool, value, mode, action, reason, created_at FROM policy_checks "
                              "ORDER BY id DESC LIMIT %s", (limit,)).fetchall()

    def clear_checks(self) -> None:
        with self.pool.connection() as db:
            db.execute("DELETE FROM policy_checks")
