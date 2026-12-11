import type { Choice, Run, Step, StepData } from "./types";
import { callText } from "./walk";

export const VERDICT = { allow: "Ja", ask: "Spørg først", deny: "Nej" } as const;

export function Diff({ text }: { text: string }) {
  const lines = text.split("\n").filter((l) => l && !/^(---|\+\+\+) \/dev\/null/.test(l) && !l.startsWith("---"));
  return (
    <pre className="paper diff" tabIndex={0} aria-label="Ændringer i filerne">
      {lines.map((l, i) => {
        const kind = l.startsWith("+++") ? "file" : l.startsWith("@@") ? "skip" : l[0] === "+" ? "add" : l[0] === "-" ? "del" : "";
        if (kind === "skip") return null;
        return <span key={i} className={kind}>{(kind === "file" ? l.replace(/^\+\+\+ b\//, "") : l) + "\n"}</span>;
      })}
    </pre>
  );
}

function Call({ data }: { data: StepData }) {
  const { old_string, new_string, content } = (data.input ?? {}) as Record<string, string | undefined>;
  return (
    <>
      <pre className="paper" tabIndex={0} aria-label="Det modellen beder om">{callText(data.tool, data.input)}</pre>
      {old_string !== undefined && <Diff text={`-${old_string}\n+${new_string}`} />}
      {content !== undefined && <pre className="paper" tabIndex={0} aria-label="Filens indhold">{content}</pre>}
    </>
  );
}

export function StepDetail({ step, run, answer, onAnswer }: {
  step: Step;
  run: Run;
  answer: Choice | null;
  onAnswer: (c: Choice) => void;
}) {
  const d = step.data;
  switch (step.kind) {
    case "task":
      return <blockquote>{d.text}</blockquote>;
    case "send":
      return (
        <ul className="sent">
          <li>1 fast instruktion</li>
          <li>9 værktøjer, modellen må bede om</li>
          <li>{d.count === 1 ? "1 besked: din opgave" : `${d.count} beskeder: opgaven og alt siden`}</li>
        </ul>
      );
    case "model":
      return (
        <>
          <blockquote className="by-model">{d.text}</blockquote>
          <Call data={d} />
        </>
      );
    case "gate":
      return (
        <>
          <pre className="paper" tabIndex={0} aria-label="Det reglerne ser på">{callText(d.tool, d.input)}</pre>
          <p className={`verdict ${d.action}`}>{VERDICT[d.action!]}</p>
          {d.reason && <p className="quiet">forges begrundelse: <code>{d.reason}</code></p>}
          {d.choice && d.action === "ask" && (
            <div className="answer" role="group" aria-label="Må agenten køre kommandoen?">
              <button type="button" aria-pressed={answer === "yes"} onClick={() => onAnswer("yes")}>Ja, kør den</button>
              <button type="button" aria-pressed={answer === "no"} onClick={() => onAnswer("no")}>Nej, stop den</button>
            </div>
          )}
        </>
      );
    case "answer":
      return null;
    case "tool":
      return <pre className={`paper output${d.error ? " bad" : ""}${d.blocked ? " wrap" : ""}`} tabIndex={0} aria-label="Resultat">{d.output}</pre>;
    case "summary":
    case "compact":
      return <pre className="paper output wrap" tabIndex={0} aria-label="Referat">{d.text}</pre>;
    case "done":
      return (
        <>
          <blockquote className="by-model">{d.text}</blockquote>
          <p className="quiet">{d.turns} runder, {d.tool_calls} værktøjskald{run.diff ? ". Det blev ændret:" : ". Ingen filer blev ændret."}</p>
          {run.diff && <Diff text={run.diff} />}
        </>
      );
  }
}
