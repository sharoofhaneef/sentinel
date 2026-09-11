# ADR-0009: An allowlist guards the shell, and the policy does not parse PowerShell

**Status:** Accepted · **Date:** 2026-09-06

## Context

`run_command` is the tool that makes Sentinel more than a chat window, and it is
also the only one whose reach is the whole machine. Until now it was guarded by
`DESTRUCTIVE_PATTERNS`: eight regexes looking for catastrophic one-liners, plus
the confirmation click.

A denylist over an arbitrary shell string answers the wrong question. It asks
"is this one of the eight bad things", when the interesting failure was always
the ninth. The bypasses are not exotic — `-EncodedCommand` hides the payload in
base64, `iex $x` runs a string the scanner never sees, an alias or a backtick
breaks up the word the regex was looking for, and `cmd /c` switches to a
language the patterns were not written against. Each is a one-line edit away
from any blocked command.

The confirmation gate was doing the real work, and it rests on the user reading
a shell string correctly under a prompt designed to be dismissed. That is a
weak place to put the only control, and [KNOWN_ISSUES](../KNOWN_ISSUES.md)
recorded it as accepted rather than solved.

The obvious fix — parse the command and understand it — is a trap. PowerShell's
real grammar includes aliases, the call operator, script blocks,
subexpressions, encoded commands, and `cmd` switching language entirely. A
half-correct parser is *worse* than none, because it produces confident wrong
answers about which program is about to start.

## Decision

**Default-deny.** `backend/command_policy.py` decides what may run, and only
names in `tools.cmdlet_allowlist` (28 read-only cmdlets) or
`tools.command_allowlist` (empty) start. The shipped configuration is
"PowerShell for looking at things": it can list, read, filter, and format, and
it cannot start an external program at all.

**Do not parse PowerShell.** The scanner understands quoting and grouping only
well enough to find the token in *command position* of every segment, and it
**refuses outright anything it cannot resolve statically** — backtick escapes,
script blocks, subexpressions, unbalanced quotes, a command held in a variable.
The failure mode is therefore a false refusal, never a silent bypass. That is
the entire value proposition, and it is bought with real capability: `Where-Object
{ $_.Length -gt 100 }` no longer runs and has to be written in parameter form.

Four rules make the rest hold:

- **A command must be a bare name.** `C:\evil\git.exe` has stem `git` and would
  pass a stem-matching allowlist. Paths, method calls, and anything with a
  sigil are refused on shape.
- **The denylist runs first, and applies to allowlisted names.** It is kept as a
  backstop, not the primary control. `Remove-Item` is a plausible entry in a
  widened list, and `Remove-Item -Recurse -Force C:\` must stay refused either
  way.
- **Every segment is checked.** A separator puts the next token back in command
  position, so `Get-ChildItem | Invoke-Foo` is refused on the second stage.
- **An allowlisted external must resolve to a real program.** Not found, or
  found as a `.bat`/`.ps1`/`.cmd`, is a refusal: a script is arbitrary code
  wearing a permitted name.

**The honest limit, stated in the module and in [SECURITY.md](../SECURITY.md):**
this constrains *which program starts*, never what that program then does.
Allowlisting an interpreter is allowlisting arbitrary code. That is why
`command_allowlist` ships empty rather than with a convenient `git` and
`python` in it — widening it should be a decision someone made, not a default
they inherited.

The policy is **pure**. It spawns nothing and touches the filesystem only
through an injected path checker, so the whole thing is testable in CI on a
machine with no PowerShell. That checker is `tools._check_path`, which is what
finally makes `allowed_roots` mean something for `run_command`.

## Consequences

**Good.** The obvious bypasses are closed by construction rather than by another
regex: encoded commands, `iex`, `cmd /c`, `Add-Type`, path-shaped commands, and
script blocks are all refusals with named reasons. The confirmation card now
shows what the string *resolved to* — "Get-ChildItem (PowerShell cmdlet)", or
`git -> C:\...\git.exe` — read off the same `Decision` that allowed it, so the
card and the policy cannot drift. The user judges a program name instead of
parsing a shell string. `allowed_roots` reaches `run_command` for the first
time.

**Bad.** Capability drops sharply, and the losses are ordinary things: script
blocks, `git`, `python`, and any command built from a variable. Some refusals
will be false, and each one is a small tax on a real task. The allowlist is a
maintenance surface, and the alias table is Windows PowerShell 5.1's — a port to
`pwsh` 7 must revisit it, where `curl` and `wget` are no longer aliases.

## Reversal condition

`tools.command_policy: "denylist_only"` restores the previous behavior in one
setting, with the destructive patterns still applied and a note on the
confirmation card saying containment is off. It is named for the design it
selects rather than spelled `false`, because "off" would describe one of two
designs as the absence of the other.

If false refusals become the common case rather than the exception, the answer
is to widen `cmdlet_allowlist` — not to flip the lever. Reach for
`denylist_only` when you have decided the confirmation click is the control you
want, and know that you decided it.
