"""Decides whether a shell command may run, before anything is spawned.

`run_command` used to be guarded by `DESTRUCTIVE_PATTERNS` alone - eight regexes
looking for catastrophic one-liners. That is a denylist, and a denylist over an
arbitrary shell string answers the wrong question: it asks "is this one of the
eight bad things", when the interesting failure was always the ninth. This module
flips the default so that only what is permitted runs.

The design decision that makes it tractable: **do not parse PowerShell.** Its real
grammar (aliases, the call operator, script blocks, subexpressions, encoded
commands, `cmd /c` switching language entirely) defeats any regex, and a
half-correct parser is worse than none because it produces confident wrong
answers. So the scanner here is deliberately conservative: it understands quoting
and grouping well enough to find the token in *command position* of every segment,
and it refuses outright anything it cannot resolve statically.

That means the failure mode is a false refusal rather than a silent bypass, which
is the entire value proposition of this module - and the honest limit of it. It
constrains which program starts, never what that program then does: allowlisting
an interpreter is allowlisting arbitrary code.

Pure by construction. Nothing here spawns a process or touches the filesystem
except through the injected path checker, so the whole policy is testable in CI
on a machine with no PowerShell.
"""

import re
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from backend import config

# A tripwire, not a sandbox: regexes over an arbitrary shell string are easy to
# dodge (encoded commands, variables, aliases), so this list stays short and
# high-confidence. The goal is to refuse the obvious catastrophic one-liners
# outright instead of betting that the user reads every confirmation card
# carefully. Everything not matched here still goes through confirm-before-act.
#
# It is kept as a *backstop* now rather than the primary control, and it runs
# BEFORE the allowlist so that it still applies to allowlisted names - see
# `evaluate`. `Remove-Item` is a plausible entry in a widened `cmdlet_allowlist`,
# and `Remove-Item -Recurse -Force C:\` must stay refused either way.
DESTRUCTIVE_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        # Recursive/forced delete aimed at a drive root, $HOME, or ~ itself.
        # Relative-path deletes stay allowed - the confirmation covers those.
        re.compile(
            r"(?i)\b(remove-item|rm|rmdir|del|rd)\b(?=.*(-recurse|-force|/s\b))"
            r".*[\s'\"]([a-z]:[\\/]?|\$env:userprofile[\\/]?|\$home[\\/]?|~[\\/]?)($|[\s'\"])"
        ),
        "recursively deletes a drive root or the entire home directory",
    ),
    (
        # Disk-level destruction is never something Sentinel should run.
        re.compile(r"(?i)\b(format-volume|clear-disk|initialize-disk|diskpart)\b|\bformat\s+[a-z]:"),
        "formats or wipes a disk",
    ),
    (
        re.compile(r"(?i)\breg(\.exe)?\s+delete\b|\b(remove-item|del|rd|rm)\b.*\bhk(lm|cu)\b:?"),
        "deletes registry keys",
    ),
    (
        # The classic ransomware move; no legitimate reason for an assistant to do it.
        re.compile(r"(?i)\bvssadmin\b.*\bdelete\b|\bwbadmin\b.*\bdelete\b"),
        "deletes backups or volume shadow copies",
    ),
    (
        re.compile(r"(?i)\bcipher\b.*\s/w"),
        "irreversibly wipes free disk space",
    ),
    (
        re.compile(r"(?i)\bset-mppreference\b.*-disable"),
        "turns off Windows Defender protections",
    ),
    (
        # Fetch-then-execute in either order: iex (irm ...) or ... | iex.
        re.compile(
            r"(?i)\b(iex|invoke-expression)\b.*\b(downloadstring|downloadfile|irm|iwr"
            r"|invoke-restmethod|invoke-webrequest)\b"
            r"|\b(downloadstring|irm|iwr|invoke-restmethod|invoke-webrequest)\b"
            r".*\|\s*(iex|invoke-expression)\b"
        ),
        "downloads code from the web and executes it",
    ),
    (
        # Also kills the session Sentinel itself is running in.
        re.compile(r"(?i)\b(stop-computer|restart-computer|shutdown(\.exe)?)\b"),
        "shuts down or restarts the machine",
    ),
)

