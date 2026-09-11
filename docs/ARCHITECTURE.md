# Architecture

Sentinel is a single Python process that serves a static frontend to a native
window on `127.0.0.1:8743`. There is no build step, no bundler, and no agent
framework. This document traces what actually happens when you send a message.

## Process shape

`app.py` starts uvicorn on a daemon thread and hands the URL to pywebview, which
opens a WebView2 window. The window is a browser; the "desktop app" is that
browser pointed at localhost. A third thread owns the tray icon.

**One instance at a time.** Before any of that, `app.py` POSTs to
`/api/present`. If a Sentinel is already running it raises that window and this
process exits; only if nothing answers does it start a server of its own. The
check matters because the failure it prevents is invisible: a second launch
loses the race for port 8743 but still opens a window pointing at the *first*
instance's server, so the duplicate looks and behaves exactly like the real
thing — while adding its own tray icon and, with the wake word on, its own hold
on the microphone. Asked over HTTP rather than via a lock file (which goes stale
on a crash) or a named mutex (which cannot raise the window it just refused).

If nothing answers, `app.py` binds `8743` itself and hands the bound socket to
uvicorn. Binding *is* the availability check, so there is no gap in which
another process could take the port between testing it and claiming it. When the
bind fails the port belongs to something that is not Sentinel, and the app says
so in a message box — naming the offending program via `psutil` — and exits.
That path exists because its failure is otherwise mute: uvicorn would die inside
a daemon thread, under `pythonw.exe` with no console to print to, and the window
would open onto whatever *else* is answering on 8743.

```mermaid
flowchart LR
    subgraph proc["python.exe"]
        WV["pywebview<br/>WebView2 window"]
        UV["uvicorn thread<br/>127.0.0.1:8743"]
        TR["tray thread (STA)<br/>NotifyIcon"]
    end
    OLL["ollama.exe<br/>:11434"]
    WV -->|"HTTP"| UV
    UV -->|"HTTP"| OLL
    TR -->|"show / hide / destroy"| WV
    UV -.->|"presence.notify_if_away"| TR
```

Two consequences fall out of this and explain several oddities in the codebase:

1. **The frontend is same-origin with the API**, so there is no CORS layer.
2. **The window is a WebView2 instance, not Chrome**, and its permission
   surface is unreliable — `getUserMedia` hangs it outright, which is why
   microphone capture lives in Python. See
   [ADR-0005](adr/0005-backend-side-microphone-capture.md).

Router mount order in `backend/server.py` is load-bearing. `StaticFiles` is
mounted at `/` as a catch-all, so **every `include_router` call must come before
it** or the API routes return 404.

**Importing a module defines things; the lifespan does things.** `server.py`'s
lifespan handler is where the database schema is created, the memory worker and
heartbeat start, the wake word listener opens the microphone, and the TTS output
stream warms up. None of that runs at import, and the rule is worth keeping:
every time work crept into module scope it cost something far from where it was
written — a server that died at import on machines without an NVIDIA GPU, a
silent 500 MB Whisper download on first launch, an audio device opened by
anything that so much as imported `tts`, and a `/api/chat` that could not be
tested because reaching it wrote to the user's real `sentinel.db`.

## Frontend

Plain scripts in load order, sharing one global scope — not ES modules. The
coupling is real and load order in `index.html` is load-bearing: `drawers.js`
defines `closeDrawers`/`isDrawerOpen` before `sessions.js` and `memory.js` call
them, `chat.js` defines `inputEl` and `autosize` before `voice.js` uses them.

| File | Owns |
|---|---|
| `markdown-lite.js` | The Markdown subset, escaping, code highlighting |
| `drawers.js` | Opening/closing the two overlay panels |
| `hardware.js` | The status bar, over `/ws/stats` |
| `sessions.js` | Conversation list, load/persist, titling |
| `memory.js` | The memory drawer's four tabs |
| `avatar.js` | The orb's talking/listening states, TTS queue |
| `voice.js` | Voice toggle, dictation, sentence splitting for TTS |
| `chat.js` | Composer, streaming, tool cards, empty state |
| `proactive.js` | `/ws/agent`: reminders, greetings, wake word states |

