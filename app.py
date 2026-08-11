import threading

import uvicorn
import webview

from backend import config, tray
from backend.server import app

HOST = "127.0.0.1"
PORT = 8743


def run_server():
    uvicorn.run(app, host=HOST, port=PORT, log_level="warning")


def start_tray(window: webview.Window) -> None:
    """Adapter: pywebview's start() callback returns nothing, `attach` returns liveness."""
    tray.attach(window)


if __name__ == "__main__":
    threading.Thread(target=run_server, daemon=True).start()
    window = webview.create_window(
        config.cfg()["agent_name"], f"http://{HOST}:{PORT}", width=1000, height=750
    )
    # The tray must attach through start()'s callback rather than before it.
    # pywebview calls Application.SetCompatibleTextRenderingDefault() while it
    # initializes, and WinForms throws if that runs after any control has made a
    # window handle - which creating the tray icon first would do.
    webview.start(start_tray, (window,))