# Alias -> canonical cmdlet, so the allowlist reasons about one name per command
# rather than the six spellings PowerShell accepts for it. This is the Windows
# PowerShell 5.1 table, which is what `powershell.exe` is; `curl`/`wget` are
# aliases there and are NOT in pwsh 7, so anyone porting to pwsh must revisit it.
POWERSHELL_ALIASES: dict[str, str] = {
    "ls": "Get-ChildItem",
    "dir": "Get-ChildItem",
    "gci": "Get-ChildItem",
    "gc": "Get-Content",
    "cat": "Get-Content",
    "type": "Get-Content",
    "gi": "Get-Item",
    "gp": "Get-ItemProperty",
    "gl": "Get-Location",
    "pwd": "Get-Location",
    "gps": "Get-Process",
    "ps": "Get-Process",
    "gcm": "Get-Command",
    "gm": "Get-Member",
    "select": "Select-Object",
    "where": "Where-Object",
    "sort": "Sort-Object",
    "measure": "Measure-Object",
    "sls": "Select-String",
    "ft": "Format-Table",
    "fl": "Format-List",
    "echo": "Write-Output",
    "write": "Write-Output",
    "cd": "Set-Location",
    "sl": "Set-Location",
    "cp": "Copy-Item",
    "copy": "Copy-Item",
    "mv": "Move-Item",
    "move": "Move-Item",
    "rm": "Remove-Item",
    "ri": "Remove-Item",
    "del": "Remove-Item",
    "erase": "Remove-Item",
    "rd": "Remove-Item",
    "rmdir": "Remove-Item",
    "ni": "New-Item",
    "md": "New-Item",
    "mkdir": "New-Item",
    "sc": "Set-Content",
    "ac": "Add-Content",
    "iex": "Invoke-Expression",
    "irm": "Invoke-RestMethod",
    "iwr": "Invoke-WebRequest",
    "curl": "Invoke-WebRequest",
    "wget": "Invoke-WebRequest",
    "saps": "Start-Process",
    "start": "Start-Process",
    "spps": "Stop-Process",
    "kill": "Stop-Process",
    "cls": "Clear-Host",
    "clear": "Clear-Host",
    "man": "Get-Help",
    "help": "Get-Help",
}

# A bare command name: letters, then letters/digits/dash/underscore/dot. Anything
# with a path separator, a sigil, a bracket or a quote is not a name we will try
# to resolve - see `_REFUSALS["command_shape"]`.
_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_.\-]*$")

# Executable suffixes that are really "run this script with whatever interpreter
# is registered", i.e. an arbitrary program wearing a permitted name.
_SCRIPT_SUFFIXES = frozenset({".bat", ".cmd", ".ps1", ".vbs", ".js", ".wsf", ".msi"})


@dataclass(frozen=True)
class ResolvedCommand:
    """One command-position token, and what it turned out to be."""

    token: str
    name: str
    kind: str  # "cmdlet" | "executable"
    path: Path | None
    permitted_by: str  # which config list allowed it


@dataclass(frozen=True)
class Segment:
    """One pipeline/statement segment. `tokens[0]` is in command position."""

    tokens: tuple[str, ...]

    @property
    def command(self) -> str:
        return self.tokens[0] if self.tokens else ""

    @property
    def args(self) -> tuple[str, ...]:
        return self.tokens[1:]


@dataclass(frozen=True)
class Decision:
    allowed: bool
    reason: str | None = None
    refused_by: str | None = None
    commands: tuple[ResolvedCommand, ...] = ()
    cwd: Path | None = None
    sandbox: str = "none"
    # Caveats the card must show even on an allow - currently only "the allowlist
    # is switched off". An allow carrying notes is not a clean allow.
    notes: tuple[str, ...] = ()

    def to_event(self) -> dict:
        """The shape the confirmation card renders.

        Owned here so the card and the policy can never drift apart: whatever the
        card claims about containment is read off the same object that decided it.
        """
        return {
            "commands": [
                {
                    "name": c.name,
                    "kind": c.kind,
                    "path": str(c.path) if c.path else None,
                    "permitted_by": c.permitted_by,
                }
                for c in self.commands
            ],
            "cwd": str(self.cwd) if self.cwd else None,
            "sandbox": self.sandbox,
            "notes": list(self.notes),
        }


