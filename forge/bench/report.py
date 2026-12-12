"""Turn benchmark results into a Markdown report.

One row per configuration (label): solve rate with a 95 % Wilson interval,
then what it cost to get there. A second table shows every task per
configuration, so a difference in the totals can be traced to the tasks that
caused it.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass

from .runner import Record

# USD per million tokens: input, output, cache read, cache write (5-minute TTL = 1.25x input).
# From Anthropic's published prices as of 2026-12; check the pricing page before quoting a figure.
# Haiku 5.5 doubles as a 5x tier above 100K prompt tokens; forge's default budget for it keeps
# prompts below that, so the low tier is used here.
PRICES = {
    "claude-sonnet-5-5": (2.00, 10.00, 0.10, 2.50),
    "claude-haiku-5-5": (0.10, 0.50, 0.01, 0.125),
}


def cost(r: Record) -> float | None:
    if r.cost_usd is not None:
        return r.cost_usd
    p = PRICES.get(r.model)
    if p is None:
        return None
    return (r.input_tokens * p[0] + r.output_tokens * p[1] + r.cache_read_tokens * p[2]
            + r.cache_write_tokens * p[3]) / 1_000_000


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return 0.0, 0.0
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return max(0.0, centre - half), min(1.0, centre + half)


@dataclass
class Summary:
    label: str
    solver: str
    model: str
    attempts: int
    resolved: int
    errors: int
    mean_turns: float
    mean_tool_calls: float
    mean_prompt_tokens: float
    mean_output_tokens: float
    cache_share: float  # share of prompt tokens served from cache
    mean_seconds: float
    total_cost: float | None

    @property
    def rate(self) -> float:
        return self.resolved / self.attempts if self.attempts else 0.0

    @property
    def interval(self) -> tuple[float, float]:
        return wilson(self.resolved, self.attempts)

    @property
    def cost_per_solved(self) -> float | None:
        if self.total_cost is None or not self.resolved:
            return None
        return self.total_cost / self.resolved


def _prompt(r: Record) -> int:
    return r.input_tokens + r.cache_read_tokens + r.cache_write_tokens


def summarize(records: list[Record]) -> list[Summary]:
    groups: dict[str, list[Record]] = defaultdict(list)
    for r in records:
        groups[r.label or r.solver].append(r)
    out = []
    for label, rs in groups.items():
        n = len(rs)
        prompt = sum(_prompt(r) for r in rs)
        costs = [cost(r) for r in rs]
        out.append(Summary(
            label=label,
            solver=rs[0].solver,
            model=rs[0].model,
            attempts=n,
            resolved=sum(r.resolved for r in rs),
            errors=sum(r.status == "error" for r in rs),
            mean_turns=sum(r.turns for r in rs) / n,
            mean_tool_calls=sum(r.tool_calls for r in rs) / n,
            mean_prompt_tokens=prompt / n,
            mean_output_tokens=sum(r.output_tokens for r in rs) / n,
            cache_share=(sum(r.cache_read_tokens for r in rs) / prompt) if prompt else 0.0,
            mean_seconds=sum(r.seconds for r in rs) / n,
            total_cost=None if any(c is None for c in costs) else sum(costs),  # type: ignore[arg-type]
        ))
    return sorted(out, key=lambda s: (-s.rate, s.label))


def _money(x: float | None) -> str:
    return "-" if x is None else f"${x:.3f}"


def markdown(records: list[Record], title: str = "Benchmark results") -> str:
    sums = summarize(records)
    lines = [f"## {title}", "",
             "| Configuration | Model | Solved | Rate (95 % CI) | Turns | Tool calls | Prompt tokens | Output tokens "
             "| Cache share | Time | Cost | Cost / solved |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for s in sums:
        lo, hi = s.interval
        lines.append(
            f"| {s.label} | {s.model or '-'} | {s.resolved}/{s.attempts} | {s.rate:.0%} ({lo:.0%}-{hi:.0%}) "
            f"| {s.mean_turns:.1f} | {s.mean_tool_calls:.1f} | {s.mean_prompt_tokens:,.0f} "
            f"| {s.mean_output_tokens:,.0f} | {s.cache_share:.0%} | {s.mean_seconds:.0f}s "
            f"| {_money(s.total_cost)} | {_money(s.cost_per_solved)} |")
    lines += ["", "Turns, tool calls, tokens and time are means per attempt. Cost is what the provider "
              "billed, or an estimate from list prices (`forge/bench/report.py`) when it does not say.", ""]

    labels = [s.label for s in sums]
    by_task: dict[str, dict[str, list[Record]]] = defaultdict(lambda: defaultdict(list))
    cats: dict[str, str] = {}
    for r in records:
        by_task[r.task][r.label or r.solver].append(r)
        cats[r.task] = r.category
    lines += ["| Task | Category | " + " | ".join(labels) + " |", "|---|---|" + "---|" * len(labels)]
    for task in sorted(by_task):
        cells = []
        for label in labels:
            rs = by_task[task].get(label, [])
            cells.append(f"{sum(r.resolved for r in rs)}/{len(rs)}" if rs else "-")
        lines.append(f"| {task} | {cats[task]} | " + " | ".join(cells) + " |")
    return "\n".join(lines) + "\n"
