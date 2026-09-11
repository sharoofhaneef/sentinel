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
| `run_command` | PowerShell, allowlisted names only | Allowlist + destructive-pattern backstop + path check + confirmation |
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

**Command allowlist.** `command_policy.py` decides what `run_command` may
start, and it is **default-deny**: only names in `tools.cmdlet_allowlist` (28
read-only cmdlets) or `tools.command_allowlist` (empty by default) run.
Out of the box that is "PowerShell for looking at things" — it can list, read,
filter, and format, and it cannot start an external program at all.

It does **not** parse PowerShell, deliberately. The scanner understands quoting
and grouping only well enough to find the token in command position of every
segment, and it refuses outright anything it cannot resolve statically:
backtick escapes, script blocks, `$(...)`, unbalanced quotes, a command held in
a variable, `-EncodedCommand` and every prefix of it, `Invoke-Expression`,
`Add-Type`, `New-Object`, and `cmd /c`. **The failure mode is a false refusal,
never a silent bypass.** Four further rules matter:

- A command must be a **bare name**. `C:\evil\git.exe` has stem `git`, and a
  stem-matching allowlist would have run it.
- **Every segment is checked**, so a second command cannot hide behind a `|`.
- An allowlisted external must **resolve to a real program** — not found, or
  found as a `.bat`/`.ps1`/`.cmd`, is a refusal. A script is arbitrary code
  wearing a permitted name.
- The **destructive-pattern backstop runs first**, and applies even to
  allowlisted names, so widening the list to include `Remove-Item` cannot make
  `Remove-Item -Recurse -Force C:\` runnable.

Refusals happen *before* the confirmation prompt, so the user is never asked to
approve something that will not run. The reasoning is in
[ADR-0009](adr/0009-allowlist-over-denylist-for-the-shell.md); the reversal
lever is `tools.command_policy: "denylist_only"`.

**The confirmation card shows what the command resolved to.** Not just the
string the model produced, but the decision that allowed it — "Get-ChildItem
(PowerShell cmdlet)", or `git -> C:\...\git.exe`, plus the working
directory. It is rendered from the same `Decision` object the policy returned,
so the card and the policy cannot drift apart. Judging a program name is a much
smaller act than reading a shell string correctly.

**Server-owned system prompt.** `context.py:41` discards any `system` message
sent by the client, so a compromised or modified frontend cannot rewrite the
persona or the tool preamble.

**Output caps.** Tool results are capped at 3,000 characters and file reads at
2 MB, so a large file cannot flood the context window.

**Local binding.** Uvicorn listens on `127.0.0.1` only.

## Limitations — stated honestly

**The allowlist constrains which program starts, never what it then does.**
This is the significant one, and it does not go away by adding entries — it gets
worse. Allowlisting an interpreter is allowlisting arbitrary code: put `python`,
`node`, or `pwsh` in `tools.command_allowlist` and the policy is back to being a
confirmation click, because it can only vouch for the name of the binary, not
its argument. `command_allowlist` ships empty for exactly this reason. The
shipped cmdlets are all read-or-format for the same reason.

There is also **no process sandbox**. An allowed command runs as you, with your
token, at `cwd=Path.home()`, with the network available. `allowed_roots` is
checked against *literal* path arguments only — a path built from a variable, or
one the command derives itself, is not seen, and never could be by a policy that
refuses to parse the language.

*If you do not want any of this, set `tools.enabled: false`, or remove
`run_command` from the tool registry.*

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
folders is a meaningful reduction in blast radius — and it buys more than it used
to, since it is now also the boundary checked against path arguments to
`run_command`.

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
