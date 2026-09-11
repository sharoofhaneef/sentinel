# Configuration

Configuration lives in `data/config.json`, which is created from the defaults in
`backend/config.py` on first run. The file is **deep-merged over the defaults**
at startup, so it only needs to contain the keys you want to change — a missing
key is not a missing value.

Config is cached in-process after first read. Changes made by editing the file
require a restart; changes made through `PUT /api/config` or the settings panel
take effect immediately.

`data/config.example.json` is the committed reference copy. `data/config.json`
itself is gitignored, because `tools.allowed_roots` contains your home path.

## Top level

| Key | Default | Notes |
|---|---|---|
| `agent_name` | `"Sentinel"` | Substituted into `persona` wherever `{agent_name}` appears. A placeholder by design — the agent's identity is yours to set. |
| `persona` | see below | The system prompt's first block. The current local time is appended automatically on every turn. |
| `provider` | `"ollama"` | Only `ollama` is implemented; anything else raises. See [ADR-0003](adr/0003-ollama-only-behind-a-provider-protocol.md). |
| `ollama_url` | `"http://127.0.0.1:11434"` | Change only if Ollama runs on another host or port. |

## `models`

| Key | Default | Notes |
|---|---|---|
| `chat_default` | `"qwen2.5-coder:7b"` | The conversational model. On 4 GB VRAM a 7B at Q4 is the ceiling and already splits ~60/40 to CPU. |
| `utility` | `"qwen2.5-coder:7b"` | Used for memory extraction and summarization. **Intentionally the same as `chat_default`** so no model swap occurs. If extraction quality is poor, `qwen2.5:3b-instruct` is the known fallback — it follows JSON schemas more reliably than a coder-tuned model, at the cost of a swap on every extraction. |
| `router` | `"qwen2.5:1.5b-instruct"` | The classifier behind "Auto", and the model that answers `small` turns. Always runs with `num_gpu: 0` (~1 GB of system RAM, no VRAM). Unused until `routing.enabled` is `true`. |
| `embedding` | `"nomic-embed-text"` | 768 dimensions. **Changing this invalidates every stored embedding** — existing memories keep their old vectors and will compare nonsensically against new ones. Delete and re-extract if you change it. |

Once the router model is pulled, setting `utility` to it is the recommended
follow-up: memory extraction and LLM-phrased reminders then run on the CPU and
stop competing for the GPU at all. It is not the default because it would
silently break extraction for anyone who has not pulled that model.

## `memory`

| Key | Default | Safe range | Notes |
|---|---|---|---|
| `enabled` | `true` | | Disables recall and extraction entirely. |
| `recall_top_k` | `4` | 2–8 | How many `fact`/`episode` memories to inject. Every one costs context tokens; above ~8 you are trading conversation history for recall. |
| `recall_min_similarity` | `0.35` | 0.25–0.5 | Floor for injection. Too low and irrelevant memories leak into the prompt and confuse the model; too high and nothing is ever recalled. Tuned against `nomic-embed-text` and not transferable to another embedding model. |
| `dedupe_similarity` | `0.90` | 0.85–0.95 | Above this, a new candidate updates the existing memory instead of inserting. Lower it if you see near-duplicates accumulating; raise it if distinct facts are being collapsed. |
| `summary_min_new_messages` | `6` | 4–12 | Messages that must accumulate before the rolling episode summary is regenerated. Each regeneration is an LLM call. |
| `backfill_existing_sessions` | `true` | | Extracts memories from pre-existing sessions on startup. Slow on CPU embeddings; set `false` if startup is sluggish. |

## `context`

| Key | Default | Safe range | Notes |
|---|---|---|---|
| `num_ctx` | `4096` | 2048–8192 | Ollama's context window. **The most VRAM-sensitive setting here** — KV cache grows with it, and on 4 GB, raising this pushes more layers to CPU and slows every token. 4096 is the tested ceiling on an RTX 3050. |
| `input_budget_tokens` | `2800` | < `num_ctx` − 1000 | Cap on system prompt plus history. The gap to `num_ctx` is headroom for the response and for tool results. |
| `min_recent_messages` | `4` | 2–8 | Floor of recent messages kept even if they blow the budget, so the model always sees the immediate exchange. |