# --- scanning ----------------------------------------------------------------


def _tokenize(command: str) -> tuple[list[Segment], tuple[str, str] | None]:
    """Split into segments of tokens. Returns (segments, refusal) - never raises.

    Refusal is `(refused_by, reason)`. A parse failure is always a refusal and
    never a pass: if this function cannot make sense of the string, nothing
    downstream is entitled to guess.
    """
    segments: list[Segment] = []
    tokens: list[str] = []
    current = ""
    has_current = False  # distinguishes an empty quoted token from no token
    depth = 0
    i = 0
    n = len(command)

    def end_token() -> None:
        nonlocal current, has_current
        if has_current:
            tokens.append(current)
            current = ""
            has_current = False

    def end_segment() -> None:
        nonlocal tokens
        end_token()
        if tokens:
            segments.append(Segment(tuple(tokens)))
        tokens = []

    while i < n:
        ch = command[i]

        # A backtick is PowerShell's escape and line-continuation character. It is
        # also the cheapest way to break up a word so a scanner stops recognising
        # it (`Rem`ove-Item). We do not try to unescape it; we refuse.
        if ch == "`":
            return [], (
                "escape_char",
                "it uses PowerShell's backtick escape, which this policy will not try to interpret",
            )

        if ch == "'":
            j = i + 1
            buf = ""
            while j < n:
                if command[j] == "'":
                    if j + 1 < n and command[j + 1] == "'":  # '' is a literal quote
                        buf += "'"
                        j += 2
                        continue
                    break
                buf += command[j]
                j += 1
            if j >= n:
                return [], ("unbalanced", "it has an unclosed single quote")
            current += buf
            has_current = True
            i = j + 1
            continue

        if ch == '"':
            j = i + 1
            buf = ""
            while j < n and command[j] != '"':
                buf += command[j]
                j += 1
            if j >= n:
                return [], ("unbalanced", "it has an unclosed double quote")
            if "$(" in buf:
                return [], (
                    "subexpression",
                    "it interpolates a subexpression `$(...)` inside a string",
                )
            current += buf
            has_current = True
            i = j + 1
            continue

        # Script blocks can contain any command at all, so leaving them opaque
        # would make `ForEach-Object { ... }` a universal bypass of the allowlist.
        # Scanning into them correctly means telling a command from an expression,
        # which is real parsing. So they are refused wholesale. The cost is real:
        # `Where-Object { $_.Length -gt 100 }` stops working and has to be written
        # in its parameter form, `Where-Object Length -gt 100`.
        if ch in "{}":
            return [], (
                "script_block",
                "it uses a { script block }, which cannot be checked without parsing PowerShell",
            )

        if ch == "$" and i + 1 < n and command[i + 1] == "(":
            return [], (
                "subexpression",
                "it uses a subexpression `$(...)`, which is evaluated before anything can be checked",
            )

        # Separators. Anything following one of these is back in command position,
        # which is exactly what we need to find. `&&`/`||` are a parse error in
        # Windows PowerShell 5.1 rather than a chain, so they need no special case.
        if ch in "|;&\n\r":
            end_segment()
            i += 1
            continue

        if ch == "(":
            end_segment()
            depth += 1
            i += 1
            continue

        if ch == ")":
            end_segment()
            depth -= 1
            if depth < 0:
                return [], ("unbalanced", "it has an unmatched closing parenthesis")
            i += 1
            continue

        if ch.isspace():
            end_token()
            i += 1
            continue

        current += ch
        has_current = True
        i += 1

    if depth != 0:
        return [], ("unbalanced", "it has an unclosed parenthesis")
    end_segment()
    return segments, None


