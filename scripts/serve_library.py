"""Serve only the private card site and content-addressed PDFs on the local loopback interface."""
from __future__ import annotations

import argparse
import re
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

LIBRARY = Path(__file__).resolve().parents[1] / "private-library"


class LibraryHandler(SimpleHTTPRequestHandler):
    def list_directory(self, path):
        self.send_error(404)
        return None

    def send_head(self):
        if self.headers.get("Host", "").split(":")[0].lower() not in {"localhost", "127.0.0.1"}:
            self.send_error(403)
            return None
        return super().send_head()

    def translate_path(self, path):
        route = unquote(urlsplit(path).path)
        if route.startswith("/replay/"):
            area, route = "replay", route[7:]
        else:
            area = "daily"
        root = LIBRARY / area / "site"
        if route in {"/recovery/", "/recovery/index.html"}:
            return str(LIBRARY / "preview/index.html")
        if area == "daily" and not (root / "index.html").is_file():
            root = LIBRARY.parent / "docs"
        match = re.fullmatch(r"/pdf/([a-f0-9]{64})\.pdf", route)
        if match:
            hits = list((LIBRARY / "papers").glob("*/" + match[1] + ".pdf"))
            if hits and hits[0].resolve().is_relative_to((LIBRARY / "papers").resolve()):
                return str(hits[0])
        candidate = (root / route.lstrip("/")).resolve()
        if not candidate.is_relative_to(root.resolve()) or any(part.startswith(".") for part in Path(route).parts):
            return str(root / ".unavailable")
        return str(candidate)

    def end_headers(self):
        self.send_header("Cache-Control", "private, no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        super().end_headers()

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--port", type=int, default=8771)
    a = p.parse_args()
    ThreadingHTTPServer(("127.0.0.1", a.port), LibraryHandler).serve_forever()
