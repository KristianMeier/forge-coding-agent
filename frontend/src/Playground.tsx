import { useEffect, useRef, useState, type FormEvent } from "react";
import { request } from "./api";
import { VERDICT } from "./StepDetail";
import type { PolicyCheck } from "./types";

type Tool = PolicyCheck["tool"];
type Mode = PolicyCheck["mode"];

const TOOLS: Record<Tool, string> = { bash: "Kør kommandoen", read_file: "Læs filen", edit_file: "Ret filen" };
const MODES: Record<Mode, string> = {
  ask: "Spørg om alle rettelser og kommandoer",
  "auto-edit": "Ret filer frit, men spørg om kommandoer",
  auto: "Gør begge dele frit, undtagen det på listen",
};
const EXAMPLES: [Tool, string][] = [
  ["bash", "python -m pytest"], ["bash", "git push origin main"], ["bash", "rm -rf build"], ["bash", "pip install requests"],
  ["edit_file", "app.py"], ["read_file", ".env"], ["read_file", "../andet-projekt/noter.txt"], ["bash", "cat .env"],
];

function why(c: PolicyCheck): string {
  if (c.tool === "bash" && /(^|[\s/])\.env\b/.test(c.value) && c.action === "allow")
    return "Her er et hul i reglerne: Listen over beskyttede filer gælder kun filværktøjerne, ikke kommandoer. Modellen kan altså komme til at se indholdet. Containeren har som standard intet netværk, så kommandoen kan i det mindste ikke sende det videre.";
  if (c.action === "deny")
    return c.reason.includes("outside") ? "Stien peger ud af projektmappen. Det er altid forbudt." : "Filen er beskyttet. Filværktøjerne må aldrig røre den.";
  if (c.action === "ask")
    return c.reason.startsWith("always") ? "Kommandoen er på listen over ting, der altid kræver dit ja." : "I den valgte tilstand skal du godkende hver gang.";
  return c.tool === "read_file" ? "At læse en fil i projektet ændrer ingenting." : "Den valgte tilstand tillader det uden at spørge.";
}

export function Playground() {
  const [tool, setTool] = useState<Tool>("bash");
  const [value, setValue] = useState("git push origin main");
  const [mode, setMode] = useState<Mode>("auto");
  const [checks, setChecks] = useState<PolicyCheck[]>([]);
  const [result, setResult] = useState<PolicyCheck | null>(null);
  const [error, setError] = useState("");
  const ruling = useRef<HTMLDivElement>(null);

  useEffect(() => {
    request<PolicyCheck[]>("/api/policy/checks").then(setChecks, () => {});
  }, []);
  // On a phone the answer sits below the form: bring it into view.
  useEffect(() => {
    if (result) ruling.current?.scrollIntoView({ block: "nearest" });
  }, [result]);

  async function ask(t: Tool, v: string, m: Mode) {
    setTool(t);
    setValue(v);
    setMode(m);
    if (!v.trim()) return setError("Skriv en kommando eller en filsti først.");
    try {
      const c = await request<PolicyCheck>("/api/policy/checks", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ tool: t, value: v, mode: m }),
      });
      setError("");
      setResult(c);
      setChecks((old) => [c, ...old].slice(0, 8));
    } catch {
      setError("Reglerne svarede ikke. Tjek, at containerne kører, og prøv igen.");
    }
  }

  async function clear() {
    try {
      await request("/api/policy/checks", { method: "DELETE" });
      setChecks([]);
    } catch {
      setError("Listen kunne ikke ryddes. Prøv igen.");
    }
  }

  return (
    <div className="rules">
      <form onSubmit={(e: FormEvent) => { e.preventDefault(); void ask(tool, value, mode); }}>
        <div className="field">
          <label htmlFor="tool">Agenten vil</label>
          <select id="tool" value={tool} onChange={(e) => setTool(e.target.value as Tool)}>
            {Object.entries(TOOLS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
          <label htmlFor="value" className="sr">Kommando eller filsti</label>
          <input id="value" value={value} maxLength={300} autoComplete="off" spellCheck={false} autoCapitalize="none"
            onChange={(e) => setValue(e.target.value)} />
        </div>
        <fieldset role="radiogroup">
          <legend>Tilstand</legend>
          {(Object.entries(MODES) as [Mode, string][]).map(([k, v]) => (
            <label key={k}>
              <input type="radio" name="mode" value={k} checked={mode === k} onChange={() => setMode(k)} />
              <code>{k}</code> <span>{v}</span>
            </label>
          ))}
        </fieldset>
        <button type="submit" className="primary">Spørg reglerne</button>
        <div className="examples" role="group" aria-label="Eksempler">
          {EXAMPLES.map(([t, v]) => (
            <button key={t + v} type="button" onClick={() => void ask(t, v, mode)}>{t === "bash" ? v : `${TOOLS[t].toLowerCase()} ${v}`}</button>
          ))}
        </div>
      </form>
      <div className="ruling">
        <div aria-live="polite" ref={ruling}>
          {error ? <p className="trouble">{error}</p> : result ? (
            <>
              <p className={`verdict big ${result.action}`}>{VERDICT[result.action]}</p>
              <p>{why(result)}</p>
              {result.reason && <p className="quiet">forges begrundelse: <code>{result.reason}</code></p>}
            </>
          ) : <p className="quiet">Vælg et eksempel, eller skriv din egen kommando. Den bliver aldrig kørt. Reglerne siger kun, hvad der ville ske.</p>}
        </div>
        {checks.length > 0 && (
          <div className="tried">
            <div><h3>Seneste forsøg</h3><button type="button" onClick={() => void clear()}>Ryd listen</button></div>
            <ul>
              {checks.map((c) => (
                <li key={c.id}>
                  <span className={`verdict ${c.action}`}>{VERDICT[c.action]}</span>
                  <code>{c.value}</code>
                  <span className="quiet">{c.mode}</span>
                </li>
              ))}
            </ul>
          </div>
        )}
      </div>
    </div>
  );
}