def parse(command: str) -> list[str]:
    """The command-position token of each segment. Convenience for tests/callers."""
    segments, refusal = _tokenize(command)
    if refusal:
        return []
    return [s.command for s in segments]


# --- resolution --------------------------------------------------------------


def _which(name: str) -> str | None:
    """PATH lookup, isolated so tests never depend on the CI runner's PATH.

    Every executable-resolution test monkeypatches this. CI runs on Linux, where
    whether `git` happens to be installed is not something a security test should
    be deciding on.
    """
    return shutil.which(name)


def _is_denied(command: str) -> str | None:
    for pattern, reason in DESTRUCTIVE_PATTERNS:
        if pattern.search(command):
            return (
                f"Blocked: this command {reason}. It matches a destructive pattern and "
                "will not be run; do not retry it or variations of it."
            )
    return None


def _canonical(token: str) -> str:
    return POWERSHELL_ALIASES.get(token.lower(), token)


def _resolve(
    token: str, cmdlets: set[str], externals: set[str]
) -> tuple[ResolvedCommand | None, tuple[str, str] | None]:
    """Resolve one command-position token. Returns (resolved, refusal)."""
    if token.startswith("$"):
        return None, (
            "variable_command",
            f"the command to run is held in a variable (`{token}`), so it cannot be checked first",
        )

    if not _NAME.match(token):
        # Catches paths (`C:\evil\git.exe`, `.\build.ps1`), method calls
        # (`[Diagnostics.Process]::Start`), and anything else that is not a name.
        # Requiring a bare name is load-bearing, not fussiness: `C:\evil\git.exe`
        # has stem `git` and would otherwise pass an allowlist containing `git`.
        return None, (
            "command_shape",
            f"`{token}` is not a plain command name - commands must be bare names, not paths",
        )

    name = _canonical(token)
    lowered = name.lower()

    if lowered == "invoke-expression":
        return None, (
            "invoke_expression",
            "it uses Invoke-Expression, which runs a string this policy never gets to see",
        )
    if lowered in {"add-type", "new-object"}:
        return None, ("reflection", f"it uses {name}, which can construct and run arbitrary code")

    # Cmdlets resolve from a name table, never from disk.
    if lowered in cmdlets:
        return ResolvedCommand(token, name, "cmdlet", None, "tools.cmdlet_allowlist"), None

    # Externals must be both allowlisted AND findable, and must not be a script.
    if lowered in externals:
        found = _which(name)
        if found is None:
            return None, ("not_found", f"`{name}` is allowlisted but was not found on PATH")
        path = Path(found)
        if path.suffix.lower() in _SCRIPT_SUFFIXES:
            return None, (
                "script_file",
                f"`{name}` resolves to {path.name}, a script rather than a program - "
                "a script is arbitrary code wearing a permitted name",
            )
        return ResolvedCommand(token, name, "executable", path, "tools.command_allowlist"), None

    return None, (
        "not_allowlisted",
        f"`{name}` is not permitted. Add it to tools.cmdlet_allowlist (for a PowerShell cmdlet) "
        "or tools.command_allowlist (for a program) if you want to allow it.",
    )


def _looks_like_path(token: str) -> bool:
    if token.startswith("-") or token.startswith("$"):
        return False
    # A URL is full of slashes and is not a path. Without this, allowlisting any
    # cmdlet that takes one would produce a refusal complaining that
    # `https://example.com` is outside allowed_roots, which reads as a bug.
    if "://" in token:
        return False
    return bool(re.match(r"^[A-Za-z]:[\\/]", token)) or "/" in token or "\\" in token


