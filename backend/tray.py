"""System tray presence: the app keeps running with its window closed.

Uses `System.Windows.Forms.NotifyIcon` through pythonnet. That is not a new
dependency - pywebview's Windows backend *is* WinForms-on-pythonnet, so the
runtime is already loaded in this process. It also means Windows itself renders
the notifications: Win10/11 promote balloon tips to real toasts, so the
heartbeat gets native notifications without a toast library.

The tray runs its own STA thread and its own `Application.Run` message pump
rather than borrowing pywebview's. Two loops on two threads is a normal WinForms
arrangement, and the alternative - reaching into `BrowserView.instances` to
marshal onto pywebview's UI thread - depends on private internals that move
between releases. Everything this module needs from the window (`show`, `hide`,
`restore`, `destroy`) is public API that marshals itself.

Every path is guarded: without pythonnet, or if the icon fails to appear,
`attach()` returns False and the app behaves exactly as it did before the tray
existed. See the comment on `attach()` for why that guard is load-bearing.
"""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING, Any

from backend import config, presence

if TYPE_CHECKING:
    from webview import Window

try:
    import clr

    clr.AddReference("System.Windows.Forms")
    clr.AddReference("System.Drawing")
    clr.AddReference("System.Threading")

    import System.Drawing as Drawing
    import System.Windows.Forms as WinForms
    from System.Drawing.Drawing2D import SmoothingMode
    from System.Threading import ApartmentState, Thread, ThreadStart

    AVAILABLE = True
except Exception as err:  # pragma: no cover - depends on the host, not on our code
    print(f"[tray] WinForms unavailable, running without a tray icon ({err})")
    AVAILABLE = False

ACCENT = (0x5B, 0x8D, 0xEF)  # --accent from frontend/style.css
ICON_PX = 32  # drawn oversized; Windows downscales to whatever the tray asks for
STARTUP_TIMEOUT_SEC = 5.0

_icon: Any = None
_context: Any = None
_window: Window | None = None
_quitting = False
_minimized = False
_started = threading.Event()


def alert(title: str, message: str) -> bool:
    """Show a blocking message box. Returns whether one appeared.

    For failures that happen before there is anything to fail *into*: no window, no
    tray icon, and - because the app runs under `pythonw.exe` - no console either, so
    a printed traceback goes nowhere a user will ever look. Without this, a startup
    that cannot proceed is indistinguishable from double-clicking the icon and having
    nothing happen.

    Safe to call before pywebview starts, which is the only time it is used: the
    ordering hazard in `attach()`'s comment runs the other way (WinForms throws if
    pywebview initializes *after* a control has made a window handle), and the callers
    here exit instead of continuing to `webview.start()`.
    """
    if not AVAILABLE:
        print(f"[{title}] {message}")
        return False
    try:
        WinForms.MessageBox.Show(message, title, WinForms.MessageBoxButtons.OK, WinForms.MessageBoxIcon.Error)
        return True
    except Exception as err:  # pragma: no cover - depends on the host
        print(f"[tray] could not show alert ({err}): {title} - {message}")
        return False


def attach(window: Window) -> bool:
    """Put the app in the tray and route the window's close button to hide.

    Returns whether the tray is actually live. The `closing` hook is installed
    only *after* the icon is confirmed on screen: if the icon failed to appear
    and close had already been redirected to hide, the user would be left with a
    window they cannot close and no tray icon to quit from.
    """
    global _window
    if not AVAILABLE or not config.cfg()["tray"]["enabled"]:
        return False

    _window = window
    thread = Thread(ThreadStart(_pump))
    thread.SetApartmentState(ApartmentState.STA)
    thread.IsBackground = True  # must not outlive the window and hang the process
    thread.Start()

    if not _started.wait(STARTUP_TIMEOUT_SEC) or _icon is None:
        print("[tray] icon did not come up; leaving the window's close button alone")
        return False

    presence.register_notifier(notify)
    presence.register_activator(_show_window)
    window.events.shown += _on_shown
    window.events.restored += _on_shown
    window.events.minimized += _on_minimized
    if config.cfg()["tray"]["minimize_to_tray"]:
        window.events.closing += _on_closing
    return True


