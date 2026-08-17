import json
import socket
import threading
import urllib.request

import psutil
import uvicorn
import webview

from backend import config, tray
from backend.server import app

HOST = "127.0.0.1"
PORT = 8743


def run_server(sock: socket.socket) -> None:
    uvicorn.Server(uvicorn.Config(app, log_level="warning")).run(sockets=[sock])


def claim_port() -> socket.socket | None:
    """Take the port for ourselves, or return None if we cannot have it.

    Binding here *is* the availability check, and the socket is then handed to uvicorn
    as-is. Probing and letting uvicorn bind a moment later would leave a window in
    which something else could take the port, and the failure would surface deep
    inside a daemon thread where nobody sees it.

    Deliberately no `SO_REUSEADDR`: on Windows it lets a second socket bind a port
    that is already in use, which is exactly the answer we must not get.
    """
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind((HOST, PORT))
    except OSError:
        sock.close()
        return None
    return sock


def port_holder() -> str:
    """Best-effort name for whatever is sitting on our port.

    "Port 8743 is in use" sends someone hunting; naming the program usually ends the
    search immediately. Best-effort on purpose - Windows withholds the owning PID of
    another user's socket - so every failure degrades to the vaguer phrasing rather
    than costing us the message.
    """
    try:
        for conn in psutil.net_connections(kind="tcp"):
            if conn.status != psutil.CONN_LISTEN or not conn.laddr:
                continue
            if conn.laddr.port != PORT or conn.pid is None:
                continue
            try:
                return f"{psutil.Process(conn.pid).name()} (PID {conn.pid})"
            except psutil.Error:
                return f"PID {conn.pid}"
    except Exception:
        pass
    return "another program"


def raised_existing_window() -> bool:
    """Ask an already-running Sentinel to come to the front; report whether one did.

    Launching the app again is how people re-open something they hid to the tray, and
    nothing used to stop that from stacking a second copy. Only the first process wins
    the port, but the losers still opened a window pointing at the *winner's* server -
    so three launches gave three identical, apparently working Sentinels, each with
    its own tray icon, and with the wake word on, each holding the microphone. They
    were indistinguishable from the real one, which is why they accumulated unnoticed.

    Asked over HTTP rather than with a lock file or a named mutex: the question is
    really "is something already serving this port, is it us, and does it have a
    window?" A stale lock file answers the first part wrongly after a crash, and a
    mutex cannot raise the window once it has told us to quit.

    Any failure means carry on and start normally - nothing is listening, something
    that is not Sentinel holds the port, or the instance is too wedged to answer. A
    headless instance (the demo server, the test suite) answers `raised: false` for
    the same reason: exiting in favour of a window that does not exist would leave
    the user with nothing at all.
    """
    request = urllib.request.Request(f"http://{HOST}:{PORT}/api/present", data=b"", method="POST")
    try:
        with urllib.request.urlopen(request, timeout=3) as response:
            return bool(json.loads(response.read()).get("raised"))
    except Exception:
        return False


def start_tray(window: webview.Window) -> None:
    """Adapter: pywebview's start() callback returns nothing, `attach` returns liveness."""
    tray.attach(window)


if __name__ == "__main__":
    if raised_existing_window():
        raise SystemExit(0)
    # Not a Sentinel, then - but the port can still be taken. Say so and stop, rather
    # than opening a window onto whatever *is* answering on 8743: the server thread
    # would die unseen and the user would get a connection error, or worse, somebody
    # else's page inside a window labelled Sentinel.
    server_socket = claim_port()
    if server_socket is None:
        name = config.cfg()["agent_name"]
        tray.alert(
            f"{name} cannot start",
            f"Port {PORT} is already in use by {port_holder()}.\n\n"
            f"{name} serves its window from {HOST}:{PORT} and cannot move to another "
            f"port. Close that program and start {name} again.",
        )
        raise SystemExit(1)
    threading.Thread(target=run_server, args=(server_socket,), daemon=True).start()
    window = webview.create_window(
        config.cfg()["agent_name"], f"http://{HOST}:{PORT}", width=1000, height=750
    )
    # The tray must attach through start()'s callback rather than before it.
    # pywebview calls Application.SetCompatibleTextRenderingDefault() while it
    # initializes, and WinForms throws if that runs after any control has made a
    # window handle - which creating the tray icon first would do.
    webview.start(start_tray, (window,))
