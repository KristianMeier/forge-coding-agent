"""Context management: token counts per message, compaction and file excerpts.

Token counts
    Every message gets a token count. It starts as an *estimate* (a character
    heuristic, deliberately on the high side). As soon as the provider reports
    the real prompt size of the next request, the growth since the previous
    request is *measured* exactly and spread over the messages that caused it.
    Measuring this way is free: no extra API calls.

Compaction
    History is append-only while the run goes on. Editing or deleting earlier
    turns would invalidate the model's replayed thinking blocks and restart the
    prompt cache on every request. When the context passes its budget, the
    whole history is summarized once and the run continues from one message:
    the original task, the summary and the current todo list ("simple
    compaction"). It only ever happens right before a model request, after the
    tool results of the previous turn are in, so no tool round is cut in half.

File excerpts
    A file too large to show whole is returned as an outline of its definitions
    plus the first lines, with a hint to read the rest by line range.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass

from ..providers.base import Message, TextBlock, ToolResultBlock, ToolSpec, ToolUseBlock, Usage

# --------------------------------------------------------------------------
# Context windows and budgets
# --------------------------------------------------------------------------

CONTEXT_WINDOWS = {
    "claude-sonnet-5-5": 1_000_000,
    "claude-haiku-5-5": 1_000_000,
    "claude-opus-5-5": 1_000_000,
}
DEFAULT_WINDOW = 128_000  # unknown / OpenAI-compatible models

# We compact long before the hard window: every turn re-sends the whole prompt,
# so a long context costs money and time on every turn. Haiku 5.5 bills a higher
# rate once the prompt passes 100K tokens, so its budget stops there.
DEFAULT_BUDGET = 200_000
MODEL_BUDGETS = {"claude-haiku-5-5": 100_000}


def _base_name(model: str) -> str:
    """``anthropic/claude-haiku-5.5:batch`` (OpenRouter) -> ``claude-haiku-5-5``."""
    vendor, _, name = model.rpartition("/")
    return name.split(":")[0].replace(".", "-") if vendor == "anthropic" else model


def context_window(model: str) -> int:
    return CONTEXT_WINDOWS.get(_base_name(model), DEFAULT_WINDOW)


def default_budget(model: str) -> int:
    return min(context_window(model), MODEL_BUDGETS.get(_base_name(model), DEFAULT_BUDGET))


# --------------------------------------------------------------------------
# Estimates
# --------------------------------------------------------------------------

# Claude averages roughly 3.5 characters per token on English and code; other
# scripts and accented letters cost more. Counting every non-ASCII character as
# a whole token keeps the estimate on the safe (high) side.
CHARS_PER_TOKEN = 3.5
MESSAGE_OVERHEAD = 4
BLOCK_OVERHEAD = 10


def estimate_tokens(text: str) -> int:
    if not text:
        return 0
    ascii_chars = len(text.encode("ascii", "ignore"))
    return math.ceil(ascii_chars / CHARS_PER_TOKEN + (len(text) - ascii_chars))


def estimate_message(msg: Message) -> int:
    n = MESSAGE_OVERHEAD
    for b in msg.content:
        if isinstance(b, TextBlock):
            n += estimate_tokens(b.text)
        elif isinstance(b, ToolUseBlock):
            n += BLOCK_OVERHEAD + estimate_tokens(b.name) + estimate_tokens(json.dumps(b.input, ensure_ascii=False))
        elif isinstance(b, ToolResultBlock):
            n += BLOCK_OVERHEAD + estimate_tokens(b.content)
    return n


def estimate_overhead(system: str, tools: list[ToolSpec]) -> int:
    return estimate_tokens(system) + sum(
        BLOCK_OVERHEAD + estimate_tokens(t.name + t.description + json.dumps(t.input_schema)) for t in tools
    )


def prompt_tokens(usage: Usage) -> int:
    """Full prompt size of one request. With prompt caching, Anthropic splits it
    over three fields; OpenAI-compatible servers report it all as input."""
    return usage.input_tokens + usage.cache_read_input_tokens + usage.cache_creation_input_tokens


# --------------------------------------------------------------------------
# Per-message accounting
# --------------------------------------------------------------------------


@dataclass
class TokenCount:
    tokens: int
    measured: bool = False  # True once the provider's usage confirmed it


class ContextManager:
    """Tracks the size of the conversation and decides when to compact.

    The agent loop calls ``count`` for every message it appends and
    ``record_request`` after every model call. Counts live in a dict keyed by
    message identity, so ``Message`` stays a plain provider type.
    """

    def __init__(
        self,
        budget: int,
        compact_at: float = 0.8,
        max_tool_result_tokens: int = 12_000,
        max_compactions: int = 8,
    ) -> None:
        if not 0 < compact_at <= 1:
            raise ValueError("compact_at must be in (0, 1]")
        self.budget = budget
        self.compact_at = compact_at
        self.max_tool_result_tokens = max_tool_result_tokens
        self.max_compactions = max_compactions
        self.counts: dict[int, TokenCount] = {}
        self.overhead: int | None = None  # system prompt + tool definitions
        self.peak = 0  # largest measured prompt
        self.compactions = 0
        self._last_prompt: int | None = None
        self._last_sent = 0

    # -- counting ------------------------------------------------------
    def count(self, msg: Message, at_least: int = 0) -> TokenCount:
        c = self.counts.get(id(msg))
        if c is None:
            c = self.counts[id(msg)] = TokenCount(max(estimate_message(msg), at_least))
        return c

    def tokens(self, msg: Message) -> int:
        return self.count(msg).tokens

    def record_request(self, sent: list[Message], usage: Usage) -> None:
        """Learn from the real prompt size of a request that sent ``sent``."""
        p = prompt_tokens(usage)
        if p <= 0:  # some OpenAI-compatible servers report no usage
            return
        for m in sent:
            self.count(m)
        self.peak = max(self.peak, p)
        if self._last_prompt is None:
            # First request of a history: its messages stay estimates, and the
            # rest of the prompt is system prompt plus tool definitions (which do
            # not change during a run, so the first value is kept).
            if self.overhead is None:
                self.overhead = max(0, p - sum(self.tokens(m) for m in sent))
        else:
            group = sent[self._last_sent:]
            delta = p - self._last_prompt
            if group and delta > 0:
                est = [self.tokens(m) for m in group]
                total = sum(est) or 1
                shares = [delta * e // total for e in est]
                shares[-1] += delta - sum(shares)  # the group adds up exactly
                for m, share in zip(group, shares):
                    self.counts[id(m)] = TokenCount(share, measured=True)
        self._last_prompt, self._last_sent = p, len(sent)

    def projected(self, messages: list[Message], system: str = "", tools: list[ToolSpec] | None = None) -> int:
        """Size of the next request: the last measured prompt plus whatever was
        appended since, or a pure estimate before the first measurement."""
        if self._last_prompt is not None:
            return self._last_prompt + sum(self.tokens(m) for m in messages[self._last_sent:])
        overhead = self.overhead if self.overhead is not None else estimate_overhead(system, tools or [])
        return overhead + sum(self.tokens(m) for m in messages)

    @property
    def threshold(self) -> int:
        return int(self.budget * self.compact_at)

    def should_compact(self, messages: list[Message], system: str = "", tools: list[ToolSpec] | None = None) -> bool:
        return (
            len(messages) >= 3  # something to compact besides the task
            and self.compactions < self.max_compactions
            and messages[-1].role == "user"  # never in the middle of a tool round
            and self.projected(messages, system, tools) > self.threshold
        )

    def reset(self) -> None:
        """Start counting a fresh history after compaction."""
        self.counts.clear()
        self._last_prompt, self._last_sent = None, 0
        self.compactions += 1

    # -- tool output -----------------------------------------------------
    def fit_tool_result(self, content: str) -> str:
        """Cap any single tool result by tokens (tools also cap by characters;
        this is the safety net that holds for every tool, present and future)."""
        if estimate_tokens(content) <= self.max_tool_result_tokens:
            return content
        limit = int(self.max_tool_result_tokens * CHARS_PER_TOKEN)
        # Non-ASCII text packs more tokens per char: shrink until it fits.
        while limit > 50 and estimate_tokens(content[:limit]) > self.max_tool_result_tokens:
            limit = limit * 3 // 4
        head, tail = limit * 2 // 3, limit // 3
        omitted = estimate_tokens(content[head:len(content) - tail])
        return (
            f"{content[:head]}\n\n[... about {omitted:,} tokens omitted to save context. Narrow the request: "
            f"read_file with start_line/end_line, grep, or pipe the command through head/tail ...]\n\n"
            f"{content[-tail:]}"
        )


# --------------------------------------------------------------------------
# Compaction
# --------------------------------------------------------------------------

# Adapted from Anthropic's recommended summarization prompt for client-side
# compaction. The last sentence matters: the request still carries the tools
# (dropping them would change the prompt), so the model must be told not to
# call any.
COMPACT_PROMPT = (
    "The conversation is getting long, so it will be compacted now. Summarize the work so far inside "
    "<summary></summary> tags, so the task can be continued in a new context window without redoing work. "
    "Preserve: (1) problems that came up and how they were handled; (2) approaches tried or set aside, and why; "
    "(3) every requirement, decision and constraint from the task, stated exactly; (4) exactly where things stand: "
    "files read or changed (with paths and what changed), commands run and their outcome, tests passing or "
    "failing; (5) what is still open and the next step; (6) details that are hard to reconstruct - names, "
    "numbers, line numbers, exact error messages - kept exactly. Be complete on these, concise on everything "
    "else. Do not call any tools while writing this summary; respond with text only."
)

_SUMMARY = re.compile(r"<summary>(.*?)(?:</summary>|$)", re.S)


def extract_summary(text: str) -> str | None:
    m = _SUMMARY.search(text)
    summary = (m.group(1) if m else "").strip()
    return summary or None


def fallback_summary(messages: list[Message], max_items: int = 40) -> str:
    """A mechanical summary for when the model fails to write one: which tools
    ran on what, whether they failed, and the model's last words."""
    lines: list[str] = []
    results: dict[str, ToolResultBlock] = {
        b.tool_use_id: b for m in messages for b in m.content if isinstance(b, ToolResultBlock)
    }
    for m in messages:
        for b in m.tool_uses:
            args = json.dumps(b.input, ensure_ascii=False)
            if len(args) > 120:
                args = args[:117] + "..."
            r = results.get(b.id)
            outcome = "no result" if r is None else ("FAILED: " + r.content.splitlines()[0][:100] if r.is_error and
                                                     r.content else "ok")
            lines.append(f"- {b.name} {args} -> {outcome}")
    if len(lines) > max_items:
        lines = [f"- ({len(lines) - max_items} earlier tool calls omitted)"] + lines[-max_items:]
    last_text = next((m.text for m in reversed(messages) if m.role == "assistant" and m.text.strip()), "")
    out = "Tool calls so far (automatic record; the model summary was unavailable):\n" + ("\n".join(lines) or "- none")
    if last_text:
        out += f"\n\nYour last note before compaction:\n{last_text.strip()[:2000]}"
    return out


