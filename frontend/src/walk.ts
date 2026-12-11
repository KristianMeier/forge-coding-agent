import type { Choice, Demo, Run, Step } from "./types";

export interface Entry {
  from: "du" | "modellen" | "forge";
  label: string;
  text: string;
  step: number;
}

/** One line for a tool call, e.g. `bash: git push origin main`. */
export function callText(tool = "", input: Record<string, unknown> = {}): string {
  return `${tool}: ${String(input.command ?? input.path ?? "")}`;
}

/** What the model would be sent after step n: the conversation so far. */
export function conversation(steps: Step[], n: number): Entry[] {
  let out: Entry[] = [];
  for (const s of steps.slice(0, n + 1)) {
    const d = s.data;
    if (s.kind === "task") out.push({ from: "du", label: "Opgaven", text: d.text ?? "", step: s.n });
    if (s.kind === "model")
      out.push({ from: "modellen", label: callText(d.tool, d.input), text: d.text ?? "", step: s.n });
    if (s.kind === "tool")
      out.push({ from: "forge", label: d.blocked ? "Afslag" : d.error ? "Fejl" : "Resultat", text: d.output ?? "", step: s.n });
    if (s.kind === "compact") out = [{ from: "forge", label: "Opgaven og et referat", text: d.text ?? "", step: s.n }];
    if (s.kind === "done") out.push({ from: "modellen", label: "Svar", text: d.text ?? "", step: s.n });
  }
  return out;
}

export function runFor(demo: Demo, choice: Choice | null): Run {
  return demo.runs.find((r) => r.choice === choice) ?? demo.runs[0];
}

/** The step where the visitor has to answer, if this demo has one. */
export function questionAt(run: Run): number | null {
  return run.steps.find((s) => s.kind === "gate" && s.data.choice && s.data.action === "ask")?.n ?? null;
}

export interface Position {
  demo: string;
  choice: Choice | null;
  step: number;
}

const WORD = { yes: "ja", no: "nej" } as const;

export function toHash(p: Position): string {
  return "#" + [p.demo, p.choice && WORD[p.choice], p.step + 1].filter(Boolean).join("/");
}

export function fromHash(hash: string): Position | null {
  const m = /^#([a-z-]+)(?:\/(ja|nej))?\/(\d+)$/.exec(hash);
  if (!m) return null;
  return { demo: m[1], choice: m[2] === "ja" ? "yes" : m[2] === "nej" ? "no" : null, step: Math.max(0, Number(m[3]) - 1) };
}
