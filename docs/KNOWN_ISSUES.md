# Known issues

A deliberately honest register of defects and rough edges. Everything here was
found by reading the code, not by a user hitting it.

Ordered by severity. Each entry names the file, the impact, and a suggested fix.
Resolved entries move to [Fixed](#fixed) rather than disappearing, so the
register shows what was dealt with as well as what remains.

---

## 1. Every DB helper opens its own connection

**Severity: Low** · `backend/memory_store.py` and siblings

Each function calls `_connect()` / `close()`. At single-user scale this is
free, and it sidesteps SQLite's thread-affinity rules — a reasonable trade. It
does mean no shared transaction can span two helpers, so `set_state` performs a
read and a write as separate connections with a race window between them.

*Fix:* not worth changing at current scale. Recorded so the reasoning is
explicit rather than accidental.

---

## 2. Windows-only

**Severity: Low (by design)** · `tts.py`, `run.bat`, `tools.py`, `tray.py`

`piper.exe`, `os.startfile`, PowerShell in `run_command`, WebView2, and the MME
audio path all assume Windows. The FastAPI core is portable; the shell around it
is not. Stated in the README rather than treated as a defect, but it is the main
barrier to anyone else running the project.

`tray.py` is the sharpest case: WinForms via pythonnet, with no fallback at all
on another platform — the app just runs without a tray. `presence.py` exists
partly so that stays contained; a port registers a different notifier there and
nothing else changes. See
[ADR-0007](adr/0007-tray-on-its-own-message-pump.md).

---

## Fixed

### ✅ `run_command` was guarded by a denylist, which answers the wrong question
*Was: High* · `backend/tools.py`, `backend/command_policy.py`, `frontend/chat.js`

Eight regexes looked for catastrophic one-liners, and everything else rode on
the confirmation click. A denylist over an arbitrary shell string asks "is this
one of the eight bad things" when the interesting failure was always the ninth,
and the bypasses were each a one-line edit: `-EncodedCommand` hides the payload
in base64, `iex $x` runs a string the scanner never sees, an alias or a backtick
breaks up the word the regex was looking for, `cmd /c` switches language
entirely. The real control was a human reading a shell string under a prompt
designed to be dismissed.

`backend/command_policy.py` replaces it with **default-deny**: only names in
`tools.cmdlet_allowlist` (28 read-only cmdlets) or `tools.command_allowlist`
(empty) start. It deliberately does not parse PowerShell — it finds the token in
command position of every segment and refuses anything it cannot resolve
statically, so the failure mode is a false refusal rather than a silent bypass.
Commands must be bare names (`C:\evil\git.exe` has stem `git`), every pipeline
segment is checked, an allowlisted external must resolve to a real program
rather than a `.bat`, and the destructive patterns are kept as a backstop that
runs *first* and applies even to allowlisted names. `allowed_roots` now reaches
`run_command` via the same `_check_path` the file tools use, and the
confirmation card shows what the command resolved to rather than only the string
the model produced. Reasoning in
[ADR-0009](adr/0009-allowlist-over-denylist-for-the-shell.md).

What remains accepted: the policy constrains *which program starts*, never what
that program then does — allowlisting an interpreter is allowlisting arbitrary
code, which is why `command_allowlist` ships empty. There is no process sandbox,
and the path check sees literal arguments only. [SECURITY.md](SECURITY.md) states
both plainly.

### ✅ The memory panel rendered empty on every launch
*Was: unreported* · `frontend/style.css`, `frontend/memory.js`

`#memory-panel { display: flex }` overrode the `hidden` attribute — whose entire
UA style is `display: none`, so any component rule setting a display silently
wins. The panel was therefore always on screen, while `refreshMemories()` began
with `if (memoryPanel.hidden) return` and so never filled it. Memory is one of
the four pillars and it looked broken: an empty panel, and a toggle button that
appeared to do nothing.

Found by running the UI against a seeded demo database, not by reading the code
— which is the point. Both halves were individually reasonable and only the
running app showed they disagreed.

*Fix:* `hidden` is the single source of truth for drawer state, enforced by
`[hidden] { display: none !important }`, and the drawers dispatch a
`drawer:open` event that the panel refreshes on.

---

### ✅ Markdown was barely rendered
*Was: unreported* · `frontend/markdown-lite.js`

The renderer handled fenced code blocks and nothing else, so every `**bold**`,
`*emphasis*`, `-` bullet, heading and inline `` `code` `` span in every reply
reached the screen as literal punctuation. It was the most visible quality
problem in the app and had never been written down.

*Fix:* a hand-written subset covering what a chat model actually emits, with
code spans and links held behind private-use placeholders so emphasis rules
cannot reach inside them, and `javascript:` hrefs neutered.

---

### ✅ `/api/chat`'s routing wiring was verified by live test only
*Was: #3, Low* · `backend/server.py`, `backend/tts.py`, `backend/stt.py`

`server.py` created its tables at module scope, so importing it from a test
would have written to the real `data/sentinel.db` — which the suite forbids.
The auto-resolve step and the small-tier answer-time fallback therefore had no
unit tests at all; they were exercised against a live demo server on a throwaway
data dir and nothing else.

The three `init_db()` calls now run in the lifespan handler, which is still
before the first request but late enough for a test to point `config.DB_PATH` at
a `tmp_path` first. `tests/test_server_routing.py` covers the wiring: nine tests
over what gets routed, what the frontend is told, and which failures are retried.

Making the app importable exposed two more import-time side effects, both fixed
the same way — by moving the work into the lifespan or the first call:

- `tts.py` opened the **output audio device at import**, so importing the app
  connected the speakers and started a PortAudio callback thread. The warm-up is
  now `tts.warm_up()`, called from the lifespan. Same startup behaviour for a
  real user, none of it for anything that merely imports the module.
- `stt.py` imported `faster_whisper` at module scope, putting ctranslate2 and
  onnxruntime — ~100 MB of inference stack — in the import graph of every
  consumer. The import moved inside `_get_model()`, next to the lazy
  construction that was already there for the same reason.

The pattern is the one [ADR-0007](adr/0007-tray-on-its-own-message-pump.md) and
the nvml fix below keep landing on: **import should define, startup should do.**
Every time that slipped, the cost showed up somewhere other than where the code
was written.

### ✅ CI had never passed, and the test step had never run
*Was: unreported* · `.github/workflows/ci.yml`, `pyproject.toml`

Every run of the workflow since it was added failed, for two reasons that both
came down to checking a Windows-only application on `ubuntu-latest`:

- `mypy` inferred the platform from the host, so on Linux it could not see
  `os.startfile` and reported two errors in `tools.py` — while the identical
  command passed on the dev machine. `[tool.mypy] platform = "win32"` now pins
  it to the platform the app actually runs on.
- `sounddevice` dlopens `libportaudio2` at import, which the runner image does
  not ship, so `stt`, `tts`, and `server` failed the import smoke test for a
  reason unrelated to the code. The job now installs it.

The mypy failure was the damaging one. The job's steps run under `bash -e`, so
it died before `pytest` and **the suite had never executed in CI at all** — the
"93 tests" this repo advertises were only ever run locally. `Tests` now carries
`if: always()`, so a lint or type failure can no longer hide whether the suite
passed.

The lesson generalizes past this repo: a red build nobody reads is worth less
than no build, because it also launders every claim made about it. Two entries
below assert that CI "gates" something. They are true now.

### ✅ `DB_PATH` was defined three times
*Was: Low* · `backend/config.py`, `memory_store.py`, `reminders.py`, `sessions_store.py`

`memory_store`, `reminders`, and `sessions_store` each computed the same path to
`data/sentinel.db`. They agreed, but a change to the data directory had to find
all three, and anything redirecting the database — the test fixtures, the demo
server used for screenshots — had to patch all three.

`backend/config.py` now owns the single `DB_PATH` (alongside `DATA_DIR`). The
three stores read it as `config.DB_PATH` at call time rather than importing the
value, so one `monkeypatch.setattr(config, "DB_PATH", ...)` redirects all of
them; `tests/conftest.py` does exactly that.

### ✅ `web_search` parse failures were indistinguishable from empty results
*Was: Low* · `backend/tools.py`

A DuckDuckGo markup change made the extraction regex return `[]`, and the tool
reported "No results." — a broken parser disguised as a genuine miss, invisible
to both the model and the user.

Zero parsed results from a 200 response with a real body and no empty-state
marker now returns "Search page could not be parsed - the result format may
have changed." A genuine empty-results page still reports "No results."

What remains accepted: results are still extracted with a regex over DDG's HTML.
A real fix means a search API or an HTML parser, and neither earns its
dependency here yet.

### ✅ `requirements.txt` was unpinned
*Was: Low* · `requirements.txt`

Nine dependencies with no version constraints, so a fresh
`pip install -r requirements.txt` resolved to whatever was current — one day a
breaking major.

Every entry now carries a lower bound and a major-version cap (e.g.
`fastapi>=0.139,<1.0`), floored at the versions in `requirements.lock`. The lock
still pins the known-good environment exactly, and `tests/test_packaging.py`
still fails if the two files drift apart.

### ✅ `run_command` was outside the path sandbox with no second control
*Was: Medium* · `backend/tools.py`, `backend/agent_loop.py`, `frontend/chat.js`

`run_command` executed arbitrary PowerShell with only `cwd=Path.home()`; the
confirmation click was the sole control, and the chat card truncated the
command at 80 characters — so a long or obfuscated command was effectively
approved unread.

Two changes landed. `check_command` refuses commands matching
`DESTRUCTIVE_PATTERNS` (drive-root/home recursive deletes, disk formatting,
registry deletion, shadow-copy destruction, Defender tampering,
download-and-execute, shutdown) *before* the confirmation prompt, so the user
is never asked to approve one; `run_command` re-checks as defense in depth. And
the confirmation card now renders the full arguments of any gated tool in a
scrollable monospace block.

What remained accepted at the time — that the denylist was a tripwire, not a
sandbox, and that `allowed_roots` still did not apply — was dealt with
separately; see the entry above.

### ✅ Hardware monitor crashed the server on non-NVIDIA machines
*Was: High* · `backend/hardware_monitor.py`

`pynvml.nvmlInit()` and `nvmlDeviceGetHandleByIndex(0)` ran at **module import
time** with no `try`/`except`, and `server.py` imports the module
unconditionally — so on any machine without an NVIDIA GPU, the entire
application failed to start. Not the HUD: the whole app.

Now wrapped; `_gpu_handle` is `None` on failure and `read_stats()` returns
`null` for the VRAM fields, which the frontend renders as "VRAM n/a" instead of
crashing the stats socket. The CI import-smoke job runs on GPU-less runners and
**gates the build**, so this cannot regress.

### ✅ Whisper model loaded at import time
*Was: Medium* · `backend/stt.py`

`WhisperModel("small.en")` was constructed at module scope, blocking startup for
seconds for every user — including those who never touch voice — and silently
downloading ~500 MB on a fresh machine. Now lazy-loaded behind `_get_model()` on
first transcription.

### ✅ Lint and format debt in `backend/`
*Was: Low (tracked)*

Ten ruff findings and eleven unformatted files were baselined per-module when
the linter was introduced. The backlog is cleared, the `per-file-ignores`
baseline is gone, and CI format-checks the **whole repo**.

One suppression survives deliberately: `SIM118` at `memory_store.py:82`. The
object is a `sqlite3.Row`, where iterating yields column *values*, not keys — the
suggested autofix would silently produce garbage. It carries an inline `noqa`
explaining why.

### ✅ Type-check debt in `backend/`
*Was: Low (tracked)*

Six mypy errors were silenced per-module. All are fixed and every override is
removed. The substantive one was `agent_loop` calling `stream_chat_raw`, which
existed on `OllamaProvider` but not on the `LLMProvider` protocol — a real
abstraction leak. `stream_chat_raw` is now part of the protocol, with its chunk
contract documented; see [ADR-0003](adr/0003-ollama-only-behind-a-provider-protocol.md).

### ✅ `requirements.lock` had a UTF-8 BOM
*Was: unreported* · found by `tests/test_packaging.py`

PowerShell 5.1's `Out-File -Encoding utf8` writes a byte-order mark, which made
the first line of the lockfile unparseable as a comment. Caught by the packaging
test on its first run.