def resume_message(task: str, summary: str, todos: list[dict] | None = None) -> Message:
    parts = [
        task,
        "\n\n---\nThis conversation was compacted to save context. Summary of the work so far:\n"
        f"<summary>\n{summary}\n</summary>",
    ]
    if todos:
        items = "\n".join(f"- [{t.get('status', 'pending')}] {t.get('content', '')}" for t in todos)
        parts.append(f"\n\nCurrent todo list:\n{items}")
    parts.append(
        "\n\nContinue the task from where the summary leaves off. Files on disk reflect all changes so far; "
        "re-read a file before editing it."
    )
    return Message("user", [TextBlock("".join(parts))])


# --------------------------------------------------------------------------
# File excerpts
# --------------------------------------------------------------------------

_DEFINITION = re.compile(
    r"^\s*(?:async\s+)?(?:def|class)\s+\w+"  # python
    r"|^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:function\*?|class|interface|enum)\s+\w+"  # js/ts
    r"|^\s*(?:export\s+)?type\s+\w+\s*="  # ts type alias
    r"|^\s*func\s+(?:\([^)]*\)\s*)?\w+"  # go
    r"|^\s*(?:pub(?:\([^)]*\))?\s+)?(?:fn|struct|trait|impl|enum)\b"  # rust
    r"|^\s*(?:public|private|protected)\s+[\w<>\[\], ]+\s+\w+\s*\("  # java / c#
    r"|^#{1,3}\s+\S"  # markdown headings
)


