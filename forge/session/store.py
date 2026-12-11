"""SQLite session store.

One database per repository at ``.forge/sessions.db``. A session holds every
message of every run, in order, so a later ``forge run --resume`` continues
the same conversation. Compaction starts a new *epoch*: resuming loads only the
latest epoch (what the model saw last), while ``forge show`` prints them all.

Messages are written as they are appended, so a crash or Ctrl-C loses at most
the turn in progress.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterator

from ..providers.base import Block, Message, TextBlock, ToolResultBlock, ToolUseBlock

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    created REAL NOT NULL,
    updated REAL NOT NULL,
    title TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    system_hash TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'running',
    runs INTEGER NOT NULL DEFAULT 0,
    turns INTEGER NOT NULL DEFAULT 0,
    tool_calls INTEGER NOT NULL DEFAULT 0,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cache_read_tokens INTEGER NOT NULL DEFAULT 0,
    cache_write_tokens INTEGER NOT NULL DEFAULT 0,
    compactions INTEGER NOT NULL DEFAULT 0,
    seconds REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS messages (
    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    seq INTEGER NOT NULL,
    epoch INTEGER NOT NULL,
    run INTEGER NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    raw TEXT,
    raw_provider TEXT,
    tokens INTEGER,
    measured INTEGER NOT NULL DEFAULT 0,
    created REAL NOT NULL,
    PRIMARY KEY (session_id, seq)
);
CREATE TABLE IF NOT EXISTS snapshots (
    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    seq INTEGER NOT NULL,
    run INTEGER NOT NULL,
    path TEXT NOT NULL,
    existed INTEGER NOT NULL,
    content BLOB,
    restored INTEGER NOT NULL DEFAULT 0,
    created REAL NOT NULL,
    PRIMARY KEY (session_id, seq)
);
"""


def system_hash(system: str) -> str:
    return hashlib.sha256(system.encode("utf-8")).hexdigest()[:16]


# -- (de)serialization --------------------------------------------------------

def dump_blocks(blocks: list[Block]) -> str:
    return json.dumps([asdict(b) for b in blocks], ensure_ascii=False)


def load_blocks(text: str) -> list[Block]:
    out: list[Block] = []
    for d in json.loads(text):
        kind = d.pop("type")
        if kind == "text":
            out.append(TextBlock(**d))
        elif kind == "tool_use":
            out.append(ToolUseBlock(**d))
        elif kind == "tool_result":
            out.append(ToolResultBlock(**d))
        else:
            raise ValueError(f"unknown block type {kind!r} in session store")
    return out


def merge_trailing_users(messages: list[Message]) -> list[Message]:
    """Consecutive user messages become one. That happens when a run stopped
    after tool results were stored but before the model answered them, and the
    session is then resumed with a new instruction. The merged message was
    never answered, so no replayed thinking block depends on it."""
    out: list[Message] = []
    for m in messages:
        if out and m.role == "user" and out[-1].role == "user":
            out[-1] = Message("user", [*out[-1].content, *m.content])
        else:
            out.append(m)
    return out


@dataclass
class SessionInfo:
    id: str
    created: float
    updated: float
    title: str
    provider: str
    model: str
    system_hash: str
    status: str
    runs: int
    turns: int
    tool_calls: int
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    compactions: int
    seconds: float


@dataclass
class StoredMessage:
    seq: int
    epoch: int
    run: int
    message: Message
    tokens: int | None
    measured: bool


class SessionNotFound(LookupError):
    pass


