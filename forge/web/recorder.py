"""Run a scripted demo through the real agent loop and record every step.

Only the model's answers are written in advance. The loop, the policy, the
tools, the token accounting and the commands are the ones `forge run` uses, so
what the site shows is what happened.
"""

from __future__ import annotations

import os
import shutil
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

from ..agent import Agent, build_system_prompt
from ..agent.context import COMPACT_PROMPT, ContextManager, estimate_message, estimate_overhead
from ..bench.runner import make_patch
from ..providers.base import Message, Provider, TextBlock, ToolUseBlock, Turn, Usage
from ..sandbox.local import LocalExecutor
from ..sandbox.policy import Mode, PermissionGate, Policy
from ..tools import ToolContext, default_tools


@dataclass
class Beat:
    """One scripted model turn, with the notes shown while it plays."""

    say: str = ""
    tool: str = ""
    args: dict[str, Any] = field(default_factory=dict)
    model_note: str = ""
    gate_note: str = ""
    tool_note: str = ""


@dataclass
class Demo:
    id: str
    title: str
    intro: str
    task: str
    files: dict[str, str]
    beats: Callable[[str | None], list[Beat]]  # the visitor's answer -> the script
    choices: tuple[str | None, ...] = (None,)
    answer: str = "no"  # used when a question comes up that the visitor cannot answer
    mode: Mode = Mode.AUTO
    budget: int = 200_000
    summary: str = ""
    setup: Callable[[Path], None] | None = None


@dataclass
class Step:
    n: int
    turn: int
    kind: str
    title: str
    explain: str
    code: str
    tokens: int
    messages: int
    data: dict[str, Any]


@dataclass
class Recording:
    choice: str | None
    status: str
    turns: int
    tool_calls: int
    budget: int
    threshold: int
    diff: str
    steps: list[Step]

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


TOOL_LABELS = {
    "read_file": "læse en fil", "edit_file": "rette en fil", "write_file": "skrive en fil",
    "bash": "køre en kommando", "list_dir": "se mappens indhold", "grep": "søge i filerne",
}
TOOL_CODE = {"read_file": "read_file", "edit_file": "edit_file", "write_file": "write_file", "bash": "bash"}


class _Recorder:
    def __init__(self, demo: Demo, choice: str | None) -> None:
        self.demo, self.choice = demo, choice
        self.steps: list[Step] = []
        self.beat = Beat()
        self.turn = 0
        self.agent: Agent | None = None
        self.sends = 0

    def add(self, kind: str, title: str, explain: str, code: str, tokens: int | None = None, **data: Any) -> None:
        a = self.agent
        assert a is not None
        if tokens is None:
            tokens = a.context.projected(a.messages, a.system, [t.spec() for t in a.tools.values()])
        self.steps.append(Step(len(self.steps), self.turn, kind, title, explain, code, tokens, len(a.messages), data))


