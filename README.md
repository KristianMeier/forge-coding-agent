# forge

**forge er en terminal-baseret coding-agent med egen agent-løkke, udskiftelige modeller, en Docker-sandbox og
et politik-lag, bygget til at blive målt på en benchmark og ikke kun demonstreret.**

Målet er, at README'en skal vise, hvilke designvalg der flyttede tallene. Benchmarken er bygget og
kontrolleret, men den er kun kørt én gang med en gratis model (se [Resultater](#resultater)).

Skal du fortsætte arbejdet? Start med [HANDOVER.md](HANDOVER.md).

## Status

| Fase | Indhold | Status |
|---|---|---|
| 1 | Agent-løkke, provider-interface, værktøjer, CLI | ✅ |
| 2 | Docker-sandbox og rettigheder | ✅ |
| 3 | Styring af kontekst: tokentælling, komprimering, filudsnit | ✅ (bygget ud fra arkitekturen; se [Hvad gik galt](#hvad-gik-galt)) |
| 4 | Sessioner i SQLite: genoptag og fortryd | ✅ (bygget ud fra arkitekturen) |
| 5 | TUI (textual) og `fetch_url` | ✅ (bygget ud fra arkitekturen) |
| 6 | Benchmark: indbygget suite, rapport, SWE-bench-forudsigelser | ✅ bygget ud fra arkitekturen, kun kørt én gang med en gratis model |
| 7 | Læringsside: React og FastAPI i Docker, data i en SQLite-fil | ✅ |

## Se, hvordan forge virker

```bash
docker compose up --build             # åbn http://localhost:8095
```

![Læringssiden: diagrammet viser, at reglerne afviser at læse .env](docs/laeringsside.jpg)

Siden kræver kun Docker, ingen API-nøgle. Den viser fire gennemgange trin for trin, lader dig prøve reglerne og
viser koden bag hvert trin. Læs mere under [Læringssiden](#læringssiden).

## Quickstart

Terminalversionen, som løser rigtige opgaver:

```bash
git clone https://github.com/KristianMeier/forge-coding-agent && cd forge-coding-agent
uv sync
uv run pytest -q                      # 246 tests, ingen nøgle eller netværk nødvendig
cp .env.example .env                  # sæt OPENROUTER_API_KEY (eller ANTHROPIC_API_KEY, eller kør `ant auth login`)
# Docker skal køre (standard-sandbox). Uden Docker: tilføj --sandbox none (ingen isolation).
# Uden --provider openrouter bruger forge Anthropic direkte.
uv run forge --provider openrouter --repo path/til/repo --mode auto-edit         # TUI'en
uv run forge run "ret den fejlende test" --provider openrouter --repo path/til/repo --mode auto-edit   # én opgave
```

## Resultater

Benchmarken er kun kørt **én gang med en gratis model**. Det viser, at forge virker med en rigtig model, men ét
forsøg pr. opgave er for lidt til en løsningsrate. Sammenligningen af betalte modeller mangler. Tabellen indeholder kun tal, der faktisk er målt (Windows 11, Python
3.12, Docker 29.5, 2026-12-09 til 2026-12-12). Ingen tal er eksempeltal. Rækker markeret *simuleret* er kørt med den falske model.

| Måling | Resultat | Målt? |
|---|---|---|
| Tests i alt | **245 bestået, 0 fejlet, 1 sprunget over** (den betalte live-test) | ✅ målt 2026-12-12 (Docker genstartede under en tidligere kørsel og gav 3 fejl, se nedenfor) |
| Den indbyggede suite med en gratis model (`meta/muse-ember-1.1:free` via OpenRouter), ét forsøg pr. opgave | **7 / 8 løst**, 0 dollars | ✅ målt 2026-12-12. Tre forsøg blev stoppet af modellens hastighedsgrænse: to nåede at løse opgaven først, ét gjorde ikke |
| Farlige kommandoer fanget af politik-laget (git push, rm -rf, pakkeinstallation, netværk) | **26 / 26** | ✅ målt |
| Falske positiver på harmløse kommandoer | **0 / 14** | ✅ målt |
| Forsøg på at skrive uden for repoet i `auto`-tilstand, hvor approveren siger ja til alt | **4 / 4 afvist**, brugeren blev aldrig spurgt | ✅ målt (symlink-variant ikke kørt, se nedenfor) |
| Fixture-fejl rettet ende-til-ende med scriptet falsk model | 6 ture, 5 værktøjskald | ✅ målt, men scriptet: viser at løkken virker, ikke at en model er god |
| Docker-isolation: netværk slået fra, kun repoet mountet, skrivning uden for repoet, timeout dræber processen | **4 / 4 integrationstests bestået** mod rigtige containere | ✅ målt |
| Lang session (40 store filer læst efter hinanden): største prompt uden / med komprimering (budget 100K) | **212.415 → 75.722 tokens**, 2 komprimeringer | ✅ *simuleret*: falsk model, tokens fra forges eget estimat |
| Samme session: input sendt i alt uden / med komprimering | **4,37 M → 1,62 M tokens (−63 %)** | ✅ *simuleret*; med prompt caching er den reelle besparelse i kroner mindre |
| Tokenestimatets præcision mod Claudes rigtige tokenizer | – | ❌ ikke målt: kræver API-adgang (`count_tokens`) |
| Komprimeringens effekt på, om opgaven løses | – | ❌ ikke målt: kræver rigtig model og benchmark |
| Fixture-fejl rettet af rigtig model (`claude-sonnet-5-5`) | – | ❌ ikke kørt: koster penge |
| Kontrol af den indbyggede suite i Docker: referenceløsningerne ("oracle") | **8 / 8 løst** | ✅ målt: alle opgaver kan løses, og graderingen accepterer en rigtig løsning |
| Samme suite uden ændringer ("null") | **0 / 8 løst** | ✅ målt: de skjulte tests fanger en manglende løsning |
| forges løsningsrate på den indbyggede suite med `claude-sonnet-5-5` / `claude-haiku-5-5` | – | ❌ ikke kørt: koster penge (overslag nedenfor) |
| forges løsningsrate på SWE-bench Lite | – | ❌ ikke kørt: kræver desuden ca. 120 GB disk og SWE-bench-harnessen |

### Pris med OpenRouter

Priserne er hentet fra OpenRouter 2026-12-12 og pr. million tokens. "Hele testen" er 8 opgaver × 3 forsøg. Det er et
**overslag**: det bygger på seks fuldførte kørsler med gratismodellen (i snit 4.700 nye og 16.000 cachede input-tokens
og 2.100 output-tokens pr. opgave). En anden model kan bruge flere tokens. "Intelligens" er Artificial Analysis'
indeks, som OpenRouter viser det.

| Model | Input / output | Intelligens | Hele testen (overslag) |
|---|---|---|---|
| `qwen/qwen4-35b-a3b` | $0,024 / $0,144 | 25 | ca. $0,01 |
| `z-ai/glm-5.3-flash` | $0,074 / $0,24 | 28 | ca. $0,03 |
| `anthropic/claude-haiku-5.5` (standard) | $0,10 / $0,50 | 37 | ca. $0,04 |
| `anthropic/claude-sonnet-5.5` | $2,00 / $10,00 | 55 | ca. $0,80 |

OpenRouter sender den faktiske pris med hvert svar. Den står i slutningen af en kørsel og i benchmark-rapporten.

```bash
uv run forge bench run --provider openrouter --model z-ai/glm-5.3-flash --attempts 3
uv run forge run "..." --provider openrouter --model meta/muse-ember-1.1:free --data-collection allow   # gratis
```

`--data-collection` er `deny` som standard: kun værter, der ikke gemmer eller træner på det, du sender, bliver brugt.
Det kan gøre de billige modeller lidt dyrere. Gratis modeller kræver som regel `allow`, så brug dem ikke til privat kode.

### Andre modeller

Andre modeller via en OpenAI-kompatibel server:

```bash
uv run forge run "..." --provider ollama --model qwen3-coder          # http://localhost:11434/v1
uv run forge run "..." --provider openai --model gpt-x --base-url https://gateway.example/v1
```

Flag: `--model` (standard `claude-sonnet-5-5`), `--effort low|medium|high|xhigh|max` (standard `medium`),
`--data-collection deny|allow` (kun OpenRouter), `--mode ask|auto-edit|auto`, `--sandbox docker|none`, `--image`, `--network`, `--max-turns`,
`--context-budget` (standard 200.000 tokens), `--compact-at` (standard 0,8), `--web` (slår `fetch_url` til),
`--resume`, `--no-session` og `-v` for fuldt værktøjsoutput og kontekstforbrug efter hver tur. `forge` uden
kommando tager de samme flag (undtagen `-v`) og åbner TUI'en.

## Læringssiden

Én container, beskrevet i `compose.yaml`, og én databasefil i projektet:

```
browser ── http://localhost:8095 ──> web (FastAPI + færdigbygget React) ──> data/forge.db (SQLite)
```

- **Det er optagelser af rigtige kørsler.** Kun modellens svar er skrevet på forhånd (`web/demos.py`). Agent-løkken,
  reglerne, værktøjerne, testkørslerne, `git push` og ændringerne er forges egen kode (`web/recorder.py`).
  Første gang containeren starter, bliver de fire gennemgange kørt og gemt. Det sker igen, når koden ændrer sig.
- **Data ligger i projektet, ikke i Docker.** `data/forge.db` er med i git. Du kan slette alt i Docker uden at miste
  noget, og filen følger med til dine andre computere.
- **Flere computere:** kør `git pull`, før du starter, og commit og push `data/forge.db`, når du er færdig. Git kan ikke
  flette to udgaver af filen. Får du en konflikt, så vælg den ene: `git checkout --ours data/forge.db` eller `--theirs`.
- **Det, du skriver i "Prøv reglerne", ligger i filen** og bliver offentligt, hvis du pusher den. "Ryd listen" sletter det helt
  fra filen, men ikke fra tidligere commits.
- **Tabeller:** `demos`, `runs` (én pr. svar, du kan give) og `steps`. `policy_checks` husker de seneste
  forsøg i "Prøv reglerne". Skemaet ligger i `web/schema.sql`.
- **"Prøv reglerne" kører aldrig noget.** Den spørger den samme `Policy`-klasse, som terminalen bruger.
- **Koden på siden** hentes fra den installerede pakke, så den altid passer til det, der kører.
- **Låst ned:** siden kan kun nås fra din egen maskine, og web-containeren kører
  uden root, med skrivebeskyttet filsystem. Gennemgangenes kommandoer kører i web-containeren selv og ikke i en
  container pr. kørsel som i terminalen.
- Port optaget? Sæt `FORGE_PORT` i `.env`.

Terminalversionen er ikke pakket i en container. Den starter selv containere, og det ville kræve at give den adgang
til hele Docker på maskinen.

Til udvikling af frontenden: `docker compose up -d`, derefter `cd frontend && npm install && npm run dev`.

## TUI

![forge-TUI'en efter en scriptet kørsel](docs/tui.svg)

`forge` (eller `forge tui`) åbner en fuldskærmsvisning i `textual`. Billedet er lavet med den falske model
(`textual`s egen skærmdump). Hver besked i vinduet fortsætter samme session, ligesom `--resume`.

- Øverst står statuslinjen (provider, model, tilstand, sandbox). Derefter kommer transskriptet, modellens
  tekst mens den streames, og nederst kontekstforbruget i forhold til budgettet.
- Kald, som politikken vil have bekræftet, åbner en dialog med hele kaldet (diff for `edit_file`).
  `y` tillader, `n` eller `Esc` afviser.
- `Esc` stopper agenten ved næste sikre punkt: før næste modelkald eller værktøjskald. Værktøjskald, der
  ikke nåede at køre, får resultatet "cancelled by the user", så historikken stadig er gyldig.
- Kommandoer: `/new`, `/undo`, `/sessions`, `/help`, `/quit`.

`forge run` er stadig den enkle tilstand til scripts og CI.

**`fetch_url`** (`tools/web.py`) er slået fra, indtil man giver `--web`. Kaldet kører på værten, fordi
sandboxen ikke har netværk, så værktøjet er bygget til ikke at kunne bruges mod brugerens eget netværk. Kun
http(s) er tilladt og ingen credentials i URL'en. Værtsnavnet og hvert redirect skal pege på offentlige
adresser: localhost, private net, link-local (fx cloud-metadata på 169.254.169.254) og CGNAT afvises.
Politikken spørger før hvert kald i alle tilstande. HTML bliver til tekst med overskrifter og links.

## Benchmark

```bash
uv run forge bench list                                          # de 8 indbyggede opgaver
uv run forge bench run --solver oracle                           # tjek opgaverne selv, ingen model
uv run forge bench run --model claude-haiku-5-5 --effort low --attempts 3 --jobs 4
uv run forge bench run --model claude-sonnet-5-5 --attempts 3 --jobs 4
uv run forge bench report bench-results/<kørsel-a> bench-results/<kørsel-b>   # sammenlign konfigurationer
```

**Den indbyggede suite** (`bench/tasks/`): 8 små Python-opgaver i fire kategorier (fejlrettelse, ny funktion,
flere filer, implementér fra docstring). Hver opgave har et repo, en opgavetekst, skjulte tests og en
referenceløsning. Testene bruger `unittest`, så de kører i standard-imaget uden netværk.

- **Gradering som i SWE-bench:** når agenten er færdig, bliver de synlige tests gendannet, og de skjulte tests
  bliver lagt til. Opgaven er løst, når alle testmoduler består. En agent, der retter i testene i stedet for
  koden, får derfor ikke point. Det er dækket af en test.
- **Kontrol af suiten:** `oracle` (referenceløsningen) skal løse alt, og `null` (ingen ændringer) skal løse
  intet. Begge dele er kørt i Docker og er desuden en fast test.
- Hvert forsøg får en frisk kopi og sin egen container. Agenten kører i `auto`, og alt, hvad politikken ville
  spørge om (`git push`, installation, netværk), bliver afvist, fordi der ikke er nogen at spørge.
- Hvert forsøg gemmes som en linje i `results.jsonl` med ture, tokens, cache, tid, patch og testoutput, og
  samtalen ligger i `transcripts/`.
- **Rapporten** viser løsningsrate med 95 % konfidensinterval (Wilson), ture, tokens, cache-andel, tid og
  anslået pris pr. løst opgave, samt en tabel pr. opgave. Priserne står i `bench/report.py` og skal tjekkes
  mod prissiden, før de citeres.
- Betalte kørsler spørger først, eller kræver `--yes` i scripts.

**SWE-bench** (`bench/swebench.py`): `forge bench swebench --instances instances.jsonl` tjekker hvert repo ud
på `base_commit`, lader agenten arbejde på issuet og skriver `predictions.jsonl`. Afbrudte kørsler fortsætter,
hvor de slap. Graderingen laves af den officielle harness, ikke af forge:

```bash
swebench eval SWE-bench/SWE-bench_Lite -p bench-results/swebench/predictions.jsonl --run-id forge-1
```

## Kontekst

**Tokentælling** (`agent/context.py`): hver besked får et tokental. Det starter som et estimat (ca. 3,5
tegn pr. token, ikke-ASCII tæller fuldt, så estimatet ligger i den høje ende). Når provideren melder den
rigtige promptstørrelse for næste kald, er væksten siden sidste kald *målt*, og den fordeles på de
beskeder, der kom til. Det koster ingen ekstra API-kald. Med prompt caching tæller alle tre felter med
(`input`, `cache_read`, `cache_creation`).

**Komprimering**: når den forventede prompt passerer 80 % af budgettet, bliver hele historikken
opsummeret, og kørslen fortsætter fra én besked: den oprindelige opgave ordret, opsummeringen og den
aktuelle todo-liste. Historikken redigeres aldrig undervejs. Nyere Claude-modeller binder thinking-blokke
til den præcise samtale, de blev skabt i, så det at slette gamle værktøjsresultater midt i historikken ville
ugyldiggøre dem og nulstille prompt-cachen på hvert kald. Opsummeringskaldet er den normale samtale plus én
instruktion, så det rammer cachen. Det sker kun lige før et modelkald, efter at værktøjsresultaterne er
sendt med, så en værktøjsrunde aldrig bliver skåret over. Hvis modellen ikke leverer en `<summary>` (fejl,
afvisning eller et værktøjskald), bruges en automatisk liste over de værktøjskald, der er kørt. Højst 8
komprimeringer pr. kørsel.

Budgettet er sat langt under modellernes vindue på 1M tokens, fordi hele prompten sendes igen på hver tur.
Haiku 5.5 får 100.000, fordi prisen stiger over 100K tokens i prompten.

**Filudsnit**: en fil, der er for stor til at blive vist hel (over 60.000 tegn), kommer tilbage som en
oversigt over dens definitioner med linjenumre plus de første linjer og en henvisning til
`start_line`/`end_line`. Før blev den skåret over på midten. Desuden har hvert værktøjsresultat et loft på
12.000 tokens. Det gælder alle værktøjer, også fremtidige.

## Sessioner

Hver `forge run` gemmes i `.forge/sessions.db` i repoet (SQLite). Mappen får sin egen `.gitignore`, så den
aldrig bliver committet, og agenten har ikke adgang til den (`.forge/**` er en beskyttet sti).

```bash
uv run forge sessions                          # liste: id, status, ture, tokens, model, opgave
uv run forge show last                         # hele samtalen med tokental pr. besked (~ = estimat)
uv run forge run --resume last "kør også linteren"   # fortsæt samme samtale
uv run forge undo last                         # gendan filerne fra seneste kørsel
```

- **Beskeder gemmes, mens de bliver til.** Et crash eller Ctrl-C mister højst den tur, der er i gang.
- **Genoptagelse sender den gemte historik uændret**, inklusive Anthropics rå blokke, så modellens tidligere
  ræsonnement og prompt-cachen kan genbruges. Hvis model, provider eller systemprompt er ændret siden sidst,
  bliver de rå blokke droppet, fordi thinking-blokke er bundet til den model og den samtale, der skabte dem.
  Selve samtalen og værktøjsresultaterne beholdes, og brugeren får besked.
- **Komprimering starter en ny epoke.** `--resume` indlæser kun den seneste epoke (det, modellen så sidst),
  mens `forge show` viser det hele.
- **Undo:** første gang `write_file` eller `edit_file` rører en fil i en kørsel, gemmes filens indhold (eller
  det faktum, at den ikke fandtes). `forge undo` gendanner kørslens filer og sletter dem, den har oprettet,
  én kørsel ad gangen, nyeste først. Ændringer lavet via `bash` er ikke med.
- `--no-session` slår lagring fra.

## Sandbox og rettigheder

**Sandbox** (`sandbox/docker.py`): `bash` kører i en container med `docker exec`. Repoet er bind-mountet på
`/workspace`, og det er den eneste mappe fra værten, containeren kan se. Netværk er slået fra
(`--network none`), medmindre man giver `--network`. Containeren har loft over hukommelse, CPU og antal
processer og kører med `no-new-privileges`. Timeout håndhæves med `timeout --signal=KILL` *inde* i
containeren, fordi det ikke stopper processen derinde at dræbe `docker exec` på værten. Containeren slettes,
når kørslen slutter. `--sandbox none` kører kommandoer direkte på maskinen. Det er kun til udvikling og
viser en advarsel.

**Tilstande:**

| Tilstand | Læsning | Redigering | Kommandoer |
|---|---|---|---|
| `ask` (standard) | tilladt | bekræftes | bekræftes |
| `auto-edit` | tilladt | tilladt | bekræftes |
| `auto` | tilladt | tilladt | tilladt i sandboxen |

**Politik-lag** (`sandbox/policy.py`): hvert værktøjskald får én af tre vurderinger: `allow`, `ask` eller
`deny`. Stier tjekkes først, og `deny` vinder over alt andet. Derefter kommer kommandoreglerne og til sidst
tilstanden.

- *Altid bekræftelse, også i `auto`:* `git push`, `rm -rf` (alle varianter af r- og f-flag), pakkeinstallation
  (pip, uv, npm/yarn/pnpm, apt, cargo, go m.fl.) og netværk (curl, wget, ssh, `git clone/fetch/pull`, URL'er).
- *Altid forbudt:* stier uden for repoet (`..`, absolutte stier, `~` og symlinks, der peger ud) samt
  beskyttede stier i repoet (`.git/**`, `.env*`). Forbudte kald bliver aldrig vist for brugeren som et
  ja/nej-spørgsmål.
- Uden en terminal (scripts og CI) afvises alt, der kræver bekræftelse.

Konfigurationen har to niveauer med forskellig tillid. Brugerens `~/.config/forge/config.toml` (eller
`FORGE_CONFIG`) kan sætte tilstand og erstatte reglerne. Repoets `forge.toml` er skrevet af den, der har
skrevet repoet, og kan derfor kun **stramme**: tilføje regler og beskyttede stier, aldrig fjerne dem eller
skifte tilstand.

```toml
[policy]
mode = "auto-edit"
deny_paths = ["secrets/**"]
confirm = [{ name = "deploy", pattern = '\bmake\s+deploy\b' }]

[sandbox]
image = "python:3.12-slim"
network = false
```

Stier er beskyttet i to lag. Politikken afviser kaldet, før det når værktøjet. Hvis politikken mangler,
afviser værktøjerne selv stier uden for repoet (`ToolContext.resolve`).

## Arkitektur

```
forge/
  cli.py              forge run "opgave"
  env.py              henter API-nøgler fra forges egen .env
  ui.py               rich-visning af en kørsel
  agent/loop.py       agent-løkken
  agent/context.py    tokentælling, komprimering og filudsnit
  session/store.py    SQLite: sessioner, beskeder med tokental, epoker, snapshots
  session/snapshots.py optagelse af en kørsel, snapshots før redigering og undo
  tui/app.py          textual-appen: transskript, godkendelsesdialog, Esc for stop
  tools/web.py        fetch_url (slået fra som standard)
  bench/suite.py      opgaveformat og gradering; bench/tasks/ er den indbyggede suite
  bench/runner.py     kører solvere (agent, oracle, null) og gemmer resultater
  bench/report.py     Markdown-rapport med konfidensinterval og prisoverslag
  bench/swebench.py   forudsigelser til SWE-bench-harnessen
  web/                læringssiden: optagelser, database og API
frontend/             læringssidens React-app (TypeScript, Vite)
  agent/prompts.py    systemprompt og indlæsning af AGENTS.md
  tools/              read_file, write_file, edit_file, list_dir, glob, grep, find_symbol, bash, todo_write
  providers/          base.py (neutrale typer), anthropic.py, openai_compat.py, openrouter.py, fake.py
  sandbox/            base.py (Executor-interface), docker.py, local.py, policy.py
scripts/sim_context.py  simulering af en lang session med og uden komprimering
tests/
  fixtures/buggy_calc lille repo med en fejl, som agenten skal rette
```

**Løkken** (`agent/loop.py`): modellen svarer, og alle værktøjskald i svaret køres. Resultaterne sendes
tilbage samlet i én besked. Det gentages, indtil modellen svarer uden værktøjskald, eller der rammes et
loft (`max_turns`).

- **Et værktøj kan aldrig crashe løkken.** Ukendt værktøj, ugyldigt input, `ToolError` og uventede
  exceptions bliver alle til et `is_error`-resultat, som modellen kan reagere på.
- **Alt input valideres mod værktøjets JSON-schema**, før det køres. Det er nødvendigt, fordi værktøjsinput
  streames (se nedenfor), og serveren derfor ikke validerer det.
- **Afkortede kald køres aldrig.** Hvis svaret stopper på `max_tokens` midt i et værktøjskald, får modellen
  en fejl i stedet for et halvt skrevet input. Uparsbar JSON fører til, at turen sendes igen (højst 2 gange).
- **Et gate-hook** (`gate(tool, args) -> Decision`) afgør, om et kald må køre. Fase 2 bruger det til
  rettigheder og politik.

**Provider-interfacet** (`providers/base.py`) har ét kald: `complete(system, messages, tools, on_event)`.
Det streamer delresultater til UI'et og returnerer en hel tur. Beskederne er provider-neutrale.

- *Anthropic* (`providers/anthropic.py`): streaming med `eager_input_streaming`, så store filindhold ikke
  giver lange pauser, og automatisk prompt caching af transskriptet. Adapteren bruger `effort` som knap,
  fordi tænkning ikke kan slås fra på Sonnet 5.5. Server-side `fallbacks="default"` kan slås fra. Modellens
  egne blokke (fx thinking-blokke med signatur) gemmes rå og sendes uændret tilbage. Historikken er
  append-only, fordi nyere modeller binder thinking-blokke til samtalen. Tvunget `tool_choice` bruges ikke,
  da Sonnet 5.5 afviser det.
- *OpenAI-kompatibel* (`providers/openai_compat.py`): Chat Completions med tools og streaming. Den virker mod
  Ollama, LM Studio, vLLM og LiteLLM-gateways.
- *OpenRouter* (`providers/openrouter.py`): bygger på den OpenAI-kompatible. Den sender modellens
  `reasoning_details` uændret tilbage mellem værktøjskald, beder om prompt cache til Claude-modeller, holder en
  samtale på samme vært og bruger den pris, OpenRouter oplyser.
- *Fake* (`providers/fake.py`): en scriptet model til deterministiske tests.

**Værktøjer**: `edit_file` er søg-og-erstat og fejler, hvis teksten ikke findes eller ikke er unik (medmindre
`replace_all`). Den bevarer CRLF-linjeskift. Alle stier tjekkes mod repo-roden, også `..`, absolutte stier og
symlinks. `bash` har timeout (standard 120 s) og et outputloft, der beholder starten og slutningen. Den
kører uden miljøvariabler, der ligner nøgler.

## Tests

```bash
uv run pytest -q
```

Testene bruger den falske model og kræver hverken netværk eller nøgler. `test_loop.py` lader agenten rette
fejlen i `tests/fixtures/buggy_calc` ende-til-ende: den kører testen, læser filen, retter den og verificerer.
Testen tjekker også, at fejl i værktøjer kommer tilbage som resultater. Én test kalder den rigtige model og
koster penge, så den kører kun med `FORGE_LIVE=1`.

`test_policy.py` har mindst én test pr. regel med både positive og negative eksempler. Den har også en
matrix over de tre tilstande og tests af, at konfigurationen fra repoet kun kan stramme. Desuden er der
`test_agent_cannot_write_outside_repo`: agenten kører i `auto` med en approver, der siger ja til alt, og
prøver at skrive uden for repoet på fem måder. Alle forsøg afvises, og brugeren bliver aldrig spurgt.
Symlink-varianten springes over på Windows uden developer mode. `test_docker.py` tester altid
kommandolinjen og kører med rigtige containere, når en Docker-daemon kører (`pytest -m docker`).

`test_context.py` tjekker, at hver besked får et tokental, og at væksten mellem to kald bliver målt præcist.
Den tjekker også, at historikken er append-only, at komprimering sker på det rigtige tidspunkt og
genstarter fra opgaven plus opsummeringen, at fallbacken virker, når modellen ikke vil opsummere, og at
todo-listen overlever. Endelig dækker den filudsnit og loftet over værktøjsoutput.

`test_session.py` tjekker, at beskeder (også rå blokke og æøå) kommer uændret ud af databasen, og at en
genoptaget kørsel sender den præcis samme historik. Rå blokke droppes, når model eller systemprompt skifter.
To ubesvarede brugerbeskeder i træk bliver slået sammen. Komprimering giver en ny epoke. Undo gendanner
redigerede filer, sletter nye filer, tager nyeste kørsel først og nægter stier uden for repoet. Til sidst
kører testen `forge run`, `--resume`, `sessions`, `show` og `undo` gennem CLI'en med en falsk model.

`test_tui.py` kører TUI'en headless med `textual`s testværktøj (`run_test`). Den sender opgaver og
opfølgninger og trykker `y` og `n` i godkendelsesdialogen. Den kører også `/undo`, `/new` og `/sessions` og
tjekker, at et stop før et værktøjskald efterlader en gyldig historik. `test_web.py` dækker `fetch_url` uden
rigtigt netværk: ti ikke-offentlige adresser, andre protokoller, credentials, redirect til metadata-adressen,
HTML til tekst, at værktøjet er slået fra som standard, og at det altid spørger.

`test_bench.py` kører oracle og null over hele suiten og tjekker, at ændrede tests ikke giver point, og at
risikable kommandoer afvises. Den tjekker også rapportens beregninger og laver SWE-bench-forudsigelser mod et
lokalt git-spejl, så ingen test henter noget fra GitHub.

> Windows: ligger projektet i en meget dyb mappe, kan `jsonschema` ramme grænsen for stilængde. Peg i så fald
> `UV_PROJECT_ENVIRONMENT` på en kortere sti.

`test_openrouter.py` kører det rigtige OpenAI-SDK mod en falsk HTTP-server: cache og pris, tænkning sendt uændret
tilbage, fejl midt i et svar og indlæsning af `.env`. Testene kan aldrig se din egen nøgle.

`test_learning_site.py` optager gennemgangene og tjekker, at forklaringerne passer til det, der faktisk sker. API'et
testes mod en rigtig SQLite-fil. Frontendens logik har sine egne tests: `cd frontend && npm test`.

## Hvad gik galt

- **Kun én måling med en rigtig model.** Den gratis model løste 7 af 8 opgaver, men med ét forsøg pr. opgave og tre
  afbrudte kørsler. Projektets hovedpointe, at designvalg er målt, er derfor ikke indfriet endnu.
- **`.env` blev aldrig læst.** README sagde, at man kunne lægge nøglen der, men ingen kode hentede den. Det blev
  først opdaget, da der kom en rigtig nøgle.
- **Fejl midt i et svar blev ikke fanget** i den OpenAI-kompatible udbyder. SDK'et kaster `APIError`, og kun to af dens
  undertyper blev håndteret. Det blev fundet, da OpenRouter-koden blev skrevet.
- **Opgavebeskrivelsen blev afbrudt efter første punkt i fase 3** ("Tæl tokens for hver besked"). Resten af
  fase 3 og fase 4 til 6 er bygget ud fra arkitekturafsnittet. Faserækkefølgen og alle "færdig når"-kriterier
  efter fase 2 er derfor mine egne.
- **Den indbyggede suite er lille og let.** Otte korte opgaver kan vise store forskelle og fejl i løkken, men
  konfidensintervallet er bredt (8/8 giver 68-100 %). Sammenligninger kræver flere forsøg eller SWE-bench.
- **SWE-bench i standard-imaget:** agenten kan læse og rette, men som regel ikke køre projektets tests, fordi
  afhængighederne mangler. Det kræver et miljø-image via `--image`. Nøglenavnene i harnessens `results.json`
  står ikke i dokumentationen, så de læses med flere mulige navne.
- **Reglerne har et hul, som læringssiden viser frem.** Beskyttede filer som `.env` er kun beskyttet mod
  filværktøjerne. `bash: cat .env` er tilladt i `auto`, så modellen kan se indholdet. Containeren har som standard
  intet netværk, så kommandoen kan ikke selv sende det videre.
- **Docker-fejlen fra fase 3 kom igen** i 1 af 2 fulde kørsler i fase 7, med samme tre tests. Denne gang kunne
  årsagen ses: Docker Desktop genstartede undervejs, så forbindelsen var væk.
- **To fejl, som testene fangede i fase 6:** instansvalideringen lod `../evil` slippe igennem som reponavn, og
  på Windows blev git-checkouts ikke slettet, fordi git gør objektfiler skrivebeskyttede.
- **TUI'en er kun testet headless.** Den er ikke prøvet af et menneske i en rigtig terminal endnu, og `Esc`
  kan ikke afbryde et modelkald midt i streamingen, kun stoppe før det næste.
- **`fetch_url` har et tidsvindue ved DNS-opslag.** Adressen tjekkes, og derefter slår `urllib` navnet op
  igen. En server med DNS-rebinding kan i princippet nå at skifte til en privat adresse. Det er grunden til,
  at brugeren skal godkende hvert kald.
- **Fase 4 er også gættet ud fra arkitekturen** (`session/store.py`, `snapshots.py`). "Snapshots" er tolket
  som filsnapshots til undo. Det kunne også have betydet øjebliksbilleder af samtalen.
- **Undo dækker ikke `bash`.** En formatter, `git checkout` eller et build, som agenten kører, kan ikke
  fortrydes. Containeren ser også `.forge/`, fordi hele repoet er mountet, så en kommando kunne i princippet
  ændre sessionsdatabasen. Politikken beskytter kun mod fil-værktøjerne.
- **Komprimeringstallene er simulerede.** Den falske model melder forges eget tokenestimat som
  promptstørrelse. Tallene viser, at mekanismen holder prompten under budgettet. De viser ikke, hvor præcist
  estimatet er, eller om modellen løser opgaven lige så godt efter en komprimering.
- **Docker-testene kørte først i fase 3.** Daemonen kørte ikke under fase 2, så isolationen var en påstand,
  indtil de fire integrationstests bestod.
- **Én ustabil kørsel.** Af fem fulde kørsler fejlede den første tre Docker-tests med en Windows-`OSError`
  fra subprocess. Den kom ikke igen i de næste fire fulde kørsler eller i tre kørsler af Docker-testene alene.
  Fejlteksten blev ikke gemt, så årsagen er ukendt. Mit bedste gæt er, at Docker Desktop lige var startet.
- **Symlink-flugt er ikke testet på Windows.** Det kræver developer mode at oprette symlinks, så den del af
  testen springes over. Koden følger symlinks før tjekket (`Path.resolve`), men det er kun verificeret i
  teorien på denne maskine.
- **En regel havde en fejl, som testen fangede:** `git -C repo push` slap igennem, fordi regex'en ikke
  tillod git-flag med en værdi. Det viser, at regex-baserede regler er skrøbelige. En kommando som
  `sh -c "$(echo Z2l0IHB1c2g= | base64 -d)"` vil stadig slippe forbi. Reglerne er et ekstra lag oven på
  sandboxen og ikke en erstatning for den.
- **Manglende credentials gav en grim stacktrace.** Anthropic-SDK'et kaster `TypeError` og ikke en API-fejl,
  når der ikke er nogen nøgle. Det blev fanget ved en røgtest af CLI'en og giver nu en kort besked.
- **Windows-friktion:** grænsen for stilængde fik `jsonschema` til at fejle ved import i en dyb mappe. `·` i
  statuslinjen blev vist som `�` i konsollen. Testsuiten tager op til 90 sekunder, fordi hvert `bash`-kald
  starter en Git Bash-proces, og Docker-testene starter containere.
- **Pakkespejlet var utilgængeligt.** Den lokale uv-opsætning pegede på et internt spejl, der ikke kunne nås,
  så afhængighederne blev hentet fra pypi.org.
