# Known issues

A deliberately honest register of defects and rough edges. Everything here was
found by reading the code, not by a user hitting it. Nothing listed is a
blocker for the app on its development machine — but several are blockers for
anyone *else* running it, which is exactly why they are written down.

Ordered by severity. Each entry names the file, the impact, and a suggested fix.

---

## 1. Hardware monitor fails at import on non-NVIDIA machines

**Severity: High** · `backend/hardware_monitor.py:12-13`

```python
pynvml.nvmlInit()
_gpu_handle = pynvml.nvmlDeviceGetHandleByIndex(0)
```

These run at **module import time** with no `try`/`except`. `server.py:11`
imports `hardware_monitor` unconditionally, so on any machine without an NVIDIA
GPU and driver, `nvmlInit()` raises and **the entire server fails to start** —
not the HUD, the whole application.

This also blocks CI: GitHub Actions runners have no GPU, so an import smoke test
fails until this is fixed. The CI workflow currently marks that job
`continue-on-error` for exactly this reason.

*Fix:* wrap both calls in `try`/`except`, set `_gpu_handle = None` on failure,
and have `read_stats()` omit or zero the GPU fields when it is `None`. The HUD
should degrade to CPU/RAM only, not take the app down with it.

---

## 2. Whisper model loads at import time

**Severity: Medium** · `backend/stt.py`

`WhisperModel("small.en")` is constructed at module scope, so importing
`backend.server` blocks for seconds while ~500 MB of weights load — even for a
user who never touches voice input. On first run it also downloads the model
with no progress indication, which reads as a hang.

*Fix:* lazy-load behind a module-level `_model` global populated on first use in
the `/api/stt/stop` handler.

---

## 3. `requirements.txt` is fully unpinned

**Severity: Medium** · `requirements.txt`

Nine dependencies, zero version constraints. FastAPI, pydantic, and numpy have
all shipped breaking majors historically; a fresh `pip install` months from now
may produce an environment that does not run, with no way to tell what changed.

`requirements.lock` (a `pip freeze` of the known-good environment) is committed
as an interim reproducibility guarantee, but the loose file is what the README
tells people to install.

*Fix:* add lower bounds and major-version caps, e.g. `fastapi>=0.115,<1.0`.

---

## 4. `run_command` is outside the path sandbox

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

## 5. `DB_PATH` is defined three times

**Severity: Low** · `memory_store.py:15`, `reminders.py`, `sessions_store.py`

Three modules independently compute the same path to `data/sentinel.db`. They
agree today. A future change to the data directory has to find all three.

*Fix:* single definition in `backend/config.py` (which already computes
`DATA_DIR`), imported by the rest.

---

## 6. `web_search` parses HTML with a regex

**Severity: Low** · `backend/tools.py:181-184`

Results are extracted from DuckDuckGo's HTML endpoint with a regex over
`class="result__a"` and `class="result__snippet"`. This breaks whenever DDG
changes markup, and the failure is silent — `re.findall` returns `[]` and the
tool reports "No results", indistinguishable from a genuine miss.

*Fix:* at minimum, distinguish "zero matches parsed from a 200 response" from
"no results" so the failure is visible. A real fix means a search API or an HTML
parser.

---

## 7. Every DB helper opens its own connection

**Severity: Low** · `backend/memory_store.py` and siblings

Each function calls `_connect()` / `close()`. At single-user scale this is
free, and it sidesteps SQLite's thread-affinity rules — a reasonable trade. It
does mean no shared transaction can span two helpers, so `set_state` performs a
read and a write as separate connections with a race window between them.

*Fix:* not worth changing at current scale. Recorded so the reasoning is
explicit rather than accidental.

---

## 8. Windows-only

**Severity: Low (by design)** · `tts.py:15`, `run.bat`, `tools.py`

`piper.exe`, `os.startfile`, PowerShell in `run_command`, WebView2, and the MME
audio path all assume Windows. The FastAPI core is portable; the shell around it
is not. Stated in the README rather than treated as a defect, but it is the main
barrier to anyone else running the project.

---

## 9. Lint and format debt in `backend/`

**Severity: Low (tracked)** · `pyproject.toml` `[tool.ruff.lint.per-file-ignores]`

Ruff was added after the backend was written, and it found 10 findings across
six modules — all stylistic modernization (`datetime.UTC` over
`datetime.timezone.utc`, `TimeoutError` over `asyncio.TimeoutError`, import
sorting, `raise ... from err`). The formatter would additionally reformat 11
files.

None are bugs, and fixing them would have meant rewriting working modules in the
same commit that introduced the linter — burying the tooling change in unrelated
churn, while colliding with in-flight feature work. They are baselined per-module
instead, so **new code is held to the full ruleset** while the backlog stays
visible.

One is a probable false positive: `SIM118` on `memory_store.py:79` suggests
`key in dict` instead of `key in row.keys()`, but the object is a `sqlite3.Row`,
where `in` does not test keys. Do not apply that autofix blindly.

*Fix:* when no feature work is in flight, run `ruff check --fix .` then
`ruff format .`, drop the `per-file-ignores` block, and widen the CI format step
from `tests scripts` to `.`. Review the `SIM118` change by hand.

---

## 10. Type-check debt in `backend/`

**Severity: Low (tracked)** · `pyproject.toml` `[[tool.mypy.overrides]]`

Mypy reports 6 errors, silenced per module. One is genuinely interesting rather
than cosmetic:

```
backend/agent_loop.py:66: "LLMProvider" has no attribute "stream_chat_raw"
```

`agent_loop` calls `stream_chat_raw`, which exists on `OllamaProvider` but is
**not** part of the `LLMProvider` protocol, because it exposes Ollama's raw
chunk shape. Mypy is correct: the abstraction leaks. This is the real cost of
[ADR-0003](adr/0003-ollama-only-behind-a-provider-protocol.md) and is documented
there — a second provider will have to either implement that method or force the
tool loop to be rewritten against a normalized chunk type.

The rest are narrower: an unpopulated `Queue | None` in `memory_worker`, a
`tuple[()]` narrowing in `context.py:26`, and dynamic dispatch through
`tools.REGISTRY`.

*Fix:* address them module by module, removing each override as its module goes
clean. The `agent_loop` one should be resolved by promoting a normalized chunk
type into the protocol, not by widening the ignore.

---

## Fixed

*(Nothing yet — entries move here with the commit that resolved them.)*
