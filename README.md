# forge

**forge er en terminal-baseret coding-agent med egen agent-løkke, udskiftelige modeller, en Docker-sandbox og
et politik-lag, bygget til at blive målt på en benchmark og ikke kun demonstreret.**

Målet er, at README'en skal vise, hvilke designvalg der flyttede tallene. Benchmark-delen er ikke bygget
endnu (se [Resultater](#resultater)).

## Status

| Fase | Indhold | Status |
|---|---|---|
| 1 | Agent-løkke, provider-interface, værktøjer, CLI | ✅ |
| 2 | Docker-sandbox og rettigheder | ✅ (Docker-integrationstests venter på en kørende daemon) |
| 3 | Styring af kontekst | – |

## Quickstart

```bash
git clone https://github.com/KristianMeier/forge-coding-agent && cd forge-coding-agent
uv sync
uv run pytest -q                      # 104 tests, ingen nøgle eller netværk nødvendig
ant auth login                        # eller: kopiér .env.example og sæt ANTHROPIC_API_KEY
# Docker skal køre (standard-sandbox). Uden Docker: tilføj --sandbox none (ingen isolation).
uv run forge run "ret den fejlende test" --repo path/til/repo --mode auto-edit
```

## Resultater

Benchmark-kørslen (SWE-bench-delmængde, fase "bench") er **ikke bygget endnu**, så der er ingen
løsningsrate at vise. Tabellen indeholder kun tal, der faktisk er målt i testsuiten (Windows 11, Python 3.12,
2026-12-09). Ingen tal er eksempeltal.

| Måling | Resultat | Målt? |
|---|---|---|
| Tests i alt | **104 bestået, 0 fejlet, 5 sprunget over** | ✅ målt |
| Farlige kommandoer fanget af politik-laget (git push, rm -rf, pakkeinstallation, netværk) | **26 / 26** | ✅ målt |
| Falske positiver på harmløse kommandoer | **0 / 14** | ✅ målt |
| Forsøg på at skrive uden for repoet i `auto`-tilstand, hvor approveren siger ja til alt | **4 / 4 afvist**, brugeren blev aldrig spurgt | ✅ målt (symlink-variant ikke kørt, se nedenfor) |
| Fixture-fejl rettet ende-til-ende med scriptet falsk model | 6 ture, 5 værktøjskald | ✅ målt, men scriptet: viser at løkken virker, ikke at en model er god |
| Docker-isolation (netværk slået fra, kun repo mountet, timeout) | – | ❌ ikke kørt: Docker-daemon kørte ikke |
| Fixture-fejl rettet af rigtig model (`claude-sonnet-5-5`) | – | ❌ ikke kørt: kræver API-nøgle og koster penge |
| Løsningsrate på benchmark | – | ❌ ikke målt: benchmark-fasen mangler |

Andre modeller via en OpenAI-kompatibel server:

```bash
uv run forge run "..." --provider ollama --model qwen3-coder          # http://localhost:11434/v1
uv run forge run "..." --provider openai --model gpt-x --base-url https://gateway.example/v1
```

Flag: `--model` (standard `claude-sonnet-5-5`), `--effort low|medium|high|xhigh|max` (standard `medium`),
`--mode ask|auto-edit|auto`, `--sandbox docker|none`, `--image`, `--network`, `--max-turns` og `-v` for
fuldt værktøjsoutput.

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
  ui.py               rich-visning af en kørsel
  agent/loop.py       agent-løkken
  agent/prompts.py    systemprompt og indlæsning af AGENTS.md
  tools/              read_file, write_file, edit_file, list_dir, glob, grep, find_symbol, bash, todo_write
  providers/          base.py (neutrale typer), anthropic.py, openai_compat.py, fake.py
  sandbox/            base.py (Executor-interface), docker.py, local.py, policy.py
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

> Windows: ligger projektet i en meget dyb mappe, kan `jsonschema` ramme grænsen for stilængde. Peg i så fald
> `UV_PROJECT_ENVIRONMENT` på en kortere sti.

## Hvad gik galt

- **Ingen rigtige målinger endnu.** Opgavebeskrivelsen blev afbrudt midt i fase 3, så kontekststyring og
  benchmark er ikke bygget. Projektets hovedpointe, at designvalg er målt, er derfor ikke indfriet endnu.
- **Docker-sandboxen er aldrig kørt mod en rigtig container.** Daemonen kørte ikke på udviklingsmaskinen.
  Kommandolinjen (`--network none`, én mount, `no-new-privileges`) er unit-testet, men de fire
  integrationstests er sprunget over. Indtil de har kørt, er isolationen en påstand og ikke et resultat.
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
  statuslinjen blev vist som `�` i konsollen. Testsuiten svinger mellem 19 og 103 sekunder, fordi hvert
  `bash`-kald starter en Git Bash-proces.
- **Pakkespejlet var utilgængeligt.** Den lokale uv-opsætning pegede på et internt spejl, der ikke kunne nås,
  så afhængighederne blev hentet fra pypi.org.
