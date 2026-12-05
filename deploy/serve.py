"""Tiny static server for officespace, run by systemd (officespace.service) behind nginx.

Serves only the site files from the repo root (never .git, deploy/ or README), unknown paths fall back to index.html.
Usage: python3 deploy/serve.py --port 3150 [--root /srv/officespace]
"""

from __future__ import annotations

import argparse
import os
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlparse

BLOCKED_PREFIXES = ("/.", "/deploy", "/README", "/trends")
EXTENSIONS = {".html", ".js", ".css", ".png", ".jpg", ".jpeg", ".webp", ".svg", ".ico", ".json", ".glb", ".gltf", ".woff2", ".txt"}


class Handler(SimpleHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        path = unquote(urlparse(self.path).path)
        if any(path.startswith(p) for p in BLOCKED_PREFIXES) or "/." in path:
            self.send_error(404)
            return
        local = os.path.join(self.directory, path.lstrip("/"))
        ext = os.path.splitext(path)[1].lower()
        if path == "/" or not os.path.isfile(local) or ext not in EXTENSIONS:
            self.path = "/index.html"  # single-page fallback
        super().do_GET()

    def do_HEAD(self) -> None:  # noqa: N802
        self.do_GET()

    def end_headers(self) -> None:
        if self.path.endswith((".js", ".css")):
            self.send_header("Cache-Control", "public, max-age=300")
        super().end_headers()

    def log_message(self, fmt: str, *args) -> None:  # journald gets errors only
        pass


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--root", default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    a = ap.parse_args()
    server = ThreadingHTTPServer(("127.0.0.1", a.port), partial(Handler, directory=a.root))
    print(f"officespace on 127.0.0.1:{a.port} serving {a.root}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
