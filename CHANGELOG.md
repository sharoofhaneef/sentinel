# Changelog

All notable changes to this project are documented here.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and
the project aims to follow [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- **Wake word (opt-in).** Say "Hey Jarvis" and Sentinel raises its window,
  listens until you stop talking, and sends what you said as an ordinary chat
  turn — so memory, tools, and the spoken reply all work as if you had typed it.
  Runs three small ONNX models at ~1.6% of one CPU core; **nothing is
  transcribed until the phrase fires**. Off by default (`wake_word.enabled`),
  and needs `python scripts/fetch_assets.py` for the ~3.7 MB of models. The
  phrase is a config key, so swapping it later costs nothing at runtime
- **Tray presence.** Closing the window now hides Sentinel to the notification
  area instead of quitting, so the heartbeat keeps running and reminders have
  somewhere to land. Reminders and greetings that fire while the window is
  hidden or minimized raise a native Windows notification; clicking it — or
  double-clicking the tray icon — brings the window back, and the message is
  waiting in the chat either way. Right-click the icon for Open and Quit.
  No new dependency: the icon is a WinForms `NotifyIcon` on the pythonnet
  runtime pywebview already uses, drawn at startup rather than shipped as an
  asset. Set `tray.enabled` to `false` for the old close-quits behavior
- **Tiered brain (pillar 4), opt-in.** An "Auto (routed)" entry in the model
  dropdown classifies each turn and answers trivial ones on a ~1.5B model pinned
  to the CPU with `num_gpu: 0`, leaving the GPU to the 7B. Cheap heuristics
  handle the obvious cases before any model runs, tools stay disabled on the
  small tier, and every router failure — timeout, missing model, bad JSON —
  falls up to the 7B. A muted badge above the reply says which brain answered.
  Enable with `routing.enabled`; an explicitly picked model is never routed
- Obviously destructive PowerShell (drive-root deletes, disk formatting,
  shadow-copy destruction, download-and-execute, ...) is now refused outright by
  a denylist tripwire, before the confirmation prompt is ever shown
- The confirmation card shows the full arguments of a gated tool call in a
  scrollable monospace block, instead of an 80-character summary
- `tts.gain` (default `1.6`) raises the level of spoken replies, which piper
  leaves correct but quiet for laptop speakers. Its output already peaks at full
  scale, so the gain runs through a soft-knee limiter rather than multiplying:
  +3.8 dB with nothing clipped, and no setting can overshoot the rail
- **Launching Sentinel twice now re-opens the window you already have** instead
  of starting a second copy. Previously every launch stacked another instance:
  the newcomer lost the race for port 8743 but still opened a window onto the
  first instance's server, so duplicates were indistinguishable from the real
  app while each added a tray icon and — with the wake word on — its own hold on
  the microphone. Found three of them running at once. The new launch asks the
  running instance to come to the front via `POST /api/present` and exits;
  if nothing answers, or the instance is headless, it starts normally
- **A port conflict now explains itself.** If something that is not Sentinel
  holds `127.0.0.1:8743`, startup stops with a message box naming the program
  and its PID, instead of opening a window onto whatever else is answering
  there. The old failure was mute by construction: uvicorn died inside a daemon
  thread, under `pythonw.exe`, with no console for the traceback to reach.
  `app.py` now binds the port itself and hands the socket to uvicorn, so
  checking the port and claiming it are one operation with no race between them

### Fixed
- **Spoken replies are intelligible.** Voice output had been playing loud hiss
  with the words buried under it. `tts.py` asked piper for a WAV on stdout
  (`--output_file -`), and piper writes that through a *text-mode* handle on
  Windows: the CRT inserts `0x0D` ahead of every `0x0A` byte in the PCM and
  shifts every sample after it. Nothing failed loudly — the WAV still parsed,
  the buffer still drained, `/api/tts` still returned 200 — the audio was just
  scrambled. Measured, 64% of the signal's energy sat above 3 kHz where clean
  speech keeps ~85% below 1 kHz. Synthesis now uses `--output_raw`, which goes
  out over a binary handle, and takes the sample rate from the voice model's
  sidecar JSON instead of the header it no longer has
- **The memory panel was dead on arrival.** `#memory-panel { display: flex }`
  overrode the `hidden` attribute, so the panel was permanently on screen while
  the code that fills it still believed it was closed and returned early. The
  result: one of the four pillars rendered empty on every launch, and its toggle
  button looked broken. `hidden` is now authoritative, enforced by a
  `[hidden] { display: none !important }` rule
- **Markdown was barely rendered.** `markdown-lite.js` handled fenced code and
  nothing else, so every `**bold**`, `*emphasis*`, list bullet, heading and
  inline `code` span reached the screen as literal punctuation. It now covers
  the constructs a chat model actually emits, with code spans and links parked
  behind placeholders so backticked `**` stays literal and URLs full of
  underscores are not italicised. Link hrefs are scheme-checked, so a model
  emitting `javascript:` cannot produce a working link
- Conversations started by a daily greeting are titled from the greeting instead
  of all appearing as "New chat"
- The message list no longer yanks itself to the bottom while you are scrolled
  up reading; it follows the stream only if you were already at the bottom. A
  proactive message still forces the scroll, since it is the reason to look

- Enabling routing without pulling the router model no longer kills the stream
  on small-tier turns: if the small tier fails before producing any text, the
  answer fails up to `chat_default` inside the same response (found by live
  test — the heuristics route "hi" to the small tier without ever touching the
  model, so a missing model only surfaces at answer time)
- `web_search` now says "Search page could not be parsed" when a 200 response
  yields zero results and does not look like a genuine empty-results page, so a
  DuckDuckGo markup change is visible instead of reading as "No results."
- The server no longer dies at import on machines without an NVIDIA GPU.
  `nvmlInit()` is guarded and the HUD degrades to CPU/RAM, showing "VRAM n/a"
- The Whisper model loads on first transcription instead of at import, removing
  seconds of startup cost (and a silent ~500 MB download) for every user
- Closed the `LLMProvider` abstraction leak: `stream_chat_raw` is part of the
  protocol with a documented chunk contract, rather than an Ollama-only method
  the agent loop depended on
- Removed a UTF-8 BOM from `requirements.lock` that made its first line unparseable
- Importing the app no longer connects the speakers. `tts.py` opened its output
  stream at module scope, so anything that imported the module — including, now,
  the test suite — started a PortAudio callback thread. The warm-up moved to
  `tts.warm_up()` in the server lifespan; a real user's startup is unchanged
- `stt.py` imports `faster_whisper` inside `_get_model()` rather than at module
  scope, keeping ctranslate2 and onnxruntime out of the import graph of every
  consumer of `server.py`

### Changed
- **`run_command` is now default-deny.** It used to run any PowerShell that
  dodged eight destructive-pattern regexes; a denylist over a shell string asks
  "is this one of the eight bad things" when the interesting failure was always
  the ninth, and `-EncodedCommand`, `iex $x`, an alias, a backtick, or `cmd /c`
  each walked past it in one edit. Only names in `tools.cmdlet_allowlist` (28
  read-only cmdlets) or `tools.command_allowlist` (**empty by default**) now
  start, so out of the box this is "PowerShell for looking at things" and cannot
  launch an external program at all. The policy deliberately does not parse
  PowerShell — it finds the token in command position of every segment and
  refuses whatever it cannot resolve statically (script blocks, `$(...)`,
  backticks, a command held in a variable), so it fails toward a false refusal
  rather than a silent bypass. Commands must be bare names, since `C:\evil\git.exe`
  has stem `git`; every pipeline segment is checked, not just the first; an
  allowlisted program must resolve to a real binary rather than a `.bat`; and the
  destructive patterns stay as a backstop that runs *first*, so widening the list
  cannot re-enable `Remove-Item -Recurse -Force C:\`. **This removes capability
  you may have been using** — `git`, `python`, and `Where-Object { ... }` are
  refusals now; widen the two lists, or set `tools.command_policy` to
  `"denylist_only"` for the old behavior. See
  [ADR-0009](docs/adr/0009-allowlist-over-denylist-for-the-shell.md)
- `tools.allowed_roots` finally applies to `run_command`. Literal path arguments
  are checked against the same roots the file tools use — best-effort, since a
  path built from a variable is not visible to a policy that will not parse the
  language
- The confirmation card for a command shows what it **resolved to** — the cmdlet
  name, or the executable and the full path that will start, plus the working
  directory — rendered from the same decision object that allowed it, so the card
  and the policy cannot drift apart. Judging "this starts git.exe, from here" is
  a much smaller act than reading a shell string correctly
- **The interface was rebuilt around the conversation.** Sessions and memory
  were fixed columns costing 500px of a 1000px window before a word of the
  answer was drawn; they are overlay drawers now, and the conversation gets a
  centred reading measure that grows with the window and stops at 88
  characters, so a small window is not stranded in whitespace. Assistant replies lost their
  bubble — a long answer with headings, lists and code inside a rounded box
  reads like a quotation of itself — while the user's messages keep theirs.
  Hardware telemetry moved from a strip above the first message to a status bar
  at the bottom edge, and the emoji buttons, the native dropdown and the 110px
  cartoon avatar were replaced by a consistent icon set and a small orb that
  shows when the agent is speaking or listening
- The window and wordmark follow `agent_name` instead of saying "Local AI"
- A new conversation opens on an empty state naming what the agent can actually
  do — remember, act on its own, use tools — with each card sending that prompt
- `web_search` and `fetch_url` now require confirmation by default: a live test
  showed the model searching the web unprompted on an ordinary personal
  question, sending conversation-derived text off the machine. Outbound calls
  are now explicitly user-approved, keeping the local-first promise literal;
  remove them from `tools.confirm_required` to restore the old convenience
- `requirements.txt` now bounds every dependency with a lower bound and a
  major-version cap, so a fresh install cannot silently pick up a breaking major
- The database path is defined once, in `backend/config.py`. `memory_store`,
  `reminders`, and `sessions_store` read `config.DB_PATH` instead of each
  computing their own, so redirecting the database is a one-line patch
- Cleared the ruff and mypy baselines entirely — no per-module suppressions
  remain, and CI lints, formats, and type-checks the whole repository
- Schema creation moved from `server.py`'s module scope into its lifespan
  handler. It still runs before the first request, but importing the app no
  longer writes to `data/sentinel.db` — which is what let `/api/chat`'s routing
  wiring get real tests instead of live testing only

### Added
- Tests for `/api/chat` itself: that "Auto" is resolved and announced before the
  answer streams, that an explicitly picked model is never routed, that the
  small tier runs without tool definitions, and that a small-tier failure is
  retried on the 7B only when nothing has been streamed yet
- Documentation coverage is now enforced by tests: a new tool that is missing
  from `SECURITY.md`, or a config key missing from `CONFIGURATION.md`, fails the
  build. Broken relative links between docs fail too
- Packaging guards asserting `.gitignore` and the pre-commit protections are
  intact, and that `requirements.lock` stays in sync with `requirements.txt`
- CI runs the pre-commit hooks, so protection no longer depends on each clone
  remembering `pre-commit install`
- The import smoke job gates the build instead of reporting into the void
- Project documentation: README, architecture guide, ADRs, configuration
  reference, security model, and known-issues register
- Version control with a `.gitignore` that excludes runtime state and personal data
- Test suite covering config merging, embedding storage, memory recall ranking,
  context budgeting, and tool path sandboxing
- CI (ruff, mypy, pytest) and pre-commit hooks
- `scripts/fetch_assets.py` to fetch the Piper binary and voice model, replacing
  ~85 MB of vendored binaries

---

## Pillar 3 — Heartbeat — 2026-08-10

Proactive behavior: the agent now acts without being prompted.

### Added
- 20-second heartbeat tick delivering due reminders (`backend/heartbeat.py`)
- Reminder store and API (`backend/reminders.py`)
- `set_reminder`, `list_reminders`, and `cancel_reminder` tools
- Once-per-day greeting on first interaction
- `/ws/agent` push channel with an offline outbox, so reminders raised while the
  window is closed are delivered on reconnect
- `heartbeat` configuration block

## Pillar 2 — Hands — 2026-08-10

Tool use, with a human in the loop.

### Added
- Agent loop with multi-iteration tool calling and an NDJSON event stream
  (`backend/agent_loop.py`)
- Nine tools spanning filesystem, web, and system access (`backend/tools.py`)
- Path sandboxing to `tools.allowed_roots`
- Confirm-before-acting gate for `write_file`, `open_path`, and `run_command`,
  with Allow/Deny surfaced in the chat
- Workaround for small qwen models emitting tool JSON as plain text outside the
  template's `<tool_call>` tags

## Pillar 1 — Soul — 2026-08-10

Identity and long-term memory.

### Added
- Configuration system with deep-merge over defaults (`backend/config.py`)
- `LLMProvider` protocol seam with an Ollama implementation (`backend/providers.py`)
- Three-tier memory — profile, fact, episode — in SQLite with 768-dim embeddings
  stored as normalized float32 BLOBs (`backend/memory_store.py`)
- Cosine recall in NumPy, no vector database
- Background extraction worker that waits for an idle GPU (`backend/memory_worker.py`)
- Context assembly with memory injection and token budgeting (`backend/context.py`)
- Memory browser panel in the UI

### Changed
- Embeddings pinned to CPU with `num_gpu: 0` so the embedding model can never
  evict the chat model from 4 GB of VRAM

## Initial build — 2026-07-13

### Added
- FastAPI backend served to a pywebview window on `127.0.0.1:8743`
- Streaming chat against Ollama
- Session storage and switching
- Hardware HUD over `/ws/stats` — GPU, VRAM, RAM, tokens/sec
- Syntax highlighting and a hand-rolled markdown renderer
- Local STT (faster-whisper `small.en`, CPU) and TTS (Piper, CPU)
- Animated avatar synchronized to speech playback
