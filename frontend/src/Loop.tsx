import { useEffect, useState } from "react";
import type { Step } from "./types";

type Node = "samtalen" | "modellen" | "reglerne" | "vaerktoej" | "du";
type Point = [number, number];

interface Scene {
  node: Node;
  edge?: [Node, Node];
  label?: string;
  tone: "model" | "forge" | "you" | "deny";
  gate?: "open" | "shut";
}

/** What the diagram shows for a step. */
function scene(step: Step): Scene {
  const d = step.data;
  switch (step.kind) {
    case "task":
      return { node: "du", edge: ["du", "samtalen"], label: "opgaven", tone: "you" };
    case "send":
      return { node: "samtalen", edge: ["samtalen", "modellen"], label: "hele samtalen", tone: "forge" };
    case "summary":
      return { node: "samtalen", edge: ["samtalen", "modellen"], label: "lav et referat", tone: "forge" };
    case "compact":
      return { node: "samtalen", edge: ["modellen", "samtalen"], label: "referatet", tone: "model" };
    case "model":
      return { node: "modellen", edge: ["modellen", "reglerne"], label: "et ønske", tone: "model" };
    case "gate":
      if (d.action === "allow") return { node: "reglerne", edge: ["reglerne", "vaerktoej"], label: "ja", tone: "forge", gate: "open" };
      if (d.action === "ask") return { node: "reglerne", edge: ["reglerne", "du"], label: "må den?", tone: "you", gate: "shut" };
      return { node: "reglerne", tone: "deny", gate: "shut" };
    case "answer":
      return d.answer === "yes"
        ? { node: "du", edge: ["du", "reglerne"], label: "ja", tone: "you", gate: "open" }
        : { node: "du", edge: ["du", "reglerne"], label: "nej", tone: "deny", gate: "shut" };
    case "tool":
      return d.blocked
        ? { node: "samtalen", edge: ["reglerne", "samtalen"], label: "afslag", tone: "deny", gate: "shut" }
        : { node: "vaerktoej", edge: ["vaerktoej", "samtalen"], label: d.error ? "en fejl" : "resultatet", tone: "forge", gate: "open" };
    case "done":
      return { node: "modellen", edge: ["modellen", "du"], label: "svaret", tone: "model" };
  }
}

const TEXT: Record<Node, [string, string]> = {
  samtalen: ["Samtalen", "alt, der er sagt"],
  modellen: ["Modellen", "vælger næste skridt"],
  reglerne: ["Reglerne", "ja, spørg eller nej"],
  vaerktoej: ["Værktøjet", "læser, retter, kører"],
  du: ["Du", ""],
};
const RING: [Node, Node][] = [
  ["samtalen", "modellen"], ["modellen", "reglerne"], ["reglerne", "vaerktoej"], ["vaerktoej", "samtalen"],
];

function layout(narrow: boolean) {
  const [w, h, bw, bh, r] = narrow ? [360, 372, 146, 62, 31] : [700, 366, 196, 74, 38];
  const left = bw / 2 + 2;
  const right = w - bw / 2 - 2;
  const top = bh / 2 + 2;
  const bottom = h - bh / 2 - 2;
  const at: Record<Node, Point> = {
    modellen: [left, top], reglerne: [right, top], vaerktoej: [right, bottom], samtalen: [left, bottom], du: [w / 2, h / 2],
  };
  return { w, h, bw, bh, r, at };
}

type Layout = ReturnType<typeof layout>;

/** Where a line towards `to` leaves the outline of `from`. */
function rim(l: Layout, from: Node, to: Point, gap: number): Point {
  const [x, y] = l.at[from];
  const [dx, dy] = [to[0] - x, to[1] - y];
  const len = Math.hypot(dx, dy);
  const reach = from === "du" ? l.r : Math.min(
    dx ? (l.bw / 2) / (Math.abs(dx) / len) : Infinity,
    dy ? (l.bh / 2) / (Math.abs(dy) / len) : Infinity,
  );
  return [x + (dx / len) * (reach + gap), y + (dy / len) * (reach + gap)];
}

