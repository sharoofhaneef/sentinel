"""Whether anyone is actually looking at the window, and how to reach them if not.

The heartbeat can fire a proactive message at any time, including while the
window is hidden in the tray. `heartbeat._clients` cannot answer "is anyone
watching?" - hiding a pywebview window does not unload the page, so the agent
WebSocket stays connected and the message would render into a window nobody can
see. This module holds that answer separately.

It is also the seam the tray registers its notifier on. Nothing here imports
the tray, and both halves are inert until something registers: a headless run
(the test suite, the demo server used for screenshots) reports the window as
present and delivers no notifications, which is the correct behaviour when
there is no window at all.
"""

import threading
from collections.abc import Callable

from fastapi import APIRouter

from backend import config

router = APIRouter()

# Longer than this and Windows truncates the toast anyway; cutting it here means
# the ellipsis lands on a word boundary instead of mid-sentence.
NOTIFY_MAX_CHARS = 180

_lock = threading.Lock()
_window_away = False
_notifier: Callable[[str, str], None] | None = None
_activator: Callable[[], None] | None = None


def set_window_away(away: bool) -> None:
    """Record that the window is hidden or minimized (`True`) or on screen again."""
    global _window_away
    with _lock:
        _window_away = away


def window_away() -> bool:
    return _window_away


def register_notifier(notifier: Callable[[str, str], None] | None) -> None:
    """Install (or clear) the function that raises a native notification."""
    global _notifier
    with _lock:
        _notifier = notifier


def register_activator(activator: Callable[[], None] | None) -> None:
    """Install (or clear) the function that brings the window to the front."""
    global _activator
    with _lock:
        _activator = activator


def activate() -> bool:
    """Bring the window forward. Returns whether anything could.

    Used by the wake word: being spoken to is a request for attention, so the
    window comes back whether it was hidden, minimized, or just buried.
    """
    with _lock:
        activator = _activator
    if activator is None:
        return False
    try:
        activator()
    except Exception as exc:
        print(f"[presence] could not raise the window: {exc}")
        return False
    return True


@router.post("/api/present")
def present() -> dict:
    """Bring this instance's window to the front, and say whether that worked.

    Exists for the single-instance guard in `app.py`: launching Sentinel again is how
    someone re-opens a window they hid to the tray, so the second launch calls this
    and quits if it succeeds. `raised` is false on a headless run - the demo server
    used for screenshots, the test suite - where there is no window to raise, which is
    the caller's signal to start normally instead of exiting into nothing.
    """
    return {"raised": activate()}


def summarize(text: str, limit: int = NOTIFY_MAX_CHARS) -> str:
    """Collapse a reply to one notification-sized line."""
    flat = " ".join(text.split())
    if len(flat) <= limit:
        return flat
    cut = flat.rfind(" ", 0, limit)
    return flat[: cut if cut > 0 else limit].rstrip() + "…"


def notify_if_away(title: str, text: str) -> bool:
    """Raise a native notification iff the user cannot currently see the window.

    Returns whether one was delivered, so callers can log the difference between
    "not needed" and "no notifier available".
    """
    with _lock:
        notifier = _notifier
    if notifier is None or not _window_away:
        return False
    if not config.cfg()["tray"]["notifications"]:
        return False
    try:
        notifier(title, summarize(text))
    except Exception as exc:  # a failed toast must never take down the heartbeat
        print(f"[presence] notification failed: {exc}")
        return False
    return True
