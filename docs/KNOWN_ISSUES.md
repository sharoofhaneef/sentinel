# Known issues

A deliberately honest register of defects and rough edges. Everything here was
found by reading the code, not by a user hitting it.

Ordered by severity. Each entry names the file, the impact, and a suggested fix.
Resolved entries move to [Fixed](#fixed) rather than disappearing, so the
register shows what was dealt with as well as what remains.

---

## 1. `run_command` is outside the path sandbox

**Severity: Medium** · `backend/tools.py`

`_check_path` constrains every path-taking tool to `allowed_roots`, but
`run_command` executes arbitrary PowerShell with only `cwd=Path.home()`. The
confirmation prompt is the sole control. Combined with `fetch_url` pulling
untrusted web text into context, a prompt-injection payload can *propose*
anything — it just needs a careless click to run.

Documented in [SECURITY.md](SECURITY.md) as an accepted limitation rather than
an oversight, but worth revisiting.

*Fix:* consider a denylist for obviously destructive patterns, and render the
command in a monospace diff-style block so it is actually read before approval.

---

## 2. `DB_PATH` is defined three times

**Severity: Low** · `memory_store.py`, `reminders.py`, `sessions_store.py`

Three modules independently compute the same path to `data/sentinel.db`. They
agree today. A future change to the data directory has to find all three — and
anything that redirects the database for testing has to patch all three, which
is a real papercut (see the demo-server pattern used for screenshots).

*Fix:* single definition in `backend/config.py` (which already computes
`DATA_DIR`), imported by the rest.

---

## 3. `web_search` parses HTML with a regex

**Severity: Low** · `backend/tools.py`

Results are extracted from DuckDuckGo's HTML endpoint with a regex over
`class="result__a"` and `class="result__snippet"`. This breaks whenever DDG
changes markup, and the failure is silent — `re.findall` returns `[]` and the
tool reports "No results", indistinguishable from a genuine miss.

*Fix:* at minimum, distinguish "zero matches parsed from a 200 response" from
"no results" so the failure is visible. A real fix means a search API or an HTML
parser.

---

## 4. Every DB helper opens its own connection

**Severity: Low** · `backend/memory_store.py` and siblings

Each function calls `_connect()` / `close()`. At single-user scale this is
free, and it sidesteps SQLite's thread-affinity rules — a reasonable trade. It
does mean no shared transaction can span two helpers, so `set_state` performs a
read and a write as separate connections with a race window between them.

*Fix:* not worth changing at current scale. Recorded so the reasoning is
explicit rather than accidental.

---

## 5. `requirements.txt` is unpinned

**Severity: Low** · `requirements.txt`

Nine dependencies, no version constraints. `requirements.lock` now pins the
known-good environment exactly, and `tests/test_packaging.py` fails if the two
drift apart — so reproducibility is covered. What remains is that a fresh
`pip install -r requirements.txt` still resolves to whatever is current, which
may one day be a breaking major.

*Fix:* add lower bounds and major-version caps, e.g. `fastapi>=0.115,<1.0`.

---

## 6. Windows-only

**Severity: Low (by design)** · `tts.py`, `run.bat`, `tools.py`

`piper.exe`, `os.startfile`, PowerShell in `run_command`, WebView2, and the MME
audio path all assume Windows. The FastAPI core is portable; the shell around it
is not. Stated in the README rather than treated as a defect, but it is the main
barrier to anyone else running the project.

---

## Fixed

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
