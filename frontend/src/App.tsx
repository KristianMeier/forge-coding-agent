import { Code } from "./Code";
import { Playground } from "./Playground";
import { Walkthrough } from "./Walkthrough";

const WALLS: [string, string, string][] = [
  ["Kun projektmappen", "--mount", "Containeren kan se den ene mappe, du har valgt. Dine andre filer findes ikke derinde."],
  ["Intet netværk", "--network none", "Koden kan ikke hente noget ned eller sende noget ud, medmindre du slår det til."],
  ["Begrænset kraft", "--memory, --cpus, --pids-limit", "En kommando, der løber løbsk, kan ikke tage hele maskinen med sig."],
  ["Ingen ekstra rettigheder", "no-new-privileges", "Et program derinde kan ikke give sig selv flere rettigheder, end det startede med."],
  ["Væk bagefter", "--rm", "Containeren bliver slettet, når forge lukker. Kun ændringerne i projektmappen er tilbage."],
];

export function App() {
  return (
    <>
      <header>
        <a className="brand" href="#top">forge</a>
        <nav aria-label="På siden">
          <a href="#gennemgang">Gennemgang</a>
          <a href="#reglerne">Prøv reglerne</a>
          <a href="#containeren">Containeren</a>
        </nav>
      </header>
      <main id="top">
        <section id="gennemgang">
          <h1>Se en kodeagent arbejde, ét skridt ad gangen</h1>
          <p className="lead">
            Du giver forge en opgave. En sprogmodel vælger næste skridt, reglerne afgør, om det må ske, og forge udfører
            det. Så begynder runden forfra, til opgaven er løst.
          </p>
          <Walkthrough />
          <p className="footnote">
            Modellens svar er skrevet på forhånd, så gennemgangen er gratis. Alt andet er optaget fra rigtige kørsler af
            forge: reglernes svar, kommandoerne, testene og ændringerne. Tokens er forges eget overslag.
          </p>
        </section>
        <section id="reglerne">
          <h2>Prøv reglerne</h2>
          <p className="lead">
            En model kan tage fejl eller blive narret. Derfor afgør almindelig kode, hvad der må ske. Skriv en kommando,
            og se, hvad forge ville svare.
          </p>
          <Playground />
        </section>
        <section id="containeren">
          <h2>Containeren er det sidste værn</h2>
          <p className="lead">
            Reglerne genkender kendte mønstre, men de kan ikke kende alle. Når du bruger forge i terminalen, kører
            kommandoerne derfor også i en lukket Docker-container.
          </p>
          <div className="walls">
            <dl>
              {WALLS.map(([name, flag, text]) => (
                <div key={name}>
                  <dt>{name} <code>{flag}</code></dt>
                  <dd>{text}</dd>
                </div>
              ))}
            </dl>
            <Code name="docker" />
          </div>
        </section>
      </main>
      <footer>
        <p>forge er endnu ikke målt med en rigtig model. Siden viser, hvordan den virker, ikke hvor dygtig den er.</p>
        <a href="https://github.com/KristianMeier/forge-coding-agent" target="_blank" rel="noreferrer">Se hele koden på GitHub</a>
      </footer>
    </>
  );
}
