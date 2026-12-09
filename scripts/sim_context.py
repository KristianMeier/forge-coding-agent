"""Simulate a long session with the fake model to see what compaction does.

The fake model reads 40 large files one by one. It reports a prompt size equal
to forge's own token estimate of the request, so the numbers show the
mechanism (how big the prompt gets, how much is re-sent), not real tokenizer
counts or the effect on answer quality.

    uv run python scripts/sim_context.py
"""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from forge.agent import Agent, build_system_prompt
from forge.agent.context import COMPACT_PROMPT, ContextManager, estimate_message, estimate_overhead
from forge.providers.fake import FakeProvider, call, say
from forge.sandbox.local import LocalExecutor
from forge.tools import ToolContext, default_tools

FILES = 40


def simulate(budget: int):
    root = Path(tempfile.mkdtemp())
    try:
        for i in range(FILES):
            body = "\n".join(f"def f{i}_{j}(x):\n    return x * {j}  # padding padding" for j in range(300))
            (root / f"m{i}.py").write_text(body, encoding="utf-8")
        tools = default_tools()
        system = build_system_prompt(root)
        overhead = estimate_overhead(system, [t.spec() for t in tools])
        plan = [call("read_file", path=f"m{i}.py") for i in range(FILES)] + [say("done")]

        def next_step(messages):
            last = messages[-1].content[-1]
            if getattr(last, "text", "") == COMPACT_PROMPT:
                return say("<summary>Read the files so far; continue with the next one.</summary>")
            return plan.pop(0)

        fake = FakeProvider([next_step] * 200,
                            prompt_tokens=lambda s, m: overhead + sum(estimate_message(x) for x in m))
        agent = Agent(fake, tools, ToolContext(root=root, executor=LocalExecutor(root)), system=system,
                      context=ContextManager(budget), max_turns=100)
        return agent.run(f"Read m0.py .. m{FILES - 1}.py one by one")
    finally:
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    for budget in (10_000_000, 100_000):
        r = simulate(budget)
        print(f"budget {budget:>10,}: {r.status}, largest prompt {r.peak_context:,}, "
              f"compactions {r.compactions}, input sent in total {r.usage.input_tokens:,}")