**Layout.** The conversation gets a reading measure (`--measure`) centred in the
window, and nothing is allowed to take width from it. The measure is
`clamp(56ch, 76vw, 88ch)` rather than a flat character count: a fixed column
strands a small window in whitespace, so it grows with the window and stops
where prose would start to suffer. Sessions and memory are overlay drawers
rather than columns — as fixed
panels they cost 500px of a 1000px window before a word of the answer was
drawn. The measure lives in `#messages`'s own padding, not in each child's
`max-width`, so the content box *is* the column: that is what makes "align
right" on a user bubble mean the column's edge instead of the window's.

**Two rules worth keeping.** The `hidden` attribute is the single source of
truth for whether a drawer is open, and `[hidden] { display: none !important }`
exists because any component rule that sets a `display` silently defeats it.
Assistant messages deliberately get no bubble: a long answer with headings,
lists and code inside a rounded box reads like a quotation of itself.

## Request lifecycle

```mermaid
sequenceDiagram
    participant UI as Frontend
    participant API as /api/chat
    participant CTX as context.assemble
    participant DB as sentinel.db
    participant LOOP as agent_loop.run
    participant OLL as Ollama
    participant W as memory_worker

    UI->>API: POST {model, messages, session_id}
    API->>CTX: assemble(session_id, messages)
    CTX->>CTX: drop client system messages
    CTX->>OLL: embed(last 2 user messages)
    CTX->>DB: cosine search (fact, episode)
    DB-->>CTX: top-4 above 0.35
    CTX-->>API: [system, ...budgeted history]
    opt model == "auto"
        API->>OLL: router classify (CPU, num_gpu 0)
        OLL-->>API: {"route": "small" | "big"}
        API-->>UI: {"t":"route"}
    end
    API->>LOOP: run(model, messages, with_tools)
    loop up to max_iterations
        LOOP->>OLL: stream_chat_raw(+ tool definitions)
        OLL-->>LOOP: text chunks / tool_calls
        LOOP-->>UI: NDJSON events
    end
    LOOP-->>W: enqueue session
    W->>W: wait for idle GPU (3s debounce)
    W->>OLL: extraction pass (JSON schema)
    W->>DB: insert deduped memories
```

The response is `application/x-ndjson` — one JSON object per line, five event
types: `route`, `text`, `tool_start`, `confirm`, `tool_end`. Streaming NDJSON
rather than SSE keeps the client parser to a `split("\n")` and avoids SSE's field
encoding.

### Auto routing

When the model dropdown is set to **Auto**, `backend/routing.py` resolves it to a
concrete model before the loop starts. Cheap heuristics decide the obvious cases
(code fences, links, paths, long messages, and tool-intent words go big; bare
greetings go small); only the ambiguous middle costs a classification call to a
~1.5B model pinned to the CPU with `num_gpu: 0`. `small` turns are answered by
that same model with tools disabled; `big` is the ordinary 7B path.

Every router failure — timeout, missing model, bad JSON — routes to
`chat_default`, and an explicitly picked model is never routed at all. The
feature is off by default (`routing.enabled`). See
[ADR-0006](adr/0006-cpu-resident-router.md).

## Context assembly

`backend/context.py` builds every prompt from scratch on each turn. The system
prompt is **server-owned**: `context.py:41` filters out any `system` message the
client sent, so the frontend cannot alter the persona or smuggle in
instructions.

The assembled system prompt is up to four blocks:

1. Persona, with `{agent_name}` substituted and the current local time appended.
2. A tool-availability preamble, if tools are enabled.
3. `## What you know about the user` — **all** active `profile` memories, always.
4. `## Relevant memories from past conversations` — `fact` and `episode`
   memories retrieved by similarity for this turn.

Profile memories are unconditional because they are few and identity-defining
("the user's name is X"). Facts and episodes are retrieved because there may
eventually be thousands.

History is then truncated backwards against `input_budget_tokens` minus the
system prompt's cost, with `min_recent_messages` as a floor that overrides the
budget. Token estimation is `len(text) // 4` — deliberately crude, because the
budget already carries a wide safety margin below `num_ctx`.

If anything was dropped, the session's rolling episode summary is appended under
`## Earlier in this conversation (summarized)`, so truncation degrades into
compression rather than amnesia.

## Memory

Three kinds, in one table (`memories` in `sentinel.db`):

