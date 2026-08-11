# ADR-0007: The tray runs on its own WinForms message pump

**Status:** Accepted · **Date:** 2026-08-11

## Context

The heartbeat composes reminders and greetings on its own schedule, but until
now they had nowhere to go once the window was closed: closing the window ended
the process. A proactive agent that only exists while you are looking at it is
a chat app with extra steps.

Making the app survive its window needs three things — a tray icon, a way back
to the window, and a notification the user actually sees. The obvious route is
`pystray`, which also drags in Pillow: two dependencies to draw one 32-pixel
circle, against a hard constraint that the requirements list stays short.

But pywebview's Windows backend *is* WinForms on pythonnet. `System.Windows.
Forms.NotifyIcon` is already loaded in the process, and it does all three jobs —
Windows 10 and 11 promote its balloon tips to native toasts. The question was
never which library, it was which thread runs the icon.

WinForms ties a control to the thread that created it, and that thread needs a
message pump. Two options:

1. **Borrow pywebview's UI thread.** It already runs `Application.Run()`. But
   reaching it from Python means `BrowserView.instances[uid].Invoke(...)` —
   private internals of a third-party library, on a project whose window
   lifecycle we do not control.
2. **Run a second pump on our own thread.** Two message loops on two threads is
   an ordinary WinForms arrangement, not a hack.

## Decision

**The tray owns a dedicated STA thread running its own `Application.Run`**
(`backend/tray.py::_pump`). It talks to the window only through pywebview's
public `show()` / `hide()` / `restore()` / `destroy()`, all of which marshal
themselves onto the UI thread. No private attribute is touched.

Three details make it safe:

- **The thread is a background thread.** A foreground .NET thread would keep
  `python.exe` alive after the window is destroyed.
- **`attach()` is called from `webview.start()`'s callback, not before it.**
  pywebview calls `Application.SetCompatibleTextRenderingDefault()` during
  initialization, and WinForms throws if that runs after any control has created
  a window handle. Creating the tray icon first would do exactly that.
- **The close-to-hide hook is installed only after the icon is confirmed up.**
  Redirecting the window's X to `hide()` and *then* discovering the tray failed
  would leave a window that cannot be closed and no icon to quit from.

`backend/presence.py` holds the state the tray implies but does not own: whether
the user can see the window. This is a separate module because a connected
`/ws/agent` socket does not answer that question — hiding a pywebview window
does not unload the page, so the socket stays open while nobody is watching.
Keeping it separate also keeps `backend/` importable without a desktop: nothing
in the backend imports the tray, and presence is inert until something registers
a notifier.

## Consequences

**Good.** No new dependency, and notifications are the real Windows ones rather
than a bundled toast library's approximation. The icon is drawn at runtime, so
no binary asset enters the repo. Every failure path — no pythonnet, no desktop,
icon creation throwing — degrades to exactly the pre-tray behavior.

**Bad.** This is the most Windows-specific code in the project, and unlike
`tts.py` or `run_command` it has no portable fallback: on another platform the
app simply has no tray. It is also the one component the test suite cannot
reach, because it needs a desktop session and a message pump — the tests cover
the presence decision, and the tray itself is verified by running it.

## Reversal condition

If Sentinel is ever ported off Windows, `presence.register_notifier` is the
seam: a GTK or Cocoa tray registers there and nothing else changes. If pywebview
ever exposes a supported way to run code on its UI thread, the second pump can
go — it exists to avoid private internals, not because two pumps are desirable.
