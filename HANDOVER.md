# Overdragelse

Skrevet 2026-12-12. Læs denne fil først, når arbejdet genoptages. [README.md](README.md) forklarer, hvordan alt virker.

## Hvor er vi?

forge er en kodeagent til terminalen. Man giver den en opgave, og så læser den kode, retter filer og kører tests, mens
faste regler og Docker begrænser, hvad den må. En læringsside viser trin for trin, hvad der sker.

- Alle syv faser er bygget og ligger på `main`. Der er ingen halvfærdige grene.
- Seneste fulde testkørsel: 245 bestået, 0 fejlet, 1 sprunget over (den koster penge).
- Læringssiden gemmer sine data i `data/forge.db` (SQLite), som er med i git.
- forge kan bruge Anthropic direkte, OpenRouter eller en lokal model.
- En gratis model løste 7 af 8 øveopgaver med ét forsøg pr. opgave. **Betalte modeller er ikke målt endnu.**

## Kom i gang på en ny computer

Kræver git og Docker. Terminalversionen kræver også [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/KristianMeier/forge-coding-agent
cd forge-coding-agent
docker compose up --build -d          # læringssiden: http://localhost:8095
```

Siden virker uden nøgle. Til terminalversionen skal du bruge en nøgle:

1. Kopiér `.env.example` til `.env`.
2. Lav en ny nøgle på https://openrouter.ai/settings/keys kun til forge, med et loft på fx 5 dollars. Genbrug ikke den
   gamle: den har stået i en chat, og noget andet end forge brugte den også. Slet den, når intet andet bruger den.
3. Skriv nøglen efter `OPENROUTER_API_KEY=` i `.env`. Filen bliver aldrig sendt til GitHub.

Tjek, at alt virker:

```bash
uv sync
uv run pytest -q                      # tager 4-6 minutter, koster intet
```

Kan `uv` ikke hente pakker, peger computeren måske på et andet pakkelager. Sæt `UV_INDEX_URL=https://pypi.org/simple`.

## Næste trin, i rækkefølge

### 1. Mål forge med rigtige modeller (koster ca. 1 dollar)

Det er projektets vigtigste mangel: hele idéen er, at valgene er målt. Kør først én opgave for at se den rigtige pris:

```bash
uv run forge bench run --provider openrouter --model anthropic/claude-haiku-5.5 --tasks slugify-unicode
```

Kør derefter hele testen med hver model (8 opgaver × 3 forsøg):

```bash
uv run forge bench run --provider openrouter --model anthropic/claude-haiku-5.5 --attempts 3 --out bench-results/haiku
uv run forge bench run --provider openrouter --model anthropic/claude-sonnet-5.5 --attempts 3 --out bench-results/sonnet
uv run forge bench run --provider openrouter --model qwen/qwen4-35b-a3b --attempts 3 --out bench-results/qwen
uv run forge bench report bench-results/haiku bench-results/sonnet bench-results/qwen --out docs/benchmark.md
```

Overslag: Haiku 0,04 dollars, Sonnet 0,80 og Qwen 0,01. Regn med op til 5 gange så meget, hvis modellerne bruger flere
tokens. `bench-results/` er **ikke** med i git, så gem rapporten i `docs/`, og opdater resultattabellen i README.

**Færdig når:** README viser løsningsrate, pris og usikkerhed for mindst to betalte modeller.

### 2. Luk hullet med `cat .env`

Reglerne beskytter `.env` mod filværktøjerne, men i tilstanden `auto` må agenten køre `cat .env`, så modellen kan se
indholdet. Reglerne ligger i `forge/sandbox/policy.py`. To muligheder:

- **Anbefalet:** skjul beskyttede filer for containeren i `forge/sandbox/docker.py`, fx ved at lægge en tom fil over dem.
  Det virker, uanset hvordan kommandoen er skrevet.
- Afvis kommandoer, der nævner beskyttede filer. Det er lettere, men kan omgås.

Husk læringssiden: "Prøv reglerne" viser hullet i dag (`frontend/src/Playground.tsx`), så teksten skal rettes samtidig.

**Færdig når:** en test viser, at `cat .env` i `auto` ikke kan vise indholdet i Docker-sandboxen.

### 3. Prøv terminalversionen selv

Den er kun testet automatisk. Brug et lille repo, hvor det ikke gør noget, hvis noget går galt:

```bash
uv run forge --provider openrouter --repo sti/til/repo --mode ask
```

Skriv ned, hvad der er uklart eller irriterende, og ret det.

### 4. Kan vente

- **SWE-bench Lite**, en stor offentlig test. Kræver ca. 120 GB disk og koster mere.
- **Tokenestimatet** er ikke sammenlignet med en rigtig tokenizer.
- **Komprimering**: det er ikke målt, om den gør modellen dårligere til at løse opgaver.
- **`Esc` i terminalversionen** stopper først før næste modelkald og ikke midt i et svar.

## Godt at vide

- **Databasen og flere computere:** kør `git pull`, før du starter, og push `data/forge.db` bagefter. Git kan ikke flette
  to udgaver af filen.
- **Databasen ændrer sig, når koden i `forge/` ændrer sig.** Siden optager da gennemgangene igen ved næste start. Det er
  meningen, og filen skal med i samme commit.
- **Repoet er offentligt.** Det, du skriver i "Prøv reglerne", bliver offentligt, hvis du pusher databasen.
- **Gratis modeller** kræver `--data-collection allow` og har en lav hastighedsgrænse. Brug dem ikke til privat kode.
- **Hvis tre Docker-tests fejler på én gang,** er det sandsynligvis Docker Desktop, der genstarter. Kør dem igen:
  `uv run pytest -m docker`.

## Aftaler for arbejdet

- Arbejd i faser. Afslut hver fase med tests, opdateret README og et commit.
- Spørg, før noget koster penge, og før arkitekturen ændres.
- Tjek den aktuelle dokumentation, før der skrives kode mod et bibliotek eller API.
- Ingen nøgler, `.env`-filer eller persondata i koden eller historikken.
- Tal, der ikke er målt, skal markeres tydeligt.
