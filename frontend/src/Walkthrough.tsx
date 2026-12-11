import { useCallback, useEffect, useRef, useState } from "react";
import { useGet } from "./api";
import { Code } from "./Code";
import { Loop } from "./Loop";
import { StepDetail } from "./StepDetail";
import type { Choice, Demo, DemoSummary, Run, Step } from "./types";
import { conversation, fromHash, questionAt, runFor, toHash } from "./walk";

const number = new Intl.NumberFormat("da-DK");

function Meter({ step, run }: { step: Step; run: Run }) {
  const part = Math.min(1, step.tokens / run.budget);
  const limit = run.threshold / run.budget;
  return (
    <div className="meter">
      <div className="meter-track" role="meter" aria-label="Så meget fylder samtalen" aria-valuemin={0}
        aria-valuemax={run.budget} aria-valuenow={step.tokens}>
        <div className="meter-heat" style={{ clipPath: `inset(0 ${100 - Math.max(0.8, part * 100)}% 0 0)` }} />
        <div className="meter-limit" style={{ left: `${limit * 100}%` }} />
      </div>
      <p>
        <span>Samtalen fylder {number.format(step.tokens)} af {number.format(run.budget)} tokens</span>
        <span>Referat ved {number.format(run.threshold)}</span>
      </p>
    </div>
  );
}

function Timeline({ run, at, last, onGo }: { run: Run; at: number; last: number; onGo: (n: number) => void }) {
  const turns = new Map<number, Step[]>();
  for (const s of run.steps) turns.set(s.turn, [...(turns.get(s.turn) ?? []), s]);
  return (
    <div className="timeline">
      {[...turns].map(([turn, steps]) => (
        <div key={turn} className="turn" style={{ flexGrow: steps.length }}>
          <div className="ticks">
            {steps.map((s) => (
              <button key={s.n} type="button" disabled={s.n > last} aria-current={s.n === at ? "step" : undefined}
                className={`${s.n < at ? "past" : ""} ${s.data.action === "deny" || s.data.blocked ? "stopped" : ""}`}
                aria-label={`Trin ${s.n + 1}: ${s.title}`} title={s.title} onClick={() => onGo(s.n)} />
            ))}
          </div>
          <span>{turn === 0 ? "Start" : turn}</span>
        </div>
      ))}
    </div>
  );
}

function Conversation({ run, at }: { run: Run; at: number }) {
  const entries = conversation(run.steps, at);
  const box = useRef<HTMLOListElement>(null);
  useEffect(() => {
    box.current?.scrollTo({ top: box.current.scrollHeight });
  }, [entries.length, run]);
  return (
    <ol className="talk" ref={box} tabIndex={0} aria-label="Samtalen indtil nu">
      {entries.map((e) => (
        <li key={e.step} className={e.from}>
          <p><b>{e.from === "du" ? "Du" : e.from === "modellen" ? "Modellen" : "forge"}</b> {e.label}</p>
          <p className="talk-text">{e.text}</p>
        </li>
      ))}
    </ol>
  );
}

function Player({ demo, choice, at, go }: {
  demo: Demo;
  choice: Choice | null;
  at: number;
  go: (step: number, choice?: Choice) => void;
}) {
  const run = runFor(demo, choice);
  const question = questionAt(run);
  // Until you have answered, the recording stops at the question.
  const last = question !== null && choice === null ? question : run.steps.length - 1;
  const n = Math.min(at, last);
  const step = run.steps[n];
  const waiting = n === last && n !== run.steps.length - 1;

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement;
      if (e.altKey || e.ctrlKey || e.metaKey || t.closest("input, select, textarea, pre, ol, [role=radiogroup]")) return;
      if (e.key === "ArrowRight" && n < last) go(n + 1);
      if (e.key === "ArrowLeft" && n > 0) go(n - 1);
    };
    addEventListener("keydown", onKey);
    return () => removeEventListener("keydown", onKey);
  }, [n, last, go]);

  return (
    <>
      <div className="stage">
        <div className="stage-loop">
          <Loop step={step} />
          <Meter step={step} run={run} />
        </div>
        <div className="stage-step" aria-live="polite">
          <h3>{step.title}</h3>
          <p>{step.explain}</p>
          <StepDetail step={step} run={run} answer={choice} onAnswer={(c) => go(n + 1, c)} />
        </div>
      </div>
      <div className="controls">
        <button type="button" onClick={() => go(n - 1)} disabled={n === 0}>Forrige</button>
        <Timeline run={run} at={n} last={last} onGo={go} />
        {n === run.steps.length - 1
          ? <button type="button" className="primary" onClick={() => go(0)}>Start forfra</button>
          : <button type="button" className="primary" onClick={() => go(n + 1)} disabled={waiting}>
              {waiting ? "Svar først" : "Næste"}
            </button>}
      </div>
      <div className="behind">
        <section>
          <h3>Samtalen</h3>
          <p>Det her er modellens eneste hukommelse. Den får det hele tilsendt i hver runde.</p>
          <Conversation run={run} at={n} />
        </section>
        <section>
          <h3>Koden bag trinnet</h3>
          <p>Den del af forge, der kører lige nu.</p>
          <Code name={step.code} />
        </section>
      </div>
    </>
  );
}

export function Walkthrough() {
  const { data: demos, failed } = useGet<DemoSummary[]>("/api/demos");
  const [pos, setPos] = useState(() => fromHash(location.hash) ?? { demo: "ret-en-fejl", choice: null, step: 0 });
  const known = demos?.some((d) => d.id === pos.demo) ? pos.demo : demos?.[0]?.id;
  const demo = useGet<Demo>(known ? `/api/demos/${known}` : "/api/demos");

  useEffect(() => {
    const on = () => {
      const p = fromHash(location.hash);
      if (p) setPos(p);
    };
    addEventListener("hashchange", on);
    return () => removeEventListener("hashchange", on);
  }, []);

  const move = useCallback((next: typeof pos) => {
    setPos(next);
    history.replaceState(null, "", toHash(next));
  }, []);
  const go = useCallback((step: number, choice?: Choice) =>
    move({ demo: known ?? pos.demo, choice: choice ?? pos.choice, step }), [move, known, pos.demo, pos.choice]);

  if (failed || demo.failed)
    return <p className="trouble">Gennemgangen kunne ikke hentes. Tjek, at begge containere kører med <code>docker compose ps</code>, og genindlæs siden.</p>;
  const ready = demo.data && "runs" in demo.data ? demo.data : undefined;
  return (
    <div className="walk">
      <div className="pick" role="group" aria-label="Vælg en gennemgang">
        {demos?.map((d) => (
          <button key={d.id} type="button" aria-pressed={d.id === known} onClick={() => move({ demo: d.id, choice: null, step: 0 })}>
            <b>{d.title}</b>
            <span>{d.intro}</span>
          </button>
        ))}
      </div>
      {ready ? <Player key={ready.id} demo={ready} choice={pos.choice} at={pos.step} go={go} /> : <div className="stage stage-wait" aria-busy="true" />}
    </div>
  );
}