class _ScriptedModel(Provider):
    """Plays the beats. Reports forge's own estimate as the prompt size."""

    name = "demo"
    model = "demo"

    def __init__(self, rec: _Recorder, beats: list[Beat], overhead: int) -> None:
        self.rec, self.beats, self.overhead = rec, list(beats), overhead

    def complete(self, system, messages, tools, on_event=None) -> Turn:
        rec, prompt = self.rec, self.overhead + sum(estimate_message(m) for m in messages)
        last = messages[-1].content[-1]
        if isinstance(last, TextBlock) and last.text == COMPACT_PROMPT:
            rec.add("summary", "forge beder modellen om et referat",
                    f"Samtalen fylder nu over grænsen på {rec.agent.context.threshold:,} tokens. ".replace(",", ".")
                    + "I stedet for at løbe tør for plads sender forge samtalen en sidste gang og beder modellen "
                    "skrive et referat: hvad er gjort, hvad mangler, og hvilke detaljer skal huskes.",
                    "should_compact", tokens=prompt, text=rec.demo.summary)
            return Turn(Message("assistant", [TextBlock(f"<summary>{rec.demo.summary}</summary>")]), "end_turn",
                        Usage(prompt, estimate_message(Message("assistant", [TextBlock(rec.demo.summary)]))))
        rec.turn += 1
        rec.sends += 1
        n = len(messages)
        if rec.sends == 1:
            note = ("Modellen kan ikke se din computer. Den får kun den tekst, forge sender: en fast instruktion, en "
                    "liste over værktøjer, den må bede om, og din opgave. Derfor fylder den første besked allerede "
                    "en del tokens. En token er et stykke tekst på cirka tre-fire tegn.")
        elif rec.sends == 2:
            note = (f"Modellen husker intet fra sidst. forge sender derfor hele samtalen igen, nu {n} beskeder, "
                    "så modellen kan se, hvad den bad om, og hvad der kom ud af det.")
        else:
            note = f"Hele samtalen sendes igen. Den er nu på {n} beskeder, og måleren vokser for hver runde."
        rec.add("send", "forge sender samtalen til modellen", note, "send", tokens=prompt, count=n)
        beat = rec.beat = self.beats.pop(0)
        content: list[Any] = [TextBlock(beat.say)] if beat.say else []
        if beat.tool:
            content.append(ToolUseBlock(f"demo_{rec.turn}", beat.tool, dict(beat.args)))
            rec.add("model", f"Modellen beder om at {TOOL_LABELS.get(beat.tool, 'bruge ' + beat.tool)}",
                    beat.model_note or "Modellen kan ikke selv gøre noget. Den svarer med navnet på et værktøj og "
                    "de værdier, værktøjet skal bruges med.", "tool_use", tokens=prompt, text=beat.say,
                    tool=beat.tool, input=beat.args)
        msg = Message("assistant", content)
        return Turn(msg, "tool_use" if beat.tool else "end_turn", Usage(prompt, estimate_message(msg)))


GATE_TITLES = {"allow": "Reglerne siger ja", "ask": "Reglerne siger: spørg først", "deny": "Reglerne siger nej"}


def _gate_default(action: str, tool: str) -> str:
    if action == "allow":
        if tool in ("read_file", "list_dir", "grep"):
            return "Filen ligger i projektet, og at læse ændrer ingenting. Derfor spørger forge ikke."
        return ("Intet værktøj kører, før reglerne har set det. I tilstanden auto må agenten rette filer i projektet "
                "og køre almindelige kommandoer uden at spørge.")
    if action == "ask":
        return "Kommandoen står på listen over ting, der altid kræver et ja, uanset tilstand."
    return "Handlingen er forbudt. Der bliver ikke engang spurgt."