| Kind | Written by | Recall |
|---|---|---|
| `profile` | Extraction worker, `remember` tool, or the user via the UI | Always injected |
| `fact` | Same | Similarity search |
| `episode` | Rolling per-session summarizer | Similarity search (own session's episode excluded) |

Embeddings are 768-dim `nomic-embed-text` vectors, L2-normalized at write time
by `pack()` and stored as raw float32 BLOBs. Because they are pre-normalized,
cosine similarity is a plain dot product, and the entire search is:

```python
matrix = np.stack([unpack(r["embedding"]) for r in rows])
sims = matrix @ query
order = np.argsort(sims)[::-1][:top_k]
```

There is no vector database and no index. At the scale a personal agent reaches,
a full scan is microseconds. See [ADR-0001](adr/0001-sqlite-numpy-over-vector-db.md).

### Background extraction

`memory_worker.py` is an asyncio queue consumer, not a request-path step. After
a turn completes the session id is enqueued; the worker waits 3 seconds
(debounce, so a fast back-and-forth doesn't trigger repeated passes) and then
blocks until `generation_state.busy` is `False`.

That idle-wait is the important part. On a 4 GB card the extraction pass and the
chat response would otherwise contend for the same weights, and the user would
feel it as a stutter in the reply they are actively reading.

Extraction runs a constrained-JSON completion against the utility model, then
deduplicates: each candidate is embedded and compared against the most similar
existing memory of the same kind. Above `dedupe_similarity` (0.90) the existing
row is updated instead of a new one being inserted. `memory_state` tracks
`extracted_upto` and `summarized_upto` message offsets per session so work is
never repeated.

## Tool loop

```mermaid
sequenceDiagram
    participant M as Model
    participant L as agent_loop
    participant UI as Frontend
    participant P as command_policy
    participant T as tools.execute

    M-->>L: tool_call(write_file, {...})
    L-->>UI: {"t":"tool_start"}
    opt name == run_command
        L->>P: evaluate(command)
        P-->>L: Decision(allowed, commands, cwd)
        break not allowed
            L-->>UI: {"t":"tool_end","status":"error"}
            L->>M: "Blocked: ... do not retry"
        end
    end
    alt name in confirm_required
        L->>L: create_confirmation() → asyncio.Event
        L-->>UI: {"t":"confirm", confirm_id, policy}
        UI-->>UI: render full args + what it resolved to + Allow / Deny
        UI->>L: POST /api/tools/confirm
        L->>L: event.set()
    end
    alt approved
        L->>T: execute(name, args)
        T-->>L: result
        L-->>UI: {"t":"tool_end","status":"ok"}
    else denied
        L-->>UI: {"t":"tool_end","status":"denied"}
        L->>M: "The user DENIED this action. Do not retry it."
    end
```

The confirmation gate is a real `asyncio.Event` awaited inside the generator, so
the loop genuinely suspends mid-stream while the buttons sit in the chat. A
denial is fed back to the model as a tool message that explicitly instructs it
not to retry — without that, small models loop on the refused call.

`run_command` gets one extra step before the gate. `tools.evaluate_command` —
the single seam onto `backend/command_policy.py` — returns a `Decision`, and a
refusal short-circuits with an error event instead of a prompt. That ordering is
deliberate: the user should never see an Allow button for a command that will be
refused anyway.

The policy is **default-deny** and pure. It spawns nothing, reads the two
allowlists from config, and touches the filesystem only through an injected path
checker (`tools._check_path`, which is what subjects `run_command` to
`allowed_roots`), so the whole thing is testable in CI on a machine with no
PowerShell. It does not parse PowerShell; it finds the token in command position
of each segment and refuses whatever it cannot resolve statically, so it fails
toward a false refusal rather than a silent bypass.

An allowed `Decision` rides along on the `confirm` event as `policy`, and the
card renders it — the cmdlet name, or the executable and the path that will
start. Because the card reads the same object that made the decision, what it
claims and what was decided cannot drift apart. See
[ADR-0009](adr/0009-allowlist-over-denylist-for-the-shell.md) for the reasoning
and [SECURITY.md](SECURITY.md) for what the policy does and does not claim.

### The bare-JSON workaround

`qwen2.5-coder:7b` intermittently emits tool calls as plain text instead of
inside the template's `<tool_call>` tags, which means Ollama never parses them
into `message.tool_calls` and the user sees raw JSON in the chat.

`agent_loop.py:12-40` handles this by withholding the first `HOLD_LIMIT` (40)
characters of each reply. If the text starts with anything other than `{`, `<`,
or a backtick, it is immediately released and streamed normally — the common
case costs nothing perceptible. Otherwise the reply is buffered to completion
and reparsed as a tool call, falling back to plain text if that fails.

This is a workaround for a model quirk, not a design feature, and it should be
deletable once local models handle tool templates reliably.

## Voice

| | STT | TTS |
|---|---|---|
| Engine | faster-whisper `small.en` | Piper (`en_US-lessac-medium`) |
| Device | CPU, `int8`, 4 threads | CPU subprocess |
| Capture/playback | `sounddevice` (PortAudio) in Python | `sounddevice` output stream |
| Trigger | `POST /api/stt/start` → `/stop` | `POST /api/tts` |

Both are CPU-only by policy: the GPU belongs to Ollama.

TTS playback holds **one output stream open for the whole session**, opened at
the device's own native sample rate, with Piper's 22050 Hz output resampled in
NumPy via `np.interp`. This is deliberate — trusting the MME backend to resample
produced audio played at roughly 2× speed. Idle frames carry an inaudible noise
floor so Bluetooth sinks don't drop to standby between sentences
(`backend/tts.py:20-31`).

`synthesize_and_play` blocks for the playback duration, which is what gives the
frontend orb an accurate "talking" window without a separate timing channel.

## Heartbeat

A 20-second tick (`backend/heartbeat.py`) that fires due reminders and composes
a once-per-day greeting, pushed to the client over `/ws/agent`. Messages
generated while no client is connected go to an outbox and are delivered on
reconnect, so closing the window doesn't silently drop a reminder.

## Voice input and the wake word

`backend/mic.py` is the single owner of the input device. It is exclusive, and
two features want it — push-to-talk in `stt.py` and the always-on listener — so
one `sd.InputStream` is opened and frames are fanned out to subscribers. It
closes when the last subscriber leaves, so the app never holds the microphone
with no feature using it. Frames arrive on PortAudio's callback thread, so
subscribers only enqueue; all real work happens on worker threads.

`backend/wake_word.py` runs three ONNX models in series — mel-spectrogram,
speech embedding, per-phrase classifier — at ~1.3 ms per 80 ms of audio. Only
the last stage knows the phrase, which is why `wake_word.model` is a config key.
When the score crosses the threshold it raises the window via
`presence.activate()`, records until the speaker stops (RMS endpointing over
consumed audio), transcribes with the existing Whisper model, and pushes the
transcript over `/ws/agent`. The frontend drops it into the composer and sends
it as an ordinary turn, so history, sessions, tools, and the spoken reply all
work exactly as they do for typed text.

Nothing is transcribed until the phrase fires, and the feature is off by
default. See [ADR-0008](adr/0008-always-on-wake-word.md).

## Tray presence

`backend/tray.py` puts a `System.Windows.Forms.NotifyIcon` in the notification
area, so the process survives closing the window and the heartbeat has somewhere
to deliver. It needs no new dependency: pywebview's Windows backend is already
WinForms-on-pythonnet, and Windows 10/11 render its balloon tips as native
toasts. The icon is drawn at runtime by `_draw_icon`, so no binary asset is
committed. It runs its own STA thread and message pump —
[ADR-0007](adr/0007-tray-on-its-own-message-pump.md) explains why it does not
borrow pywebview's.

`backend/presence.py` is the seam between the two. A connected `/ws/agent`
socket is **not** evidence anyone is watching: hiding a pywebview window does
not unload the page, so the socket stays open and a reminder would render into
a window nobody can see. presence holds that state separately, and `broadcast`
asks it — not the client set — whether to raise a notification. Nothing in
`backend/` imports the tray, so presence stays inert (window present, no
notifier) under pytest and the headless demo server.

The `closing` hook that turns the window's X into a hide is installed only after
the icon is confirmed on screen. If the tray fails to start, close still quits —
the alternative is a window that cannot be closed and no icon to quit from.

## Data

Everything lives in one SQLite file, `data/sentinel.db`:

| Table | Owner | Contents |
|---|---|---|
| `sessions` | `sessions_store.py` | Chat transcripts as JSON |
| `memories` | `memory_store.py` | Three-tier memory + embeddings |
| `memory_state` | `memory_store.py` | Per-session extraction watermarks |
| `reminders` | `reminders.py` | Pending and fired reminders |

`data/config.json` holds user configuration, deep-merged over `DEFAULTS` in
`backend/config.py` at startup and cached in-process.

**Neither file is in version control.** `sentinel.db` contains real personal
data by design.
