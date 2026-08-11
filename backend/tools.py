import asyncio
import html
import os
import re
import urllib.parse
import uuid
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from pathlib import Path

import httpx
from fastapi import APIRouter
from pydantic import BaseModel

from backend import config, memory_store, reminders
from backend.providers import get_provider

router = APIRouter()

RESULT_CAP = 3000  # keep tool output small so the loop fits in num_ctx


class ToolError(Exception):
    pass


# A tripwire, not a sandbox: regexes over an arbitrary shell string are easy to
# dodge (encoded commands, variables, aliases), so this list stays short and
# high-confidence. The goal is to refuse the obvious catastrophic one-liners
# outright instead of betting that the user reads every confirmation card
# carefully. Everything not matched here still goes through confirm-before-act.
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


DEFINITIONS = [
    {
        "type": "function",
        "function": {
            "name": "list_dir",
            "description": "List the files and folders in a directory on the user's computer.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Absolute directory path, e.g. C:/Users/name/Documents",
                    },
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read a text file on the user's computer.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Absolute file path"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_files",
            "description": "Find files by name under a directory (recursive).",
            "parameters": {
                "type": "object",
                "properties": {
                    "root": {"type": "string", "description": "Absolute directory to search under"},
                    "pattern": {
                        "type": "string",
                        "description": "Glob pattern or name fragment, e.g. *.pdf or report",
                    },
                },
                "required": ["root", "pattern"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": (
                "Search the web and get titles, URLs and snippets of the top results "
                "(asks the user to confirm first)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "fetch_url",
            "description": "Fetch a web page and return its readable text (asks the user to confirm first).",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "Full http(s) URL"},
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "remember",
            "description": "Save a durable fact about the user to long-term memory.",
            "parameters": {
                "type": "object",
                "properties": {
                    "content": {
                        "type": "string",
                        "description": "One short third-person sentence about the user",
                    },
                    "kind": {
                        "type": "string",
                        "enum": ["profile", "fact"],
                        "description": "profile for identity/preferences, fact otherwise",
                    },
                },
                "required": ["content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "set_reminder",
            "description": "Set a reminder that will be delivered to the user at the given time.",
            "parameters": {
                "type": "object",
                "properties": {
                    "text": {"type": "string", "description": "What to remind the user about"},
                    "due_at": {
                        "type": "string",
                        "description": "Local time 'YYYY-MM-DD HH:MM' (24h). Use this OR in_minutes.",
                    },
                    "in_minutes": {"type": "number", "description": "Minutes from now. Use this OR due_at."},
                },
                "required": ["text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_reminders",
            "description": "List the user's pending reminders.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "cancel_reminder",
            "description": "Cancel a pending reminder by its id (list_reminders shows ids).",
            "parameters": {
                "type": "object",
                "properties": {
                    "reminder_id": {"type": "string"},
                },
                "required": ["reminder_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Write text to a file on the user's computer (asks the user to confirm first).",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Absolute file path"},
                    "content": {"type": "string"},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "open_path",
            "description": "Open a file, folder, or URL with the default application (asks the user to confirm first).",
            "parameters": {
                "type": "object",
                "properties": {
                    "target": {"type": "string", "description": "Absolute path or http(s) URL"},
                },
                "required": ["target"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_command",
            "description": (
                "Run a PowerShell command on the user's Windows machine and return its output "
                "(asks the user to confirm first; obviously destructive commands are refused)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string"},
                },
                "required": ["command"],
            },
        },
    },
]


def _check_path(raw: str) -> Path:
    path = Path(raw).expanduser().resolve()
    roots = [Path(r).expanduser().resolve() for r in config.cfg()["tools"]["allowed_roots"]]
    if not any(path == root or root in path.parents for root in roots):
        raise ToolError(f"{path} is outside the folders I'm allowed to touch ({', '.join(map(str, roots))})")
    return path


def check_command(command: str) -> str | None:
    """Return a refusal reason if the command matches a destructive pattern, else None.

    Pure so tests never have to spawn PowerShell. The agent loop calls this
    *before* showing the confirmation prompt, so the user is never asked to
    approve something that will not run; run_command calls it again as defense
    in depth in case the tool is ever invoked outside the loop.
    """
    for pattern, reason in DESTRUCTIVE_PATTERNS:
        if pattern.search(command):
            return (
                f"Blocked: this command {reason}. It matches a destructive pattern and "
                "will not be run; do not retry it or variations of it."
            )
    return None


def _cap(text: str) -> str:
    if len(text) <= RESULT_CAP:
        return text
    return text[:RESULT_CAP] + f"\n...(truncated, {len(text)} chars total)"


async def list_dir(path: str) -> str:
    p = _check_path(path)
    if not p.is_dir():
        raise ToolError(f"{p} is not a directory")
    lines = []
    for entry in sorted(p.iterdir(), key=lambda e: (e.is_file(), e.name.lower()))[:200]:
        if entry.is_dir():
            lines.append(f"[dir]  {entry.name}")
        else:
            lines.append(f"{entry.stat().st_size:>10}  {entry.name}")
    return _cap("\n".join(lines) or "(empty)")


async def read_file(path: str) -> str:
    p = _check_path(path)
    if not p.is_file():
        raise ToolError(f"{p} is not a file")
    if p.stat().st_size > 2_000_000:
        raise ToolError(f"{p} is too large to read ({p.stat().st_size} bytes)")
    return _cap(p.read_text(encoding="utf-8", errors="replace"))


async def search_files(root: str, pattern: str) -> str:
    p = _check_path(root)
    if "*" not in pattern and "?" not in pattern:
        pattern = f"*{pattern}*"
    skip = {"venv", "node_modules", "__pycache__", ".git", "AppData"}
    hits = []
    for f in p.rglob(pattern):
        if any(part in skip or part.startswith(".") for part in f.relative_to(p).parts[:-1]):
            continue
        hits.append(str(f))
        if len(hits) >= 50:
            hits.append("...(more matches exist)")
            break
    return _cap("\n".join(hits) or "No matches.")


def _strip_html(markup: str) -> str:
    markup = re.sub(r"(?is)<(script|style|noscript).*?</\1>", " ", markup)
    markup = re.sub(r"(?s)<[^>]+>", " ", markup)
    return re.sub(r"\s+", " ", html.unescape(markup)).strip()


async def web_search(query: str) -> str:
    async with httpx.AsyncClient(
        headers={"User-Agent": "Mozilla/5.0"}, follow_redirects=True, timeout=20
    ) as client:
        resp = await client.get("https://html.duckduckgo.com/html/", params={"q": query})
        resp.raise_for_status()
    results = re.findall(
        r'(?s)<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>.*?class="result__snippet"[^>]*>(.*?)</a>',
        resp.text,
    )
    lines = []
    for href, title, snippet in results[:5]:
        # DDG wraps result links: //duckduckgo.com/l/?uddg=<encoded-url>&...
        m = re.search(r"[?&]uddg=([^&]+)", href)
        url = urllib.parse.unquote(m.group(1)) if m else href
        lines.append(f"{_strip_html(title)}\n  {url}\n  {_strip_html(snippet)}")
    if not lines:
        # The regex above is tied to DDG's markup. When they change a class name
        # it matches nothing, which used to read as "No results." -- a parse
        # failure disguised as a genuine miss, invisible to the model and the
        # user. A 200 with a real body and no empty-state marker means the
        # format moved, so say that instead.
        body = resp.text.lower()
        markers = ("no-results", "no results", "not match any documents")
        if body.strip() and not any(marker in body for marker in markers):
            return "Search page could not be parsed - the result format may have changed."
        return "No results."
    return _cap("\n\n".join(lines))


async def fetch_url(url: str) -> str:
    if not url.startswith(("http://", "https://")):
        raise ToolError("Only http(s) URLs can be fetched")
    async with httpx.AsyncClient(
        headers={"User-Agent": "Mozilla/5.0"}, follow_redirects=True, timeout=25
    ) as client:
        resp = await client.get(url)
        resp.raise_for_status()
    return _cap(_strip_html(resp.text))


async def remember(content: str, kind: str = "fact") -> str:
    if kind not in ("profile", "fact"):
        kind = "fact"
    content = content.strip()
    if not content:
        raise ToolError("Nothing to remember")
    try:
        embedding = (await get_provider().embed([content]))[0]
    except Exception:
        embedding = None
    memory_store.insert_memory(kind, content, embedding=embedding)
    return f"Saved to {kind} memory."


async def set_reminder(text: str, due_at: str | None = None, in_minutes: float | None = None) -> str:
    text = text.strip()
    if not text:
        raise ToolError("Reminder text is empty")
    if in_minutes is not None:
        due = datetime.now() + timedelta(minutes=float(in_minutes))
    elif due_at:
        try:
            due = datetime.fromisoformat(str(due_at))
        except ValueError as exc:
            raise ToolError(f"Could not parse time '{due_at}' - use 'YYYY-MM-DD HH:MM'") from exc
    else:
        raise ToolError("Provide due_at or in_minutes")
    if due < datetime.now():
        raise ToolError(f"{due:%Y-%m-%d %H:%M} is in the past")
    reminder = reminders.add(text, due)
    return f"Reminder set for {due:%Y-%m-%d %H:%M} (id {reminder['id'][:8]})."


async def list_reminders() -> str:
    pending = reminders.list_pending()
    if not pending:
        return "No pending reminders."
    return "\n".join(f"{r['id'][:8]} | {r['due_at']} | {r['text']}" for r in pending)


async def cancel_reminder(reminder_id: str) -> str:
    if reminders.cancel(reminder_id.strip()):
        return "Reminder cancelled."
    return "No pending reminder with that id."


async def write_file(path: str, content: str) -> str:
    p = _check_path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return f"Wrote {len(content)} chars to {p}"


async def open_path(target: str) -> str:
    if target.startswith(("http://", "https://")):
        os.startfile(target)  # noqa: S606 - user confirmed
        return f"Opened {target}"
    p = _check_path(target)
    if not p.exists():
        raise ToolError(f"{p} does not exist")
    os.startfile(str(p))  # noqa: S606 - user confirmed
    return f"Opened {p}"


async def run_command(command: str) -> str:
    reason = check_command(command)
    if reason:
        raise ToolError(reason)
    proc = await asyncio.create_subprocess_exec(
        "powershell",
        "-NoProfile",
        "-NonInteractive",
        "-Command",
        command,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        cwd=str(Path.home()),
    )
    timeout = config.cfg()["tools"]["command_timeout_sec"]
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except TimeoutError:
        proc.kill()
        return f"Command timed out after {timeout}s"
    text = out.decode("utf-8", errors="replace").strip()
    return _cap(
        f"exit code {proc.returncode}\n{text}" if text else f"exit code {proc.returncode} (no output)"
    )


REGISTRY: dict[str, Callable[..., Awaitable[str]]] = {
    "list_dir": list_dir,
    "read_file": read_file,
    "search_files": search_files,
    "web_search": web_search,
    "fetch_url": fetch_url,
    "remember": remember,
    "set_reminder": set_reminder,
    "list_reminders": list_reminders,
    "cancel_reminder": cancel_reminder,
    "write_file": write_file,
    "open_path": open_path,
    "run_command": run_command,
}


async def execute(name: str, args: dict) -> str:
    fn = REGISTRY.get(name)
    if fn is None:
        return f"Error: unknown tool '{name}'"
    try:
        return await fn(**args)
    except ToolError as exc:
        return f"Error: {exc}"
    except TypeError as exc:
        return f"Error: bad arguments for {name}: {exc}"
    except Exception as exc:
        return f"Error: {name} failed: {exc}"


# --- confirmation gate -------------------------------------------------------

_pending: dict[str, dict] = {}


def create_confirmation() -> str:
    confirm_id = uuid.uuid4().hex
    _pending[confirm_id] = {"event": asyncio.Event(), "approved": False}
    return confirm_id


async def wait_confirmation(confirm_id: str) -> bool:
    entry = _pending[confirm_id]
    timeout = config.cfg()["tools"]["confirm_timeout_sec"]
    try:
        await asyncio.wait_for(entry["event"].wait(), timeout)
    except TimeoutError:
        pass
    _pending.pop(confirm_id, None)
    return entry["approved"]


class ConfirmRequest(BaseModel):
    confirm_id: str
    approved: bool


@router.post("/api/tools/confirm")
def confirm(req: ConfirmRequest):
    entry = _pending.get(req.confirm_id)
    if entry is None:
        return {"ok": False, "detail": "unknown or expired confirmation"}
    entry["approved"] = req.approved
    entry["event"].set()
    return {"ok": True}
