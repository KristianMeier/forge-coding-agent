# forge

En terminal-baseret coding-agent inspireret af OpenCode og Claude Code. Den læser og redigerer kode, kører
kommandoer og løser opgaver i et repo.

Målet er ikke en agent, der virker i en demo, men en agent, der er **målt**: den køres på en benchmark, og
README'en dokumenterer, hvilke designvalg der flyttede tallene. (Benchmark-delen kommer i en senere fase.)

## Status

| Fase | Indhold | Status |
|---|---|---|
| 1 | Agent-løkke, provider-interface, værktøjer, CLI | ✅ |
| 2 | Docker-sandbox og rettigheder | – |
| 3 | Styring af kontekst | – |

## Kom i gang

```bash
uv sync
ant auth login            # eller: export ANTHROPIC_API_KEY=...
uv run forge run "ret den fejlende test" --repo path/til/repo
```

Andre modeller via en OpenAI-kompatibel server:

```bash
uv run forge run "..." --provider ollama --model qwen3-coder          # http://localhost:11434/v1
uv run forge run "..." --provider openai --model gpt-x --base-url https://gateway.example/v1
```

Flag: `--model` (standard `claude-sonnet-5-5`), `--effort low|medium|high|xhigh|max` (standard `medium`),
`--max-turns`, `-v` for fuldt værktøjsoutput.

## Arkitektur

```
forge/
  cli.py              forge run "opgave"
  ui.py               rich-visning af en kørsel
  agent/loop.py       agent-løkken
  agent/prompts.py    systemprompt og indlæsning af AGENTS.md
  tools/              read_file, write_file, edit_file, list_dir, glob, grep, find_symbol, bash, todo_write
  providers/          base.py (neutrale typer), anthropic.py, openai_compat.py, fake.py
  sandbox/            base.py (Executor-interface), local.py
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

> Windows: ligger projektet i en meget dyb mappe, kan `jsonschema` ramme grænsen for stilængde. Peg i så fald
> `UV_PROJECT_ENVIRONMENT` på en kortere sti.
