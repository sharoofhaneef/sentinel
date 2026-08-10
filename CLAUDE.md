# CLAUDE.md

Guidance for AI assistants working in this repository.

## What this is

Sentinel — a local-first personal AI agent desktop app. FastAPI backend +
vanilla JS frontend, served to a pywebview window on `127.0.0.1:8743`, with
Ollama for inference. Memory, tool use, voice, and a proactive heartbeat.

Read [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) before changing anything
structural. The reasoning behind the load-bearing decisions is in
[docs/adr/](docs/adr/).

## Hard constraints

These are settled decisions, not preferences. Do not violate them without an
explicit conversation.

1. **4 GB VRAM is the binding constraint.** The dev machine is an RTX 3050
   Laptop. A 7B Q4 model is the ceiling and already spills ~60/40 to CPU.
   Every model choice must fit this budget. Embeddings, STT, and TTS stay on
   the CPU; the GPU belongs to Ollama. `num_ctx` stays at 4096.
2. **No Node, no npm, no build step.** The frontend is plain ES modules and
   plain CSS, served straight from disk. Vendored libraries go in
   `frontend/vendor/` as pre-minified files.
3. **No agent frameworks.** No LangChain, LlamaIndex, or similar. The agent
   loop is ~200 lines of readable Python and stays that way.
4. **New dependencies need justification.** The project deliberately runs on a
   short requirements list. Prefer the standard library and what is already
   installed.
5. **Local-first.** No telemetry, no analytics, no cloud calls that are not
   explicitly user-initiated.

## Code style

Match what is already there — the codebase is internally consistent, so imitate
the nearest file rather than importing outside conventions.

- Small flat modules in `backend/`. One concern per file. No package nesting.
- Each module owns its own `APIRouter` and is included in `server.py`.
- Comments explain **why**, especially for non-obvious workarounds. The existing
  comments in `tts.py` and `agent_loop.py` are the standard to match: they
  record a real problem and the reason for the fix.
- Type hints on function signatures. Modern syntax (`str | None`, not `Optional[str]`).
- ~100 character lines. Ruff enforces this; run `ruff format` before committing.

## Layout

```
app.py              Entrypoint: uvicorn thread + pywebview window
backend/            One module per concern, each with its own router
  server.py         Route mounting. include_router() MUST come before app.mount("/")
  providers.py      LLM seam - all model calls go through get_provider()
  context.py        Prompt assembly, memory recall, token budgeting
  agent_loop.py     Tool-calling loop, NDJSON events
  tools.py          Tool definitions, sandboxing, confirmation gate
  memory_store.py   SQLite + embeddings
  memory_worker.py  Background extraction (waits for idle GPU)
frontend/           Vanilla JS, no build step
data/               Runtime state - NEVER COMMITTED
tests/              pytest, no GPU/network/Ollama required
docs/               Architecture, ADRs, config, security, known issues
```

## Things that will bite you

- **`server.py` router order.** `StaticFiles` is mounted at `/` as a catch-all.
  Every `include_router` must come before it or the route 404s.
- **`data/` is gitignored.** `sentinel.db` holds the user's real conversations
  and extracted personal facts. Never commit it, never paste its contents, and
  check before sharing screenshots.
- **Changing `models.embedding` invalidates every stored vector.** Existing
  memories keep their old embeddings and compare nonsensically against new ones.
- **The memory worker waits on `generation_state.busy`.** Do not make it run
  eagerly; on 4 GB it would contend with the reply the user is reading.
- **`context.py` drops client-sent system messages** on purpose. The server owns
  the system prompt.

## Running and testing

```powershell
.\run.bat                 # start the app (needs Ollama running)
pytest -q                 # tests - no GPU, network, or Ollama needed
ruff check . ; ruff format .
mypy backend
```

Tests must never touch `data/sentinel.db` — use a `tmp_path` fixture.

## Documentation upkeep

Docs are part of the deliverable here; this repo is a portfolio piece.

- A new config key means a row in [docs/CONFIGURATION.md](docs/CONFIGURATION.md).
- A new tool means a row in [docs/SECURITY.md](docs/SECURITY.md).
- A structural change means updating [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).
- A decision worth defending later means a new ADR.
- A user-visible change means a [CHANGELOG.md](CHANGELOG.md) entry.
- Fixing something in [docs/KNOWN_ISSUES.md](docs/KNOWN_ISSUES.md) means moving
  it to the "Fixed" section in the same commit.
