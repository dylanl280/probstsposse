"""Serves the site from this folder for previews and tests.

Usage: python tests/serve.py [port]      (default 8765, then open http://127.0.0.1:8765/)

Use this instead of `python -m http.server`, which queues only 5 connections and refuses
files when several pages load at once: the page then sits on its loading placeholders.
"""

import sys
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class Handler(SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header("Cache-Control", "no-store")   # a refresh always shows the latest edit
        super().end_headers()

    def log_message(self, *args):
        pass


class Server(ThreadingHTTPServer):
    request_queue_size = 128
    daemon_threads = True

    def __init__(self, port=0):
        """Port 0 picks any free port."""
        super().__init__(("127.0.0.1", port), partial(Handler, directory=str(ROOT)))
        self.url = f"http://127.0.0.1:{self.server_port}/"


if __name__ == "__main__":
    with Server(int(sys.argv[1]) if len(sys.argv) > 1 else 8765) as server:
        print(f"Serving {ROOT} at {server.url} (Ctrl+C stops it)", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