Token counts are estimated as `len(text) // 4` (`context.py:7`) — crude, which is
why the budget sits well below `num_ctx`.

## `tools`

| Key | Default | Notes |
|---|---|---|
| `enabled` | `true` | Off means plain chat with no tool definitions sent. |
| `allowed_roots` | `[<your home dir>]` | Filesystem sandbox for path-taking tools. Also checked against literal path arguments to `run_command`, best-effort — see [SECURITY.md](SECURITY.md). |
| `confirm_required` | `["write_file", "open_path", "run_command", "web_search", "fetch_url"]` | Tools that block for explicit approval. The web tools are included because they send conversation-derived text off the machine. Removing an entry makes that tool run unattended; think carefully before shortening this list. |
| `session_approvable` | `["web_search", "fetch_url"]` | Tools that can be approved for a whole conversation in one click, instead of once per call. The confirmation card offers "Allow for this chat" only for these, and the server ignores a session scope for anything else. Grants live in memory and die with the process. |
| `max_iterations` | `6` | Tool calls per reply before the loop stops. Guards against a small model looping on a failing call. |
| `command_timeout_sec` | `30` | Kill threshold for `run_command`. |
| `confirm_timeout_sec` | `120` | How long a confirmation prompt waits before being treated as a denial. |
| `command_policy` | `"allowlist"` | How `run_command` is guarded. `"allowlist"` runs only the names below; `"denylist_only"` restores the old behavior, where anything not matching a destructive pattern runs. The destructive patterns apply under both. See [ADR-0009](adr/0009-allowlist-over-denylist-for-the-shell.md). |
| `cmdlet_allowlist` | 28 read-only cmdlets | PowerShell cmdlets `run_command` may start. Aliases resolve first, so `Get-ChildItem` covers `ls`, `dir`, and `gci`. Every default entry reads or formats; none write, delete, start a process, or open a socket. |
| `command_allowlist` | `[]` | External programs `run_command` may start. Empty on purpose — adding an interpreter (`python`, `node`, `pwsh`) allows arbitrary code, which is the one thing the allowlist exists to prevent. |

## `routing`

Only consulted when the model dropdown is set to **Auto (routed)**; an explicit
model pick bypasses routing entirely. See
[ADR-0006](adr/0006-cpu-resident-router.md).

| Key | Default | Safe range | Notes |
|---|---|---|---|
| `enabled` | `false` | | Opt-in. While `false`, "Auto" resolves straight to `models.chat_default` and no router call is ever made — so leaving it off costs nothing if you have not pulled `models.router`. |
| `router_timeout_sec` | `4` | 2–10 | How long the router gets before the turn falls up to the 7B. The router runs on the CPU, so this is generous by design; lowering it below ~2 s starts timing out legitimate classifications on a busy machine. |

Every router failure — timeout, missing model, malformed JSON — routes to
`chat_default`. Routing can cost latency; it can never cost answer quality.

## `tts`

Spoken replies, synthesized by piper on the CPU and played through PortAudio.

| Key | Default | Notes |
|---|---|---|
| `gain` | `1.6` | Playback boost for spoken replies. Piper's own level (`1.0`) is correct but quiet on laptop speakers: it measures −16.7 dBFS RMS with peaks already at full scale, so there is **no headroom for plain multiplication** — a naive ×1.5 hard-clipped 655 samples in a 6-second utterance. The gain therefore runs through a soft-knee limiter (`tanh` above 0.7 of full scale), which asymptotes to 1.0 and so cannot overshoot at any setting. At `1.6` that lifts speech by +3.8 dB with ~2% of samples touched and nothing clipped. Values up to `~2.0` stay clean; past `2.5` the compression starts to be audible on sustained vowels. `1.0` disables the processing entirely. |

