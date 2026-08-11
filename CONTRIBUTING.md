# Contributing

## Setup

Requires Python 3.12+, [Ollama](https://ollama.com/download), and Windows (see
[Known issues](docs/KNOWN_ISSUES.md)).

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt -r requirements-dev.txt
python scripts/fetch_assets.py
pre-commit install

ollama pull qwen2.5-coder:7b
ollama pull nomic-embed-text
```

Run with `.\run.bat`. The app writes `data/config.json` and `data/sentinel.db`
on first launch.

## Checks

```powershell
ruff check .          # lint
ruff format .         # format
mypy backend          # types
pytest -q             # tests
```

All four run in CI on every push. `pre-commit install` runs the fast ones
automatically before each commit.

## Tests

Tests live in `tests/` and must run **without a GPU, without a network, and
without Ollama**. That constraint is what keeps them usable in CI, and it shapes
what is testable: pure logic — config merging, embedding pack/unpack, cosine
ranking, token budgeting, path sandboxing.

Never touch `data/sentinel.db`. Use the `tmp_path` fixture and point
`config.DB_PATH` at it via monkeypatch; there is an existing pattern in
`tests/conftest.py`.

Anything needing a live model belongs in a manual check, not the suite.

## Style

The codebase is internally consistent — imitate the nearest file.

- Small flat modules in `backend/`, one concern each, each owning its `APIRouter`
- Type hints on signatures, modern syntax (`str | None`)
- ~100 character lines, enforced by ruff
- Comments explain **why**, not what. `tts.py` and `agent_loop.py` are the bar:
  they record the actual problem that motivated the code.

## Constraints

Before proposing a change, read the [ADRs](docs/adr/). These are settled:

- **4 GB VRAM budget** — no model choice may exceed it; GPU is Ollama's alone
- **No Node, no npm, no build step** — frontend is plain ES modules
- **No agent frameworks** — no LangChain or equivalent
- **New dependencies need justification**

## Documentation

Docs are part of the change, not a follow-up:

| Change | Also update |
|---|---|
| New config key | [docs/CONFIGURATION.md](docs/CONFIGURATION.md) |
| New tool | [docs/SECURITY.md](docs/SECURITY.md) |
| Structural change | [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) |
| Decision worth defending later | A new [ADR](docs/adr/) |
| User-visible change | [CHANGELOG.md](CHANGELOG.md) |
| Fixing a known issue | Move it to "Fixed" in [docs/KNOWN_ISSUES.md](docs/KNOWN_ISSUES.md) |

## Commits

Present tense, imperative, explaining why where it isn't obvious:

```
Lazy-load the Whisper model

Loading it at import blocked startup for several seconds even for users
who never touch voice input. Moves the entry to Fixed in KNOWN_ISSUES.md.
```

## A note on privacy

`data/sentinel.db` contains real personal data. It is gitignored, and
`.pre-commit-config.yaml` adds `detect-private-key` and a 500 KB file cap as
backstops — but check `git status` before committing, and check the memory panel
before sharing screenshots.
