"""Serve the Witness web UI for a folder of Witness run folders.

    uv run python -m webui --runs runs/ [--port 8765] [--demo demo-out] [--records DIR ...]

Bound to 127.0.0.1, standard library only. Pages read the run folders. Actions
(start an investigation, build or run the demo) run the same CLI a person would,
need the token this server made at start, and are written to the web UI's own
audit log as `person (web)`. Approving a quarantine stays in `python -m witness.pr`.
"""

import argparse
import mimetypes
from functools import lru_cache
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlsplit

from webui import actions
from webui.actions import Gate, Jobs, Options
from webui.data import DOCUMENTS, list_folders, load
from webui.listing import FILTERS, render_list
from webui.page import render
from webui.tools import (allowlist_page, demo_page, diff_page, job_page, quarantines_page,
                         start_page)

STATIC = Path(__file__).resolve().parent / "static"
MAX_BODY = 64 * 1024
SHA = set("0123456789abcdef")


def summary(folder: Path) -> tuple[str, str, str]:
    inv = load(folder)
    if inv.command_check:
        return inv.folder, "command check", "check"
    verdict = inv.verdict["verdict"] if inv.verdict else ("running" if inv.status == "running" else "none")
    return inv.folder, inv.test_id or inv.folder, verdict


@lru_cache(maxsize=1)
def static_files() -> dict[str, Path]:
    return {p.relative_to(STATIC).as_posix(): p for p in STATIC.rglob("*") if p.is_file()}