function pathOf(l: Layout, [from, to]: [Node, Node]): { d: string; mid: Point } {
  if (from === "reglerne" && to === "samtalen") {
    // A refusal goes back without passing the tool: bend around you.
    const a: Point = [l.at.reglerne[0] - l.bw * 0.32, l.at.reglerne[1] + l.bh / 2 + 4];
    const b = rim(l, to, [l.w, l.at.samtalen[1]], 10);
    const c: Point = [a[0] - 4, b[1] - 14];
    return { d: `M${a} Q${c} ${b}`, mid: [(a[0] + 2 * c[0] + b[0]) / 4, (a[1] + 2 * c[1] + b[1]) / 4] };
  }
  const a = rim(l, from, l.at[to], 5);
  const b = rim(l, to, l.at[from], 10);
  return { d: `M${a} L${b}`, mid: [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2] };
}

function useNarrow(): boolean {
  const query = "(max-width: 640px)";
  const [narrow, setNarrow] = useState(() => matchMedia(query).matches);
  useEffect(() => {
    const m = matchMedia(query);
    const on = () => setNarrow(m.matches);
    m.addEventListener("change", on);
    return () => m.removeEventListener("change", on);
  }, []);
  return narrow;
}

export function Loop({ step }: { step: Step }) {
  const l = layout(useNarrow());
  const s = scene(step);
  const active = s.edge && pathOf(l, s.edge);
  const labelWidth = (s.label?.length ?? 0) * 8.4 + 22;
  const gateAt: Point = [l.at.reglerne[0], (l.at.reglerne[1] + l.at.vaerktoej[1]) / 2];

  return (
    <svg className={`loop tone-${s.tone}`} viewBox={`0 0 ${l.w} ${l.h}`} role="img"
      aria-label={`${TEXT[s.node][0]} er i gang. ${step.title}.`}>
      <defs>
        <marker id="tip" viewBox="0 0 10 10" refX="6" refY="5" markerWidth="4.2" markerHeight="4.2" orient="auto-start-reverse">
          <path d="M0 0 L10 5 L0 10 z" className="loop-tip" />
        </marker>
      </defs>
      {RING.map((e) => (
        <path key={e.join()} d={pathOf(l, e).d} className="loop-edge" />
      ))}
      <g className={`loop-gate ${s.gate ?? ""}`} style={{ transformOrigin: `${gateAt[0] - 17}px ${gateAt[1]}px` }}>
        <line x1={gateAt[0] - 17} y1={gateAt[1]} x2={gateAt[0] + 19} y2={gateAt[1]} />
      </g>
      <circle cx={gateAt[0] - 17} cy={gateAt[1]} r="4.5" className="loop-hinge" />
      {active && (
        <g key={step.n}>
          <path d={active.d} className={`loop-active${step.data.blocked ? " refused" : ""}`} markerEnd="url(#tip)" />
          <circle r="7" className="loop-dot" style={{ offsetPath: `path("${active.d}")` }} />
        </g>
      )}
      {(Object.keys(TEXT) as Node[]).map((n) => {
        const [x, y] = l.at[n];
        const [name, sub] = TEXT[n];
        return (
          <g key={n} className={`loop-node ${n === s.node ? "on" : ""}`}>
            {n === "du"
              ? <circle cx={x} cy={y} r={l.r} />
              : <rect x={x - l.bw / 2} y={y - l.bh / 2} width={l.bw} height={l.bh} rx={n === "reglerne" ? 3 : 14} />}
            <text x={x} y={sub ? y - 4 : y + 6} className="loop-name">{name}</text>
            {sub && <text x={x} y={y + 17} className="loop-sub">{sub}</text>}
          </g>
        );
      })}
      {active && s.label && (
        <g className="loop-label">
          <rect x={active.mid[0] - labelWidth / 2} y={active.mid[1] - 14} width={labelWidth} height="28" rx="14" />
          <text x={active.mid[0]} y={active.mid[1] + 5}>{s.label}</text>
        </g>
      )}
    </svg>
  );
}
