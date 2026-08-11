# Sentinel

**A personal AI agent that runs entirely on your own machine — and fits in 4 GB of VRAM.**

[![CI](https://github.com/sharoofhaneef/sentinel/actions/workflows/ci.yml/badge.svg)](https://github.com/sharoofhaneef/sentinel/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.12](https://img.shields.io/badge/python-3.12-blue.svg)](https://www.python.org/downloads/)

Sentinel is a desktop AI assistant with long-term memory, tool use, voice, and a
pulse. No API keys, no cloud round-trips, no telemetry — the model, the
embeddings, the speech recognition, and the speech synthesis all run locally
against [Ollama](https://ollama.com). Your conversations never leave the machine.

![Sentinel](docs/images/screenshot.jpg)

*Sentinel greeting the user unprompted (the daily heartbeat), answering, and —
in the right-hand panel — a profile memory it extracted from the conversation on
its own, in the background, while the GPU was idle. The HUD along the top tracks
VRAM and tokens/sec live.*

---

## What it does

- **Remembers you.** A three-tier memory system (profile / fact / episode) learns
  durable things about you in the background and recalls them by semantic
  similarity, so context survives across sessions instead of dying with the chat.
- **Does things, with your permission.** Twelve tools — read files, search your
  disk, search the web, write files, open apps, run PowerShell. Anything
  destructive — and any call that leaves the machine, including web searches —
  stops and waits for an explicit **Allow** or **Deny** in the chat, and the
  obviously catastrophic is refused before you're even asked.
- **Listens and speaks.** Whisper transcribes your voice and Piper speaks the
  reply, both fully offline, both pinned to the CPU. Turn the wake word on and
  you can talk to it from across the room without touching the keyboard — it
  listens for one phrase and transcribes nothing until it hears it. Off by
  default, because holding the microphone open should be your call.
- **Speaks first.** A background heartbeat delivers reminders when they come due
  and greets you once a day — the agent has a life outside your prompts.
- **Stays running when you close it.** Sentinel lives in the system tray, so a
  reminder that comes due with the window shut arrives as a Windows
  notification. Click it and the window comes back with the message already in
  the chat.
- **Shows its vitals.** A live HUD reports GPU utilization, VRAM, RAM, and
  tokens/sec while the model is generating.

## Why it's interesting

Sentinel is built for an **RTX 3050 Laptop with 4 GB of VRAM**, and that
constraint drives nearly every design decision in the codebase. A 7B model at Q4
already spills to the CPU on this hardware, which means VRAM is a budget that
every subsystem has to negotiate for:

| Decision | Reason |
|---|---|
| Embeddings run with `num_gpu: 0` | A 274 MB embedding model loaded on the GPU would evict the chat model mid-conversation. Pinning it to the CPU costs ~200 ms per embed and saves a multi-second reload. |
| The utility model *is* the chat model | Extraction and summarization reuse `qwen2.5-coder:7b` rather than loading a second model, because model swapping is the single most expensive operation on a 4 GB card. |
| `num_ctx` capped at 4096 | The safe ceiling before KV cache growth pushes more layers onto the CPU. |
| Whisper and Piper are CPU-only | The dedicated GPU is reserved exclusively for LLM inference. |
| Memory extraction waits for an idle GPU | The background worker polls `generation_state.busy` and only runs when you are not mid-generation, so it never competes with the response you are reading. |
| No vector database | 10–10,000 memories is a NumPy matrix multiply, not a database problem. See [ADR-0001](docs/adr/0001-sqlite-numpy-over-vector-db.md). |

There is also no build step, no `package.json`, and no agent framework. The
frontend is vanilla JavaScript served straight from disk; the agent loop is
~200 lines of Python. Everything is inspectable.

## Quickstart

> **Windows only, today.** Sentinel depends on `piper.exe`, WebView2 via
> pywebview, and the Windows MME audio backend. The FastAPI core is portable, but
> the voice layer and launcher are not. See [Known issues](docs/KNOWN_ISSUES.md).

**Prerequisites:** Python 3.12+ and [Ollama](https://ollama.com/download). An
NVIDIA GPU is recommended but not required — without one the app runs and the
HUD simply reports `VRAM n/a`.

```powershell
# 1. Pull the models (~4.7 GB total)
ollama pull qwen2.5-coder:7b
ollama pull nomic-embed-text

# Optional: the CPU-pinned router for "Auto" model routing (~1 GB)
ollama pull qwen2.5:1.5b-instruct

# 2. Set up the environment
git clone https://github.com/sharoofhaneef/sentinel.git
cd sentinel
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt

# 3. Fetch the Piper TTS binary and voice model (~85 MB, not in git)
python scripts/fetch_assets.py

# 4. Run
.\run.bat
```

The app opens in a native window. First launch writes `data/config.json` from
the defaults and creates `data/sentinel.db`.

## Architecture at a glance

```mermaid
flowchart TB
    UI["pywebview window<br/><i>vanilla JS, no build step</i>"]
    API["FastAPI<br/><i>127.0.0.1:8743</i>"]
    CTX["context.assemble<br/><i>persona + recall + token budget</i>"]
    LOOP["agent_loop.run<br/><i>NDJSON event stream</i>"]
    GATE{"Destructive<br/>tool?"}
    TOOLS["12 tools<br/><i>path-sandboxed</i>"]
    OLL["Ollama<br/><i>qwen2.5-coder:7b</i>"]
    DB[("sentinel.db<br/><i>memories · sessions · reminders</i>")]
    WORKER["memory_worker<br/><i>extracts when GPU idle</i>"]
    HB["heartbeat<br/><i>20s tick</i>"]
    TRAY["tray<br/><i>notifications when hidden</i>"]

    UI -->|"POST /api/chat"| API --> CTX --> LOOP --> OLL
    LOOP --> GATE
    GATE -->|"yes"| UI
    GATE -->|"no"| TOOLS
    UI -.->|"POST /api/tools/confirm"| TOOLS
    TOOLS --> LOOP
    CTX <--> DB
    WORKER --> DB
    LOOP -.-> WORKER
    HB -->|"/ws/agent"| UI
    HB --> DB
    HB -.->|"window hidden"| TRAY --> UI
```

Full walkthrough in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), with the
reasoning behind each choice recorded as [ADRs](docs/adr/).

## Project status

Sentinel is being built in four pillars. All four have landed:

| Pillar | Status | What it means |
|---|---|---|
| **Soul** — identity + memory | ✅ Shipped | Config system, provider seam, 3-tier memory, background extraction, memory panel |
| **Hands** — tool use | ✅ Shipped | 12 tools, path sandboxing, confirm-before-acting gate, multi-iteration loop |
| **Heartbeat** — proactive life | ✅ Shipped | Scheduler, reminders, daily greeting, offline outbox, tray presence with native notifications, wake word |
| **Tiered brain** — model routing | ✅ Shipped (opt-in) | CPU-pinned 1.5B router answering trivial turns, 7B for everything else, failing up on any doubt |

Routing is off by default (`routing.enabled`) and only applies when you pick
**Auto** in the model dropdown — an explicit model choice is never second-guessed.
See [ADR-0006](docs/adr/0006-cpu-resident-router.md).

The cloud escalation path is deliberately built-but-unplugged: `providers.py`
defines an `LLMProvider` protocol and `get_provider()` raises for anything other
than Ollama until a key is configured. That seam is intentional, not unfinished
— see [ADR-0003](docs/adr/0003-ollama-only-behind-a-provider-protocol.md).

## Documentation

| Document | What's in it |
|---|---|
| [ARCHITECTURE.md](docs/ARCHITECTURE.md) | Request lifecycle, memory pipeline, tool handshake |
| [CONFIGURATION.md](docs/CONFIGURATION.md) | Every config key, and its safe range on 4 GB |
| [SECURITY.md](docs/SECURITY.md) | Threat model for an agent that can run shell commands |
| [KNOWN_ISSUES.md](docs/KNOWN_ISSUES.md) | Honest defect register |
| [adr/](docs/adr/) | Why the important decisions were made |
| [CONTRIBUTING.md](CONTRIBUTING.md) | Dev setup, tests, code style |

## Development

```powershell
pip install -r requirements-dev.txt
pre-commit install

ruff check .          # lint
ruff format .         # format
mypy backend          # types
pytest -q             # tests
```

## License

[MIT](LICENSE)
