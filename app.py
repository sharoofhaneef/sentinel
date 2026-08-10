import threading

import uvicorn
import webview

from backend.server import app

HOST = "127.0.0.1"
PORT = 8743


def run_server():
    uvicorn.run(app, host=HOST, port=PORT, log_level="warning")


if __name__ == "__main__":
    threading.Thread(target=run_server, daemon=True).start()
    webview.create_window("Local AI", f"http://{HOST}:{PORT}", width=1000, height=750)
    webview.start()