def make_handler(root: Path, gate: Gate, demo: Path, record_dirs: list[Path]):
    jobs = Jobs(root)

    class Handler(BaseHTTPRequestHandler):
        server_version = "WitnessUI"

        def log_message(self, fmt, *args):  # quiet: one line per request is noise here
            pass

        def send(self, status: int, body: bytes, kind: str, headers: dict | None = None) -> None:
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy",
                             "default-src 'self'; style-src 'self'; script-src 'self'; "
                             "img-src 'self' data:; form-action 'self'; frame-ancestors 'none'")
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def html(self, page: str, status: int = HTTPStatus.OK, headers: dict | None = None) -> None:
            self.send(status, page.encode("utf-8"), "text/html; charset=utf-8", headers)

        def text(self, status: int, message: str) -> None:
            self.send(status, message.encode("utf-8"), "text/plain; charset=utf-8")

        def redirect(self, where: str, status: int = HTTPStatus.SEE_OTHER) -> None:
            self.send_response(status)
            self.send_header("Location", where)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def records(self):
            return actions.find_records([demo / "records", *record_dirs])

        def invs(self):
            return [load(f) for f in list_folders(root)]

        def demo_repo(self) -> Path | None:
            return demo / "repo" if (demo / "repo" / ".git").exists() else None

        # ---- GET: reads only ----------------------------------------------------------

        def do_GET(self) -> None:
            if not gate.host_ok(self.headers.get("Host")):
                return self.text(HTTPStatus.MISDIRECTED_REQUEST, "Unknown host.")
            url = urlsplit(self.path)
            path = unquote(url.path)
            parts = [p for p in path.split("/") if p]
            folders = {f.name: f for f in list_folders(root)}

            if not parts:
                active = (parse_qs(url.query).get("verdict") or ["all"])[0]
                if active not in dict(FILTERS):
                    active = "all"
                return self.html(render_list([load(f) for f in folders.values()], active, str(root)))

            if parts == ["quarantines"]:
                return self.html(quarantines_page(self.invs(), actions.today().date()))
            if parts == ["start"]:
                return self.html(start_page(gate.token, self.records(), self.demo_repo(), root))
            if parts == ["demo"]:
                return self.html(demo_page(gate.token, demo, self.invs(), jobs.running()))
            if parts == ["allowlist"]:
                return self.html(allowlist_page(gate.token))
            if len(parts) == 2 and parts[0] == "jobs":
                job = jobs.get(parts[1])
                if not job:
                    return self.text(HTTPStatus.NOT_FOUND,
                                     "No such job. Jobs are forgotten when the server restarts.")
                folder = jobs.find_folder(job)
                if folder and (job.kind == "triage" or job.exit_code is not None):
                    return self.redirect(f"/investigation/{quote(folder)}/")
                refresh = {"Refresh": "2"} if job.exit_code is None else None
                return self.html(job_page(job), headers=refresh)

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
                        return self.redirect(f"/investigation/{parts[1]}/", HTTPStatus.MOVED_PERMANENTLY)
                    inv = load(folder)
                    others = [summary(f) for f in folders.values()]
                    repo = actions.repo_for(root, demo, inv.folder, inv.repo)
                    return self.html(render(inv, others, repo_known=repo is not None))
                if len(parts) == 4 and parts[2] == "file" and parts[3] in DOCUMENTS:
                    doc = folder / parts[3]
                    if doc.is_file():
                        return self.send(HTTPStatus.OK, doc.read_bytes(), "text/plain; charset=utf-8")
                if len(parts) == 4 and parts[2] == "diff" and len(parts[3]) == 40 and set(parts[3]) <= SHA:
                    inv = load(folder)
                    repo = actions.repo_for(root, demo, inv.folder, inv.repo)
                    text, error = None, None
                    if not repo:
                        error = "The repo checkout for this run is not known to this server."
                    elif not (inv.commit and inv.last_green):
                        error = "The run does not record both the failing and the last good commit."
                    else:
                        try:
                            text = actions.commit_diff(repo, inv.commit, inv.last_green, parts[3])
                        except Exception as problem:  # git missing, commit gone, not in window
                            error = f"The diff could not be read: {problem}"
                    return self.html(diff_page(inv, parts[3], text, error))
            return self.text(HTTPStatus.NOT_FOUND, "Not found.")

        # ---- POST: actions, each needing the token --------------------------------------

        def do_POST(self) -> None:
            if not gate.host_ok(self.headers.get("Host")):
                return self.text(HTTPStatus.MISDIRECTED_REQUEST, "Unknown host.")
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = -1
            if not 0 <= length <= MAX_BODY:
                return self.text(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "Request too large.")
            kind = (self.headers.get("Content-Type") or "").split(";")[0].strip()
            if kind != "application/x-www-form-urlencoded":
                return self.text(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "Forms only.")
            raw = self.rfile.read(length).decode("utf-8", errors="replace")
            form = {k: v[-1] for k, v in parse_qs(raw, keep_blank_values=True).items()}
            if not gate.action_ok(form.get("token"), self.headers.get("Origin")):
                return self.text(HTTPStatus.FORBIDDEN,
                                 "Refused: this request did not come from a page this server made. "
                                 "Reload the page and try again.")
            path = urlsplit(self.path).path

            if path == "/allowlist":
                return self.html(allowlist_page(gate.token, actions.check_command(form.get("cmd", "")[:2000])))

            if path == "/start":
                records = {c.key: c for c in self.records()}
                choice = records.get(form.get("record", ""))
                try:
                    spend = int(form.get("max_spend") or 60)
                except ValueError:
                    spend = -1
                o = Options(llm=form.get("llm") == "on", llm_explain=form.get("llm_explain") == "on",
                            agent_model=form.get("agent_model", "").strip(),
                            rerank=form.get("rerank") == "on", max_spend=spend,
                            attribution=form.get("attribution") == "on",
                            python=form.get("python", "").strip())
                problems = actions.validate(o, form.get("repo", "").strip())
                if not choice:
                    problems.insert(0, "Choose a failure record from the list.")
                if problems:
                    return self.html(start_page(gate.token, list(records.values()), self.demo_repo(),
                                                root, form, problems), HTTPStatus.UNPROCESSABLE_ENTITY)
                repo = Path(form["repo"].strip()).expanduser().resolve()
                argv = actions.triage_argv(actions.record_file(root, choice), repo, root, o)
                job = jobs.start("triage", f"Investigating {choice.record.test_id.split('::')[-1]}",
                                 argv, "start an investigation from the web UI",
                                 failure_id=choice.record.failure_id, repo=repo)
                return self.redirect(f"/jobs/{job.id}/")

            if path == "/demo/build":
                if actions.demo_state(demo) != "empty" or any(j.kind == "demo-build" for j in jobs.running()):
                    return self.redirect("/demo")
                job = jobs.start("demo-build", "Building the demo repo", actions.demo_argv(demo),
                                 "build the synthetic demo repo")
                return self.redirect(f"/jobs/{job.id}/")

            if path == "/demo/run":
                case = form.get("case", "")
                if case == "case4-delete":
                    job = jobs.start("propose", "Demo case 4: blocked delete", actions.propose_argv(root),
                                     "demo case 4: show the allowlist refusing a delete")
                    return self.redirect(f"/jobs/{job.id}/")
                record = demo / "records" / f"{case}.json"
                if case not in actions.DEMO_CASES or not record.is_file():
                    return self.redirect("/demo")
                repo = demo / "repo"
                rec = actions.FailureRecord.model_validate_json(record.read_text(encoding="utf-8"))
                argv = actions.triage_argv(record, repo, root, Options())
                job = jobs.start("triage", f"Demo case {case[4]}: {actions.DEMO_CASES[case][0]}", argv,
                                 f"demo {case}", failure_id=rec.failure_id, repo=repo)
                return self.redirect(f"/jobs/{job.id}/")

            return self.text(HTTPStatus.NOT_FOUND, "Not found.")

    return Handler


def serve(root: Path, port: int, demo: Path, record_dirs: list[Path]) -> ThreadingHTTPServer:
    """A server bound to 127.0.0.1 only. Port 0 picks a free port (used by the tests)."""
    root.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer(("127.0.0.1", port), BaseHTTPRequestHandler)
    real = server.server_address[1]
    server.RequestHandlerClass = make_handler(root, Gate(real), demo, record_dirs)
    return server


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m webui", description=__doc__.splitlines()[0])
    parser.add_argument("--runs", type=Path, default=Path("runs"), help="folder of run folders")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--demo", type=Path, default=Path("demo-out"),
                        help="where the demo repo is, or will be built")
    parser.add_argument("--records", type=Path, action="append", default=[],
                        help="a folder of FailureRecord .json/.jsonl files (repeatable)")
    args = parser.parse_args(argv)
    root = args.runs.resolve()
    server = serve(root, args.port, args.demo.resolve(), [d.resolve() for d in args.records])
    print(f"Witness UI on http://127.0.0.1:{server.server_address[1]}/  (runs: {root})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
