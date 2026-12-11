"""Recording a run into the session store, and undoing its file changes.

``SessionRecorder`` plugs into the agent's hooks: it writes every message as it
is appended, starts a new epoch on compaction, and snapshots a file the first
time an edit tool touches it in a run. ``undo_run`` puts those files back.

Limit: only ``write_file`` and ``edit_file`` are snapshotted. Changes made by
``bash`` (a formatter, ``git checkout``, a build) are not, so undo cannot
reverse them.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from ..providers.base import Message
from .store import SessionStore


@dataclass
class SessionRecorder:
    store: SessionStore
    session_id: str
    run: int
    root: Path
    epoch: int = 1
    seqs: dict[int, int] = field(default_factory=dict)  # id(message) -> seq
    _touched: set[str] = field(default_factory=set)

    def __post_init__(self) -> None:
        self.root = Path(self.root).resolve()

    def adopt(self, messages: list[Message], stored_seqs: list[int]) -> None:
        """Map resumed messages to their rows (the merged trailing user message
        is mapped to the last row it came from)."""
        for m, seq in zip(messages, stored_seqs):
            self.seqs[id(m)] = seq

    # -- agent hooks --------------------------------------------------------
    def on_message(self, msg: Message) -> None:
        self.seqs[id(msg)] = self.store.append(self.session_id, msg, self.epoch, self.run)

    def on_compact(self, agent) -> None:
        self.sync_tokens(agent)
        self.epoch += 1
        self.seqs.clear()

    def sync_tokens(self, agent) -> None:
        counts = []
        for m in agent.messages:
            seq = self.seqs.get(id(m))
            if seq is not None:
                c = agent.context.count(m)
                counts.append((seq, c.tokens, c.measured))
        self.store.set_tokens(self.session_id, counts)

    # -- tool hook ------------------------------------------------------------
    def before_write(self, path: Path) -> None:
        """Save a file's content the first time it is written in this run."""
        rel = Path(path).resolve().relative_to(self.root).as_posix()
        if rel in self._touched:
            return
        self._touched.add(rel)
        p = self.root / rel
        existed = p.is_file()
        self.store.add_snapshot(self.session_id, self.run, rel, existed, p.read_bytes() if existed else None)


def begin_run(
    store: SessionStore, root: Path, task: str, provider: str, model: str, system: str, resume: str | None = None
) -> tuple[SessionRecorder, list[Message], bool]:
    """Create or resume a session and register a new run in it.

    Returns the recorder, the history to resume with (empty for a new session)
    and whether provider-specific raw blocks were dropped because the model,
    provider or system prompt changed."""
    if resume:
        sid = store.resolve(resume)
        history, epoch, stripped = store.history(sid, provider, model, system)
        seqs = [s.seq for s in store.messages(sid, epoch)]
    else:
        sid = store.create(task, provider, model, system)
        history, epoch, stripped, seqs = [], 1, False, []
    run = store.start_run(sid, provider, model, system)
    rec = SessionRecorder(store, sid, run, root, epoch=epoch)
    if len(history) == len(seqs):
        rec.adopt(history, seqs)
    else:  # the trailing user messages were merged into one
        rec.adopt(history[:-1], seqs[: len(history) - 1])
    return rec, history, stripped


@dataclass
class UndoResult:
    run: int | None
    restored: list[str] = field(default_factory=list)  # put back to the old content
    deleted: list[str] = field(default_factory=list)  # created in the run, now removed
    skipped: list[str] = field(default_factory=list)  # refused (outside repo)


def undo_run(store: SessionStore, sid: str, root: Path, run: int | None = None) -> UndoResult:
    """Restore every file the given run (default: the latest run with changes
    that are not undone yet) wrote with write_file or edit_file."""
    root = Path(root).resolve()
    run = run if run is not None else store.last_undoable_run(sid)
    result = UndoResult(run)
    if run is None:
        return result
    done: list[int] = []
    for snap in store.snapshots(sid, run):  # newest first
        target = (root / snap["path"]).resolve()
        if not target.is_relative_to(root):
            result.skipped.append(snap["path"])
            continue
        if snap["existed"]:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(snap["content"])
            result.restored.append(snap["path"])
        elif target.exists():
            target.unlink()
            result.deleted.append(snap["path"])
        done.append(snap["seq"])
    store.mark_restored(sid, done)
    return result