def notify(title: str, text: str) -> None:
    """Raise a Windows notification from the tray icon."""
    if _icon is None:
        return
    seconds = config.cfg()["tray"]["notification_seconds"]
    _icon.ShowBalloonTip(int(seconds * 1000), title, text, WinForms.ToolTipIcon.Info)


def _on_shown() -> None:
    global _minimized
    _minimized = False
    presence.set_window_away(False)


def _on_minimized() -> None:
    global _minimized
    _minimized = True
    presence.set_window_away(True)


def _on_closing() -> bool | None:
    """Hide instead of closing. Returning False is how pywebview cancels a close.

    Anything other than a deliberate hide returns None and lets the close
    through - never trap the window shut because our own state went wrong.
    """
    if _quitting or _window is None:
        return None  # the tray's own Quit is closing us for real
    _window.hide()
    presence.set_window_away(True)
    return False


def _show_window() -> None:
    if _window is None:
        return
    # Only un-minimize when it actually is minimized - restore() on a window the
    # user left maximized would shrink it back down on every notification click.
    if _minimized:
        _window.restore()
    _window.show()
    _on_shown()


def _quit() -> None:
    global _quitting
    _quitting = True
    presence.register_notifier(None)
    presence.register_activator(None)
    if _icon is not None:
        _icon.Visible = False  # remove it before disposing, or Windows leaves a ghost
        _icon.Dispose()
    if _window is not None:
        _window.destroy()  # runs _on_closing again, which now lets the close through
    if _context is not None:
        _context.ExitThread()


def _pump() -> None:
    """Own the tray icon and run its message loop. Runs on the STA thread."""
    global _icon, _context
    try:
        name = config.cfg()["agent_name"]
        menu = WinForms.ContextMenuStrip()
        open_item = menu.Items.Add(f"Open {name}")
        open_item.Click += lambda sender, args: _show_window()
        menu.Items.Add("-")  # a "-" caption is how ToolStrip asks for a separator
        quit_item = menu.Items.Add(f"Quit {name}")
        quit_item.Click += lambda sender, args: _quit()

        icon = WinForms.NotifyIcon()
        icon.Icon = _draw_icon(name)
        icon.Text = name
        icon.ContextMenuStrip = menu
        icon.DoubleClick += lambda sender, args: _show_window()
        icon.BalloonTipClicked += lambda sender, args: _show_window()
        icon.Visible = True

        _context = WinForms.ApplicationContext()
        _icon = icon  # published last: attach() reads it as "startup succeeded"
    except Exception as exc:
        print(f"[tray] could not create the tray icon: {exc}")
        return
    finally:
        _started.set()  # release attach() immediately, success or not

    WinForms.Application.Run(_context)


def _draw_icon(name: str) -> Any:
    """Build the tray icon in memory.

    Drawn rather than shipped so no binary asset lands in the repo - the same
    reason `scripts/fetch_assets.py` downloads the Piper voice instead.
    """
    bitmap = Drawing.Bitmap(ICON_PX, ICON_PX)
    graphics = Drawing.Graphics.FromImage(bitmap)
    brush = Drawing.SolidBrush(Drawing.Color.FromArgb(*ACCENT))
    # Pixel units, not the default points - a point size would scale with the
    # screen DPI and overflow this fixed-size bitmap.
    font = Drawing.Font("Segoe UI", ICON_PX * 0.56, Drawing.FontStyle.Bold, Drawing.GraphicsUnit.Pixel)
    fmt = Drawing.StringFormat()
    try:
        graphics.SmoothingMode = SmoothingMode.AntiAlias
        graphics.Clear(Drawing.Color.Transparent)
        graphics.FillEllipse(brush, 1, 1, ICON_PX - 2, ICON_PX - 2)
        fmt.Alignment = Drawing.StringAlignment.Center
        fmt.LineAlignment = Drawing.StringAlignment.Center
        box = Drawing.RectangleF(0, 0, ICON_PX, ICON_PX)
        graphics.DrawString(name[:1].upper() or "S", font, Drawing.Brushes.White, box, fmt)
    finally:
        for disposable in (fmt, font, brush, graphics):
            disposable.Dispose()
    # GetHicon hands over an unmanaged handle that the Icon then owns, for the
    # life of the process - which is exactly how long the tray icon lives.
    return Drawing.Icon.FromHandle(bitmap.GetHicon())
