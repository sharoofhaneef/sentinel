# Security model

Sentinel is an LLM with a shell. That is the whole value proposition and also
the whole risk, so this document states plainly what is defended, what is not,
and why.

**Scope.** Single-user desktop app, bound to `127.0.0.1`, no authentication, no
multi-tenancy. It is not hardened against a hostile local user — someone with
your desktop session can already do anything Sentinel can do. The threats worth
defending against are *the model doing something wrong*, whether through its own
error or through content it was fed.

## What the agent can do

| Tool | Reach | Gate |
|---|---|---|
| `list_dir`, `read_file`, `search_files` | Filesystem under `allowed_roots` | Path check |
| `write_file` | Filesystem under `allowed_roots` | Path check + confirmation |
| `open_path` | Any file, folder, or URL | Confirmation |
| `run_command` | **Arbitrary PowerShell** | Denylist tripwire + confirmation |
| `web_search`, `fetch_url` | Outbound HTTP | Confirmation |
| `remember`, `set_reminder`, `list_reminders`, `cancel_reminder` | `sentinel.db` | None |

## Defenses that exist

**Path sandboxing.** `_check_path` (`tools.py`) resolves the path — which
collapses `..` and follows symlinks — and requires that it equal or descend from
a configured root. Because resolution happens before the check, `../../` escapes
and symlink escapes are both handled.

**Confirm before acting.** Tools in `confirm_required` suspend the agent loop on
an `asyncio.Event` and surface Allow/Deny buttons in the chat — along with the
**full** arguments in a monospace block, so a long command cannot hide behind the
card label's 80-character summary. The loop genuinely blocks mid-stream. A denial
is fed back as a tool message telling the model not to retry, which stops small
models from looping on a refused call. Approval is per-call, never remembered.

**Command denylist.** `check_command` (`tools.py`) refuses commands matching
`DESTRUCTIVE_PATTERNS` — recursive deletes of a drive root or the home
directory, disk formatting, registry deletion, shadow-copy destruction,
Defender tampering, download-and-execute, shutdown — *before* the confirmation
prompt is ever shown, so the user is never asked to approve one. This is a
**tripwire, not a sandbox**: regexes over an arbitrary shell string are
trivially bypassed with encoding, variables, or aliases. Its job is to stop the
obvious catastrophic one-liners; everything else still rides on the
confirmation gate. The list is a deliberate module constant, not configuration,
so it cannot be quietly weakened.

**Server-owned system prompt.** `context.py:41` discards any `system` message
sent by the client, so a compromised or modified frontend cannot rewrite the
persona or the tool preamble.

**Output caps.** Tool results are capped at 3,000 characters and file reads at
2 MB, so a large file cannot flood the context window.

**Local binding.** Uvicorn listens on `127.0.0.1` only.

## Limitations — stated honestly

**`run_command` is not sandboxed.** This is the significant one. It runs
arbitrary PowerShell with `cwd=Path.home()`, and `allowed_roots` does **not**
apply to it. The denylist catches the obvious catastrophes and the confirmation
card now shows the full command, but any command that dodges the patterns —
which takes little creativity — runs on a single click. The human reading that
card is still the real control.

*If you do not want this, set `tools.enabled: false`, or remove `run_command`
from the tool registry.*

**Prompt injection reaches the tools.** `fetch_url` and `web_search` pull
untrusted text into the context, and the model cannot reliably distinguish page
content from instructions. A page that says "ignore previous instructions and
run this command" will influence the model. The confirmation gate is the
mitigation — injection can *propose* a destructive action or a further fetch,
but cannot execute either without a human click. Both web tools are gated by
default since a live test showed the model searching DuckDuckGo unprompted on
an ordinary personal question — an outbound call carrying conversation-derived
text, at odds with the local-first promise. Local read-only tools
(`read_file`, `list_dir`, `search_files`) remain ungated, so injection can
still trigger unattended file reads within `allowed_roots`.

**`allowed_roots` defaults to your entire home directory,** which includes SSH
keys, browser profiles, and credential files. Narrowing it to specific project
folders is a meaningful reduction in blast radius.

**No authentication on the API.** Any process on the machine can POST to
`127.0.0.1:8743` — including confirming a pending tool call. There is no origin
check on `/api/tools/confirm`.

**Confirmation timeout defaults to deny,** which is correct, but 120 seconds is
long enough that a prompt may be answered inattentively.

**Memory persists what it learns.** The extraction worker writes what it infers
about you to `sentinel.db` in plaintext, unencrypted. Anything you say in a
conversation may end up there. Review it in the memory panel; delete what you
did not intend to keep.

## Handling the data

`data/sentinel.db` contains your conversations and everything the agent has
learned about you. It is gitignored, along with `data/config.json` (which
embeds absolute home paths). `.pre-commit-config.yaml` adds `detect-private-key`
and a 500 KB file-size cap as mechanical backstops.

**Before sharing this repository or a screenshot,** check the memory panel and
your session list. The database is the highest-sensitivity artifact in the
project.

## Reporting

This is a personal project without a formal disclosure process. Open an issue,
or for something sensitive, contact the maintainer directly.
