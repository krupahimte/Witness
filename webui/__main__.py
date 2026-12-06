"""Serve the Investigations list and Investigation Detail pages for a folder of Witness run folders.

    uv run python -m webui --runs runs/ [--port 8765]

Read-only, standard library only, bound to 127.0.0.1. It serves nothing but
the run folders' known files and its own static assets.
"""

import argparse
import mimetypes
from functools import lru_cache
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from webui.data import DOCUMENTS, list_folders, load
from webui.listing import FILTERS, render_list
from webui.page import render

STATIC = Path(__file__).resolve().parent / "static"


def summary(folder: Path) -> tuple[str, str, str]:
    inv = load(folder)
    verdict = inv.verdict["verdict"] if inv.verdict else ("running" if inv.status == "running" else "none")
    return inv.folder, inv.test_id or inv.folder, verdict


@lru_cache(maxsize=1)
def static_files() -> dict[str, Path]:
    return {p.relative_to(STATIC).as_posix(): p for p in STATIC.rglob("*") if p.is_file()}


def make_handler(root: Path):
    class Handler(BaseHTTPRequestHandler):
        server_version = "WitnessUI"

        def log_message(self, fmt, *args):  # quiet: one line per request is noise here
            pass

        def send(self, status: int, body: bytes, kind: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy",
                             "default-src 'self'; style-src 'self'; script-src 'self'; img-src 'self' data:")
            self.end_headers()
            self.wfile.write(body)

        def text(self, status: int, message: str) -> None:
            self.send(status, message.encode("utf-8"), "text/plain; charset=utf-8")

        def do_GET(self) -> None:
            path = unquote(urlsplit(self.path).path)
            parts = [p for p in path.split("/") if p]
            folders = {f.name: f for f in list_folders(root)}

            if not parts:
                query = parse_qs(urlsplit(self.path).query)
                active = (query.get("verdict") or ["all"])[0]
                if active not in dict(FILTERS):
                    active = "all"
                html = render_list([load(f) for f in folders.values()], active, str(root))
                return self.send(HTTPStatus.OK, html.encode("utf-8"), "text/html; charset=utf-8")

            if parts[0] == "static" and len(parts) > 1:
                file = static_files().get("/".join(parts[1:]))
                if not file:
                    return self.text(HTTPStatus.NOT_FOUND, "Not found.")
                kind = mimetypes.guess_type(file.name)[0] or "application/octet-stream"
                if file.suffix == ".woff2":
                    kind = "font/woff2"
                elif kind.startswith("text/") or file.suffix == ".js":
                    kind += "; charset=utf-8"
                return self.send(HTTPStatus.OK, file.read_bytes(), kind)

            if parts[0] == "investigation" and len(parts) >= 2 and parts[1] in folders:
                folder = folders[parts[1]]
                if len(parts) == 2:
                    if not path.endswith("/"):
                        self.send_response(HTTPStatus.MOVED_PERMANENTLY)
                        self.send_header("Location", f"/investigation/{parts[1]}/")
                        self.end_headers()
                        return None
                    others = [summary(f) for f in folders.values()]
                    html = render(load(folder), others)
                    return self.send(HTTPStatus.OK, html.encode("utf-8"), "text/html; charset=utf-8")
                if len(parts) == 4 and parts[2] == "file" and parts[3] in DOCUMENTS:
                    doc = folder / parts[3]
                    if doc.is_file():
                        return self.send(HTTPStatus.OK, doc.read_bytes(), "text/plain; charset=utf-8")
            return self.text(HTTPStatus.NOT_FOUND, "Not found.")

    return Handler


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m webui", description=__doc__.splitlines()[0])
    parser.add_argument("--runs", type=Path, default=Path("runs"), help="folder of run folders")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args(argv)
    server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(args.runs.resolve()))
    print(f"Witness UI on http://127.0.0.1:{args.port}/  (runs: {args.runs.resolve()})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