## `heartbeat`

| Key | Default | Notes |
|---|---|---|
| `enabled` | `true` | Disables all proactive behavior. |
| `tick_seconds` | `20` | Reminder polling interval. Lower means tighter delivery and more wakeups; the tick itself is cheap (no LLM call unless something is due). |
| `daily_greeting` | `true` | One unprompted greeting per day on first interaction. |
| `reminder_style` | `"llm"` | `"llm"` phrases reminders through the model; any other value delivers the raw text. `"llm"` costs a generation per reminder. |

## `wake_word`

Windows-adjacent but portable in principle; needs `python scripts/fetch_assets.py`
to have installed the three ONNX models into `data/models/wakeword/`.

**Off by default on purpose.** This is the only feature that holds the
microphone open indefinitely, and that should be a decision someone made rather
than something that happened to them on first launch. Nothing is transcribed
until the phrase fires — see [ADR-0008](adr/0008-always-on-wake-word.md).

| Key | Default | Notes |
|---|---|---|
| `enabled` | `false` | Set `true` to listen. The microphone is held open whenever the app runs; the detector costs ~1.6% of one CPU core. |
| `model` | `"hey_jarvis_v0.1.onnx"` | The phrase-specific classifier in `data/models/wakeword/`. `alexa_v0.1.onnx` is also installed. Only this last stage knows the phrase — the mel and embedding stages are shared — so changing it costs nothing at runtime. A custom phrase means training a classifier and dropping it here. |
| `threshold` | `0.8` | Score required to fire, 0–1. **Measured, not guessed:** across four spoken phrasings the true phrase scored 0.987–0.999, while the near-homophone "Hey Travis" scored 0.604. The obvious 0.5 would let that through; 0.8 sits in the gap. Lower it if it misses you, raise it if it fires on conversation. |
| `refractory_sec` | `3.0` | Minimum gap between triggers, so one utterance cannot fire twice as it slides through the detection window. |
| `silence_sec` | `1.0` | How much quiet ends the recording. |
| `silence_rms` | `0.01` | Level below which a frame counts as quiet. Raise it in a noisy room; too high and it never detects the end of speech. |
| `min_utterance_sec` | `1.0` | Recording floor, so the pause between the wake phrase and the request itself is not mistaken for the end. |
| `max_utterance_sec` | `15.0` | Hard cap on one capture. |

Durations count audio consumed rather than wall-clock time, so a busy machine
cannot truncate your sentence.

## `tray`

Windows only. Everything here degrades to a no-op elsewhere, or on any machine
where the WinForms tray icon fails to appear.

| Key | Default | Notes |
|---|---|---|
| `enabled` | `true` | The tray icon, and with it the ability to keep running without a window. `false` restores the pre-tray behavior: closing the window quits the app. |
| `minimize_to_tray` | `true` | Sends the window's close button to hide instead of quit. `false` keeps the icon and its notifications but lets close quit; quit is then also available from the tray menu. Ignored when `enabled` is `false`. |
| `notifications` | `true` | Whether proactive messages raise a Windows notification while the window is hidden or minimized. They are never raised while the window is on screen — the message is already visible in the chat. |
| `notification_seconds` | `10` | Requested notification lifetime. Windows 10/11 render these as toasts and apply their own timing, so treat this as a hint rather than a guarantee. |

## Tuning for different hardware

| Situation | Change |
|---|---|
| 8–12 GB VRAM | `num_ctx` → 8192, `input_budget_tokens` → 6000 |
| 12 GB+ VRAM | Also drop `num_gpu: 0` in `providers.py:96` and set `models.utility` to a dedicated small model |
| Extraction saving junk | `models.utility` → `qwen2.5:3b-instruct` |
| Recall feels random | Raise `recall_min_similarity` toward 0.45 |
| Nothing is ever recalled | Lower it toward 0.30, and confirm `nomic-embed-text` is actually pulled (the memory panel shows an embedding-ready flag) |
