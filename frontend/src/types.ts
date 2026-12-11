export type Action = "allow" | "ask" | "deny";
export type Choice = "yes" | "no";

export type StepKind =
  | "task" | "send" | "model" | "gate" | "answer" | "tool" | "summary" | "compact" | "done";

export interface StepData {
  text?: string;
  tool?: string;
  input?: Record<string, unknown>;
  action?: Action;
  reason?: string;
  choice?: boolean;
  answer?: Choice;
  output?: string;
  error?: boolean;
  blocked?: boolean;
  before?: number;
  replaced?: number;
  count?: number;
  turns?: number;
  tool_calls?: number;
}

export interface Step {
  n: number;
  turn: number;
  kind: StepKind;
  title: string;
  explain: string;
  code: string;
  tokens: number;
  messages: number;
  data: StepData;
}

export interface Run {
  choice: Choice | null;
  turns: number;
  tool_calls: number;
  budget: number;
  threshold: number;
  diff: string;
  steps: Step[];
}

export interface DemoSummary {
  id: string;
  title: string;
  intro: string;
  task: string;
  mode: string;
}

export interface Demo extends DemoSummary {
  runs: Run[];
}

export interface CodeExcerpt {
  path: string;
  symbol: string;
  start: number;
  lines: string[];
  url: string;
}

export interface PolicyCheck {
  id: number;
  tool: "bash" | "read_file" | "edit_file";
  value: string;
  mode: "ask" | "auto-edit" | "auto";
  action: Action;
  reason: string;
}
