import json
import threading
from pathlib import Path

from fastapi import APIRouter

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
CONFIG_PATH = DATA_DIR / "config.json"
# The single definition of the database path. memory_store, reminders, and
# sessions_store all read it as `config.DB_PATH` rather than importing the
# value, so redirecting the database (tests, the demo server used for
# screenshots) means patching one attribute here instead of three modules.
DB_PATH = DATA_DIR / "sentinel.db"

DEFAULTS = {
    "agent_name": "Sentinel",
    "persona": (
        "You are {agent_name}, a personal AI assistant running locally on the user's own machine. "
        "You are warm, direct, and concise. You remember things about the user across "
        "conversations and use what you know naturally, without announcing that you are "
        "recalling memories."
    ),
    "provider": "ollama",
    "ollama_url": "http://127.0.0.1:11434",
    "models": {
        "chat_default": "qwen2.5-coder:7b",
        "utility": "qwen2.5-coder:7b",
        "router": "qwen2.5:1.5b-instruct",
        "embedding": "nomic-embed-text",
    },
    # Opt-in: "Auto" resolves straight to models.chat_default until this is
    # enabled, so nobody who has not pulled the router model pays for a failed
    # call on every turn.
    "routing": {
        "enabled": False,
        "router_timeout_sec": 4,
    },
    "memory": {
        "enabled": True,
        "recall_top_k": 4,
        "recall_min_similarity": 0.35,
        "dedupe_similarity": 0.90,
        "summary_min_new_messages": 6,
        "backfill_existing_sessions": True,
    },
    "context": {
        "num_ctx": 4096,
        "input_budget_tokens": 2800,
        "min_recent_messages": 4,
    },
    "tools": {
        "enabled": True,
        "allowed_roots": [str(Path.home())],
        # Destructive tools, plus the two that send conversation-derived text
        # off the machine. Gating the web keeps "no cloud calls that are not
        # explicitly user-initiated" literally true - a live test showed the
        # model searching DuckDuckGo unprompted on an ordinary personal
        # question. Remove them here if you prefer convenience over that.
        "confirm_required": ["write_file", "open_path", "run_command", "web_search", "fetch_url"],
        # Tools that can be approved for a whole conversation in one click,
        # instead of once per call. Only the read-only web tools: the other
        # gated tools do something different on every call, so a standing grant
        # would be approving a command nobody has seen yet.
        "session_approvable": ["web_search", "fetch_url"],
        "max_iterations": 6,
        "command_timeout_sec": 30,
        "confirm_timeout_sec": 120,
        # "allowlist" (only the names below may start) or "denylist_only" (the
        # old behavior: anything not matching a destructive pattern runs). Named
        # rather than a bool, because "command_policy: false" would describe one
        # of the two designs as the absence of the other. See ADR-0009.
        "command_policy": "allowlist",
        # PowerShell for looking at things. Every entry here is a cmdlet that
        # reads or formats; nothing that writes, deletes, starts a process, or
        # opens a socket. Aliases resolve to these names before the check, so
        # listing Get-ChildItem covers ls, dir, and gci.
        "cmdlet_allowlist": [
            "Get-ChildItem",
            "Get-Content",
            "Get-Item",
            "Get-ItemProperty",
            "Get-Location",
            "Get-Date",
            "Get-Process",
            "Get-Service",
            "Get-Command",
            "Get-Help",
            "Get-Member",
            "Get-ComputerInfo",
            "Get-Volume",
            "Get-PSDrive",
            "Test-Path",
            "Select-Object",
            "Where-Object",
            "Sort-Object",
            "Group-Object",
            "Measure-Object",
            "Select-String",
            "Compare-Object",
            "Out-String",
            "Format-Table",
            "Format-List",
            "Write-Output",
            "ConvertTo-Json",
            "ConvertFrom-Json",
        ],
        # External programs, and empty on purpose: out of the box `run_command`
        # cannot start one. Shipping a convenient `git`/`python` here would
        # quietly contradict the sentence the whole policy rests on - that
        # allowlisting an interpreter is allowlisting arbitrary code. Widening
        # it is a decision the user should make knowingly.
        "command_allowlist": [],
    },
    # `gain` is a playback boost applied through a soft limiter (see tts.py), not a
    # plain multiply - piper's output already peaks at full scale, so raising it any
    # other way just clips. 1.0 is piper's own level, which is intelligible but quiet
    # on laptop speakers; the limiter makes anything up to ~2.0 safe.
    "tts": {
        "gain": 1.6,
    },
    "heartbeat": {
        "enabled": True,
        "tick_seconds": 20,
        "daily_greeting": True,
        "reminder_style": "llm",
    },
    # Off by default, and deliberately so: this is the one feature that holds
    # the microphone open indefinitely. Enabling it should be a decision someone
    # made, not something that happened to them on first launch. It also needs
    # `python scripts/fetch_assets.py` to have installed the three models.
    # `threshold` is measured, not guessed - see docs/CONFIGURATION.md.
    "wake_word": {
        "enabled": False,
        "model": "hey_jarvis_v0.1.onnx",
        "threshold": 0.8,
        "refractory_sec": 3.0,
        "silence_sec": 1.0,
        "silence_rms": 0.01,
        "min_utterance_sec": 1.0,
        "max_utterance_sec": 15.0,
    },
    # The tray is what makes the heartbeat worth having: a reminder that fires
    # while the window is closed has somewhere to land. Turning `enabled` off
    # restores the plain behaviour where closing the window quits the app.
    "tray": {
        "enabled": True,
        "minimize_to_tray": True,
        "notifications": True,
        "notification_seconds": 10,
    },
}

router = APIRouter()

_lock = threading.Lock()
_cached: dict | None = None


def _deep_merge(base: dict, override: dict) -> dict:
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def _load() -> dict:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if CONFIG_PATH.exists():
        user = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        return _deep_merge(DEFAULTS, user)
    CONFIG_PATH.write_text(json.dumps(DEFAULTS, indent=2), encoding="utf-8")
    return json.loads(json.dumps(DEFAULTS))


def cfg() -> dict:
    global _cached
    with _lock:
        if _cached is None:
            _cached = _load()
        return _cached


def save(partial: dict) -> dict:
    global _cached
    with _lock:
        current = _cached if _cached is not None else _load()
        _cached = _deep_merge(current, partial)
        CONFIG_PATH.write_text(json.dumps(_cached, indent=2), encoding="utf-8")
        return _cached


@router.get("/api/config")
def get_config():
    return cfg()


@router.put("/api/config")
def update_config(partial: dict):
    return save(partial)