class SessionStore:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        ignore = self.path.parent / ".gitignore"
        if self.path.parent.name == ".forge" and not ignore.exists():
            ignore.write_text("# forge session data; never commit it\n*\n", encoding="utf-8")
        # The TUI runs the agent in a worker thread. Access is still serialized
        # (one run at a time), so sharing the connection across threads is safe.
        self.db = sqlite3.connect(self.path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys = ON")
        self.db.execute("PRAGMA journal_mode = WAL")
        self.db.executescript(SCHEMA)

    @classmethod
    def for_repo(cls, root: Path) -> "SessionStore":
        return cls(Path(root) / ".forge" / "sessions.db")

    def close(self) -> None:
        self.db.close()

    def __enter__(self) -> "SessionStore":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    # -- sessions -----------------------------------------------------------
    def create(self, title: str, provider: str, model: str, system: str) -> str:
        sid = secrets.token_hex(4)
        now = time.time()
        with self.db:
            self.db.execute(
                "INSERT INTO sessions (id, created, updated, title, provider, model, system_hash) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (sid, now, now, title.strip().splitlines()[0][:200] if title.strip() else "(untitled)",
                 provider, model, system_hash(system)),
            )
        return sid

    def resolve(self, ref: str) -> str:
        """A full id, a unique id prefix, or 'last'."""
        if ref == "last":
            row = self.db.execute("SELECT id FROM sessions ORDER BY updated DESC LIMIT 1").fetchone()
            if row is None:
                raise SessionNotFound("no sessions in this repository yet")
            return row["id"]
        rows = self.db.execute("SELECT id FROM sessions WHERE id LIKE ?", (ref + "%",)).fetchall()
        if len(rows) != 1:
            raise SessionNotFound(f"no session matches '{ref}'" if not rows else f"'{ref}' is ambiguous")
        return rows[0]["id"]

    def info(self, sid: str) -> SessionInfo:
        row = self.db.execute("SELECT * FROM sessions WHERE id = ?", (sid,)).fetchone()
        if row is None:
            raise SessionNotFound(sid)
        return SessionInfo(**dict(row))

    def list(self, limit: int = 20) -> list[SessionInfo]:
        rows = self.db.execute("SELECT * FROM sessions ORDER BY updated DESC LIMIT ?", (limit,)).fetchall()
        return [SessionInfo(**dict(r)) for r in rows]

    def start_run(self, sid: str, provider: str, model: str, system: str) -> int:
        """Register a new run in the session and return its number (1-based)."""
        with self.db:
            self.db.execute(
                "UPDATE sessions SET runs = runs + 1, status = 'running', provider = ?, model = ?, "
                "system_hash = ?, updated = ? WHERE id = ?",
                (provider, model, system_hash(system), time.time(), sid),
            )
        return self.info(sid).runs

    def finish_run(self, sid: str, result: Any) -> None:
        u = result.usage
        with self.db:
            self.db.execute(
                "UPDATE sessions SET status = ?, turns = turns + ?, tool_calls = tool_calls + ?, "
                "input_tokens = input_tokens + ?, output_tokens = output_tokens + ?, "
                "cache_read_tokens = cache_read_tokens + ?, cache_write_tokens = cache_write_tokens + ?, "
                "compactions = compactions + ?, seconds = seconds + ?, updated = ? WHERE id = ?",
                (result.status, result.turns, result.tool_calls, u.input_tokens, u.output_tokens,
                 u.cache_read_input_tokens, u.cache_creation_input_tokens, result.compactions, result.seconds,
                 time.time(), sid),
            )

    def delete(self, sid: str) -> None:
        with self.db:
            self.db.execute("DELETE FROM sessions WHERE id = ?", (sid,))

    # -- messages -----------------------------------------------------------
    def append(self, sid: str, msg: Message, epoch: int, run: int) -> int:
        with self.db:
            row = self.db.execute("SELECT COALESCE(MAX(seq), 0) + 1 AS n FROM messages WHERE session_id = ?",
                                  (sid,)).fetchone()
            seq = row["n"]
            self.db.execute(
                "INSERT INTO messages (session_id, seq, epoch, run, role, content, raw, raw_provider, created) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (sid, seq, epoch, run, msg.role, dump_blocks(msg.content),
                 json.dumps(msg.raw, ensure_ascii=False) if msg.raw is not None else None, msg.raw_provider,
                 time.time()),
            )
            self.db.execute("UPDATE sessions SET updated = ? WHERE id = ?", (time.time(), sid))
        return seq

    def set_tokens(self, sid: str, counts: list[tuple[int, int, bool]]) -> None:
        """counts: (seq, tokens, measured)."""
        with self.db:
            self.db.executemany(
                "UPDATE messages SET tokens = ?, measured = ? WHERE session_id = ? AND seq = ?",
                [(t, int(m), sid, seq) for seq, t, m in counts],
            )

    def messages(self, sid: str, epoch: int | None = None) -> list[StoredMessage]:
        q = "SELECT * FROM messages WHERE session_id = ?"
        params: list[Any] = [sid]
        if epoch is not None:
            q += " AND epoch = ?"
            params.append(epoch)
        out = []
        for r in self.db.execute(q + " ORDER BY seq", params):
            msg = Message(r["role"], load_blocks(r["content"]),
                          raw=json.loads(r["raw"]) if r["raw"] is not None else None,
                          raw_provider=r["raw_provider"])
            out.append(StoredMessage(r["seq"], r["epoch"], r["run"], msg, r["tokens"], bool(r["measured"])))
        return out

    def latest_epoch(self, sid: str) -> int:
        row = self.db.execute("SELECT COALESCE(MAX(epoch), 0) AS e FROM messages WHERE session_id = ?",
                              (sid,)).fetchone()
        return row["e"]

    def history(self, sid: str, provider: str, model: str, system: str) -> tuple[list[Message], int, bool]:
        """Messages to resume with, the epoch to continue in, and whether the
        provider-specific raw blocks had to be dropped.

        Replayed thinking blocks are bound to the model and to the exact system
        prompt that produced them. If either changed since the last run, the
        raw blocks are dropped and the neutral text/tool blocks are sent
        instead (the model then loses the earlier reasoning, not the work)."""
        info = self.info(sid)
        epoch = self.latest_epoch(sid)
        msgs = [s.message for s in self.messages(sid, epoch)]
        stripped = False
        if info.model != model or info.provider != provider or info.system_hash != system_hash(system):
            stripped = any(m.raw is not None for m in msgs)
            msgs = [Message(m.role, m.content) for m in msgs]
        return merge_trailing_users(msgs), epoch, stripped

    # -- snapshots ----------------------------------------------------------
    def add_snapshot(self, sid: str, run: int, path: str, existed: bool, content: bytes | None) -> None:
        with self.db:
            row = self.db.execute("SELECT COALESCE(MAX(seq), 0) + 1 AS n FROM snapshots WHERE session_id = ?",
                                  (sid,)).fetchone()
            self.db.execute(
                "INSERT INTO snapshots (session_id, seq, run, path, existed, content, created) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (sid, row["n"], run, path, int(existed), content, time.time()),
            )

    def snapshots(self, sid: str, run: int | None = None, pending_only: bool = True) -> Iterator[sqlite3.Row]:
        q = "SELECT * FROM snapshots WHERE session_id = ?"
        params: list[Any] = [sid]
        if run is not None:
            q += " AND run = ?"
            params.append(run)
        if pending_only:
            q += " AND restored = 0"
        return iter(self.db.execute(q + " ORDER BY seq DESC", params).fetchall())

    def last_undoable_run(self, sid: str) -> int | None:
        row = self.db.execute("SELECT MAX(run) AS r FROM snapshots WHERE session_id = ? AND restored = 0",
                              (sid,)).fetchone()
        return row["r"]

    def mark_restored(self, sid: str, seqs: list[int]) -> None:
        with self.db:
            self.db.executemany("UPDATE snapshots SET restored = 1 WHERE session_id = ? AND seq = ?",
                                [(sid, s) for s in seqs])