def _check_argument_paths(
    segments: list[Segment], path_checker: Callable[[str], Path]
) -> tuple[str, str] | None:
    """Best effort: refuse arguments that point outside `allowed_roots`.

    This is what finally makes `allowed_roots` mean anything for `run_command`,
    which used to ignore it entirely. It catches a literal path argument -
    `Get-Content C:\\Windows\\System32\\config\\SAM` - and nothing subtler: not a path
    held in a variable, not one the command derives itself. Best-effort
    containment, not a read jail.

    It is also only as narrow as the config. The default root is the whole home
    directory, so out of the box this stops very little; narrowing
    `allowed_roots` is what gives it teeth. See docs/SECURITY.md.
    """
    for segment in segments:
        for arg in segment.args:
            if not _looks_like_path(arg):
                continue
            try:
                path_checker(arg)
            except Exception as exc:
                return ("argument_path", str(exc))
    return None


# --- the entry point ---------------------------------------------------------


def evaluate(
    command: str,
    cwd: Path | None = None,
    path_checker: Callable[[str], Path] | None = None,
    sandbox: str = "none",
) -> Decision:
    """Decide whether `command` may run. Pure: spawns nothing, writes nothing.

    Evaluation order is deliberate and tested:
        scan -> refuse-unresolvable -> denylist -> allowlist -> argument paths

    The denylist runs *before* the allowlist and applies even to allowlisted
    names. That ordering is the whole reason the backstop is still here.
    """
    conf = config.cfg()["tools"]

    segments, refusal = _tokenize(command)
    if refusal:
        kind, why = refusal
        return Decision(False, f"Blocked: {why}. Rewrite it as a plain command.", kind)
    if not segments:
        return Decision(False, "Blocked: there is no command to run.", "empty")

    denied = _is_denied(command)
    if denied:
        return Decision(False, denied, "denylist")

    if conf.get("command_policy") == "denylist_only":
        # The documented reversal lever. Deliberately not a bool: it names the two
        # designs rather than describing one of them as "off".
        return Decision(
            True,
            cwd=cwd,
            sandbox=sandbox,
            notes=("running under denylist_only - the allowlist is disabled",),
        )

    cmdlets = {c.lower() for c in conf.get("cmdlet_allowlist", [])}
    externals = {c.lower() for c in conf.get("command_allowlist", [])}

    resolved: list[ResolvedCommand] = []
    for segment in segments:
        token = segment.command
        if _is_encoded_flag(segment):
            return Decision(
                False,
                "Blocked: it passes a base64 `-EncodedCommand`, which hides what would actually run.",
                "encoded_command",
            )
        if _is_cmd_shell(segment):
            return Decision(
                False,
                "Blocked: it shells out to cmd.exe, whose command line is a different language this policy does not read.",
                "nested_shell",
            )
        found, seg_refusal = _resolve(token, cmdlets, externals)
        if seg_refusal is not None:
            kind, why = seg_refusal
            return Decision(False, f"Blocked: {why}", kind)
        if found is None:  # unreachable; keeps the type checker honest
            return Decision(False, f"Blocked: `{token}` could not be resolved.", "unresolvable")
        resolved.append(found)

    if path_checker is not None:
        arg_refusal = _check_argument_paths(segments, path_checker)
        if arg_refusal:
            kind, why = arg_refusal
            return Decision(False, f"Blocked: {why}", kind)

    return Decision(True, None, None, tuple(resolved), cwd, sandbox)


def _is_encoded_flag(segment: Segment) -> bool:
    """True if any argument is `-EncodedCommand` or an accepted prefix of it.

    powershell.exe takes any unambiguous prefix, so `-e`, `-enc` and
    `-EncodedCommand` all mean the same thing and all hide the payload. Matching
    on the prefix rather than the full spelling is the point. `-Encoding` is a
    common, harmless parameter and must not trip this - it does not, because
    "encoding" diverges from "encodedcommand" at the sixth character.
    """
    for arg in segment.args:
        if not arg.startswith("-"):
            continue
        flag = arg[1:].lower()
        if flag and "encodedcommand".startswith(flag):
            return True
    return False


def _is_cmd_shell(segment: Segment) -> bool:
    if segment.command.lower() not in {"cmd", "cmd.exe"}:
        return False
    return any(a.lower() in {"/c", "/k"} for a in segment.args)
