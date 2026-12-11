import { expect, test } from "vitest";
import type { Run, Step } from "./types";
import { conversation, fromHash, questionAt, toHash } from "./walk";

const step = (n: number, kind: Step["kind"], data: Step["data"] = {}): Step => ({
  n, kind, data, turn: 1, title: "", explain: "", code: "", tokens: 0, messages: 0,
});

const steps = [
  step(0, "task", { text: "ret den" }),
  step(1, "send"),
  step(2, "model", { text: "jeg læser", tool: "read_file", input: { path: "a.py" } }),
  step(3, "gate", { action: "ask", choice: true }),
  step(4, "tool", { output: "nej", error: true, blocked: true }),
  step(5, "compact", { text: "referat" }),
  step(6, "done", { text: "færdig" }),
];

test("the conversation grows with each message and is replaced by the summary", () => {
  expect(conversation(steps, 1).map((e) => e.label)).toEqual(["Opgaven"]);
  expect(conversation(steps, 4).map((e) => e.label)).toEqual(["Opgaven", "read_file: a.py", "Afslag"]);
  expect(conversation(steps, 6).map((e) => e.label)).toEqual(["Opgaven og et referat", "Svar"]);
});

test("only a question for the visitor stops the walk", () => {
  expect(questionAt({ steps } as Run)).toBe(3);
  expect(questionAt({ steps: [step(0, "gate", { action: "ask" })] } as Run)).toBeNull();
});

test("the address keeps the place", () => {
  for (const p of [{ demo: "ret-en-fejl", choice: null, step: 4 }, { demo: "spoerg-foerst", choice: "no" as const, step: 16 }])
    expect(fromHash(toHash(p))).toEqual(p);
  expect(fromHash("#reglerne")).toBeNull();
});