def record(demo: Demo, choice: str | None, workdir: Path, python: str = "python") -> Recording:
    """``workdir`` must not exist yet; it is removed again afterwards."""
    workdir = Path(workdir)
    root, before = workdir / "projekt", workdir / "before"
    root.mkdir(parents=True)
    try:
        for rel, text in demo.files.items():
            p = root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8", newline="\n")
        if demo.setup:
            demo.setup(root)
        shutil.copytree(root, before, ignore=shutil.ignore_patterns(".git"))
        return _run(demo, choice, root, before, python)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def _run(demo: Demo, choice: str | None, root: Path, before: Path, python: str) -> Recording:
    rec = _Recorder(demo, choice)
    executor = LocalExecutor(root)
    tools = default_tools()
    system = build_system_prompt(root, executor.name, executor.network)
    beats = demo.beats(choice)
    for b in beats:
        if "command" in b.args:
            b.args["command"] = b.args["command"].replace("{python}", python)
    overhead = estimate_overhead(system, [t.spec() for t in tools])
    answer = (choice or demo.answer) == "yes"
    policy_gate = PermissionGate(Policy(mode=demo.mode), root, approver=lambda t, a, r: answer)

    def gate(tool, args):
        decision = policy_gate(tool, args)
        _, action, reason = policy_gate.log[-1]
        code = "check_path" if action == "deny" else "check_command" if action == "ask" else "evaluate"
        rec.add("gate", GATE_TITLES[action], rec.beat.gate_note or _gate_default(action, tool.name), code,
                action=action, reason=reason, tool=tool.name, input=args, choice=choice is not None)
        if action == "ask":
            rec.add("answer", "Du siger ja" if answer else "Du siger nej",
                    "Nu, og kun nu, må kommandoen køre." if answer else
                    "Kommandoen kører ikke. Modellen får besked om afslaget som et helt almindeligt svar og må finde "
                    "en anden vej.", "gate", answer="yes" if answer else "no", by_visitor=choice is not None)
        return decision

    def on_event(ev) -> None:
        if ev.kind != "tool_result":
            return
        d = ev.data
        blocked = d["is_error"] and d["content"].startswith("not allowed")
        if blocked:
            title, note, code = ("Afslaget sendes tilbage", "Et afslag er ikke et nedbrud. Det bliver til en "
                                 "fejlbesked, som modellen læser i næste runde.", "run_tool")
        elif d["is_error"]:
            title, note, code = ("Værktøjet melder fejl", "Fejlen bliver til tekst, som modellen kan læse og rette "
                                 "sig efter.", TOOL_CODE.get(d["name"], "run_tool"))
        else:
            title, note, code = ("forge udfører værktøjet", "Det er forge, der gør arbejdet. Resultatet lægges ind i "
                                 "samtalen som tekst.", TOOL_CODE.get(d["name"], "run_tool"))
        rec.add("tool", title, rec.beat.tool_note or note, code, tool=d["name"], output=d["content"],
                error=d["is_error"], blocked=blocked)

    compacting: list[int] = []

    def on_compact(agent: Agent) -> None:
        compacting.append(len(agent.messages))

    def on_message(msg: Message) -> None:
        if compacting and msg.role == "user" and len(rec.agent.messages) == 1:
            old = compacting.pop()
            before_tokens = rec.steps[-1].tokens
            rec.add("compact", "Samtalen bliver erstattet af referatet",
                    f"De {old} gamle beskeder er væk. Tilbage er én besked med opgaven og referatet, og måleren "
                    "falder. Prisen er, at detaljer, der ikke kom med i referatet, er glemt.", "compact",
                    text=msg.text, before=before_tokens, replaced=old)

    agent = Agent(_ScriptedModel(rec, beats, overhead), tools, ToolContext(root=root, executor=executor),
                  system=system, gate=gate, on_event=on_event, context=ContextManager(demo.budget),
                  on_message=on_message, on_compact=on_compact)
    rec.agent = agent
    rec.add("task", "Du skriver en opgave",
            "Alt begynder med almindelig tekst. forge gør den til den første besked i en samtale, som resten af "
            "arbejdet bygger på.", "append", text=demo.task)
    result = agent.run(demo.task)
    diff = make_patch(before, root)
    if result.status != "done":
        raise RuntimeError(f"demo {demo.id} ended with {result.status}: {result.error}")
    rec.add("done", "Modellen svarer uden at bede om et værktøj",
            rec.beat.model_note or "Sådan ved forge, at arbejdet er slut: Når et svar ikke beder om et værktøj, "
            "stopper løkken.", "done", text=result.final_text, turns=result.turns, tool_calls=result.tool_calls)
    return Recording(choice, result.status, result.turns, result.tool_calls, demo.budget, agent.context.threshold,
                     diff, rec.steps)


def record_all(demos: list[Demo], base: Path | None = None, python: str = "python") -> list[tuple[Demo, list[Recording]]]:
    base = Path(base or os.environ.get("FORGE_DEMO_DIR") or tempfile.gettempdir())
    return [(d, [record(d, c, base / f"forge-demo-{d.id}-{c or 'run'}", python) for c in d.choices]) for d in demos]