def outline(lines: list[str], max_items: int = 80) -> list[tuple[int, str]]:
    found = [(i + 1, ln.strip()) for i, ln in enumerate(lines) if _DEFINITION.match(ln)]
    if len(found) > max_items:  # spread evenly, always keeping the first and last
        last = len(found) - 1
        found = [found[round(k * last / (max_items - 1))] for k in range(max_items)]
    return found


def excerpt(lines: list[str], max_chars: int, width: int) -> str:
    """Outline plus as many leading lines as fit in ``max_chars``."""
    note_room = 200
    out: list[str] = []
    marks = outline(lines)
    if marks:
        out.append("Outline (line: definition):")
        out.extend(f"{n:>{width}}: {text[:120]}" for n, text in marks)
        out.append("")
    used = note_room + sum(len(x) + 1 for x in out)
    shown = 0
    body: list[str] = []
    for i, ln in enumerate(lines, start=1):
        row = f"{i:>{width}}|{ln}"
        if used + len(row) + 1 > max_chars:
            break
        body.append(row)
        used += len(row) + 1
        shown = i
    note = (
        f"[Excerpt: lines 1-{shown} of {len(lines)}. The file is too large to show whole. Read more with "
        f"start_line/end_line, or use grep/find_symbol to jump to what you need.]"
    )
    return "\n".join([note, *out, *body])
