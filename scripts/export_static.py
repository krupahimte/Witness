"""Export the Witness web UI as a static site, for public hosting (e.g. Netlify Drop).

    uv run python scripts/export_static.py [--skip-demo] [--runs runs/demo]
                                           [--demo runs/demo-src] [--out site]

1. Runs scripts/demo.py --no-serve (rebuilds runs/demo; no SIE calls), unless --skip-demo.
2. Renders every read-only page with the web UI's own functions (no server, no
   changes to webui/): the list (one page per verdict filter), quarantines, each
   investigation, its documents (as .txt) and its suspect-commit diffs. Pages that
   run commands (start, demo, allowlist) become a stub that says so.
3. Replaces local paths, the user name and the host name in the rendered text.
   The run files are read as they are and never changed (the audit hash chain
   still checks).
4. Makes every link relative, so the site works under any path and from disk.
5. Checks every link and scans every file for paths, names and secrets. If either
   check fails, nothing is written to --out.
"""

import argparse
import getpass
import html
import os
import posixpath
import re
import shutil
import socket
import subprocess
import sys
import tempfile
from collections.abc import Iterable
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from webui import actions  # noqa: E402
from webui.__main__ import STATIC  # noqa: E402
from webui.data import DOCUMENTS, list_folders, load  # noqa: E402
from webui.listing import FILTERS, render_list  # noqa: E402
from webui.page import e, render  # noqa: E402
from webui.shell import shell  # noqa: E402
from webui.tools import diff_page, quarantines_page  # noqa: E402

MARKER = ".witness-static-export"
NOTE = ('<p class="note">Static export: local paths, the user name and the host name were '
        'replaced with [repo], [home], [tmp], [user] and [host]. The run files themselves '
        'are unchanged.</p>')
STUBS = {"start": "Start an investigation", "demo": "Demo", "allowlist": "Allowlist check"}
HEADERS = """/*
  Content-Security-Policy: default-src 'self'; style-src 'self'; script-src 'self'; img-src 'self' data:; form-action 'self'; frame-ancestors 'none'
  X-Content-Type-Options: nosniff
  X-Frame-Options: DENY
  Referrer-Policy: no-referrer
"""
LINK = re.compile(r'\b(href|src|action)="([^"]*)"')
SECRETS = [r"SIE_API_KEY", r"sk-[A-Za-z0-9]{16,}", r"ghp_\w{20,}", r"github_pat_",
           r"Bearer\s+\S{10,}", r"api[_-]?key\s*[:=]", r"-----BEGIN"]
# /tmp/witness-repro is the fixed folder name in every reproduction recipe (witness/repro.py),
# an instruction to the reader, not a path on this machine; any other /tmp/ path fails.
PATHS = [r"\b[A-Za-z]:[\\/]", r"/home/\w", r"/Users/\w", r"/tmp/(?!witness-repro\b)",
         r"/var/folders/", r"witness-private"]


# ---- what counts as private on this machine ----------------------------------------------------


def _git_email() -> str | None:
    try:
        out = subprocess.run(["git", "config", "user.email"], cwd=ROOT, capture_output=True,
                             text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    return out or None


def private_values() -> tuple[list[tuple[str, str]], list[str]]:
    """(path prefix, placeholder) pairs, longest first, and words to replace and scan for."""
    temp = tempfile.gettempdir()
    paths = {str(ROOT): "[repo]", temp: "[tmp]", os.path.realpath(temp): "[tmp]",
             str(Path.home()): "[home]"}
    pairs = sorted(((p, r) for p, r in paths.items() if len(p) > 3),
                   key=lambda pair: len(pair[0]), reverse=True)
    words = {getpass.getuser(), Path.home().name, socket.gethostname(),
             *Path.home().name.split()}
    if os.environ.get("SIE_API_KEY"):
        words.add(os.environ["SIE_API_KEY"])
    if email := _git_email():
        words.add(email)
    return pairs, sorted((w for w in words if w and len(w) >= 3), key=len, reverse=True)


def _spellings(path: str) -> list[str]:
    """A path as it may appear in a page: either separator, or JSON-escaped."""
    back, fwd = path.replace("/", "\\"), path.replace("\\", "/")
    return list(dict.fromkeys([back.replace("\\", "\\\\"), back, fwd]))


def sanitize(text: str, pairs: list[tuple[str, str]], words: list[str]) -> str:
    for path, placeholder in pairs:
        for spelled in _spellings(path):
            text = re.sub(re.escape(spelled), placeholder, text, flags=re.IGNORECASE)
    # Any user's home folder, from runs made on other machines (single or doubled backslashes).
    # The name may hold spaces ("Jane Doe"), so it runs to the next separator.
    text = re.sub(r"\b[A-Za-z]:(\\{1,2}|/)Users\1[^\\/\"'<>\r\n]+", "[home]",
                  text, flags=re.IGNORECASE)
    text = re.sub(r"(?<![\w.])/(home|Users)/[^/\s\"'<>]+", "[home]", text)
    host = socket.gethostname().lower()
    for word in words:
        text = re.sub(re.escape(word), "[host]" if word.lower() == host else "[user]", text,
                      flags=re.IGNORECASE)
    return text


def scan(out: Path, words: list[str]) -> list[str]:
    """Every match of a private value, path or secret pattern in the exported files."""
    found = []
    for file in sorted(out.rglob("*")):
        if file.is_file() and file.suffix != ".woff2":
            found += scan_one(out, file.relative_to(out).as_posix(), words)
    return found


def scan_one(out: Path, name: str, words: list[str]) -> list[str]:
    text = (out / name).read_text(encoding="utf-8", errors="replace")
    found = []
    for pattern in [re.escape(w) for w in words] + PATHS + SECRETS:
        for match in re.finditer(pattern, text, flags=re.IGNORECASE):
            start = max(0, match.start() - 40)
            found.append(f"{name}: /{pattern}/ ...{text[start:match.end() + 40]!r}...")
    return found


# ---- links -----------------------------------------------------------------------------------


def static_target(target: str, query: str) -> str:
    """The exported file for a server path (no leading slash)."""
    if target == "" and query.startswith("verdict="):
        key = query.split("=", 1)[1]
        return f"verdict-{key}.html" if key != "all" else "index.html"
    if target == "" or target.endswith("/"):
        return target + "index.html"
    parts = target.split("/")
    if parts[0] == "static":
        return target
    if len(parts) >= 2 and parts[-2] == "file":
        return target + ".txt"
    return target + "/index.html"  # diff/<sha>, quarantines, start, demo, allowlist


def rewrite_links(page: str, where: str) -> str:
    """Make every link in a page at site path `where` (e.g. investigation/x/index.html) relative."""
    here = posixpath.dirname(where)

    def fix(match: re.Match) -> str:
        attr, raw = match.group(1), html.unescape(match.group(2))
        if raw.startswith(("#", "http:", "https:", "mailto:", "data:")) or not raw:
            return match.group(0)
        url, _, fragment = raw.partition("#")
        path, _, query = url.partition("?")
        if path.startswith("/"):
            target = path.lstrip("/")
        else:
            joined = posixpath.normpath(posixpath.join(here, path)) if path else here
            target = "" if joined == "." else joined + ("/" if path.endswith("/") or not path
                                                        else "")
        file = static_target(target, query)
        rel = posixpath.relpath(file, here or ".")
        return f'{attr}="{e(rel + ("#" + fragment if fragment else ""))}"'

    return LINK.sub(fix, page)


def broken_links(out: Path) -> list[str]:
    """Links in exported pages whose file, or #anchor, does not exist."""
    ids: dict[Path, set[str]] = {}

    def anchors(file: Path) -> set[str]:
        if file not in ids:
            text = file.read_text(encoding="utf-8", errors="replace")
            ids[file] = set(re.findall(r'\bid="([^"]+)"', text))
        return ids[file]

    broken = []
    for page in sorted(out.rglob("*.html")):
        for _, raw in LINK.findall(page.read_text(encoding="utf-8")):
            raw = html.unescape(raw)
            if raw.startswith(("http:", "https:", "mailto:", "data:")):
                continue
            url, _, fragment = raw.partition("#")
            target = (page.parent / url).resolve() if url else page.resolve()
            if not target.is_file() or out.resolve() not in target.parents:
                broken.append(f"{page.relative_to(out).as_posix()} -> {raw}")
            elif fragment and target.suffix == ".html" and fragment not in anchors(target):
                broken.append(f"{page.relative_to(out).as_posix()} -> {raw} (no such anchor)")
    css = out / "static" / "app.css"
    if css.is_file():
        for ref in re.findall(r"url\(([^)]+)\)", css.read_text(encoding="utf-8")):
            if not ref.startswith("data:") and not (css.parent / ref.strip("'\"")).is_file():
                broken.append(f"static/app.css -> {ref}")
    return broken


# ---- export ----------------------------------------------------------------------------------


def pages(runs: Path, demo: Path) -> Iterable[tuple[str, str]]:
    """(site path, content) for every exported file, before sanitizing."""
    folders = {f.name: f for f in list_folders(runs)}
    invs = [load(f) for f in folders.values()]
    running = [i.folder for i in invs if i.status == "running"]
    if running:
        raise SystemExit(f"export stopped: still running: {', '.join(running)}")
    for key, _ in FILTERS:
        name = "index.html" if key == "all" else f"verdict-{key}.html"
        yield name, render_list(invs, key, "runs/demo")
    yield "quarantines/index.html", quarantines_page(invs, actions.today().date())
    for slug, title in STUBS.items():
        yield f"{slug}/index.html", shell(title, f"/{slug}", f"""
  <header class="head"><h1>{e(title)}</h1></header>
  <section class="board"><p class="empty">This page runs commands, so it only works in the
  local web UI. Run <code>scripts/demo.ps1</code> (Windows) or <code>scripts/demo.sh</code>
  (Linux) from the Witness repo and open http://127.0.0.1:8765/.</p></section>""")
    others = [(i.folder, "command check", "check") if i.command_check else
              (i.folder, i.test_id or i.folder,
               i.verdict["verdict"] if i.verdict else ("running" if i.status == "running" else "none"))
              for i in invs]
    for inv in invs:
        base = f"investigation/{inv.folder}"
        repo = actions.repo_for(runs, demo, inv.folder, inv.repo)
        yield f"{base}/index.html", render(inv, others, repo_known=repo is not None)
        for doc in DOCUMENTS:
            if (folders[inv.folder] / doc).is_file():
                yield f"{base}/file/{doc}.txt", (folders[inv.folder] / doc).read_text(encoding="utf-8")
        for sus in (inv.suspects or {}).get("suspects", []) if repo else []:
            sha = sus["commit"]
            text, error = None, None
            try:
                text = actions.commit_diff(repo, inv.commit, inv.last_green, sha)
            except Exception as problem:  # same message the server shows
                error = f"The diff could not be read: {problem}"
            yield f"{base}/diff/{sha}/index.html", diff_page(inv, sha, text, error)


def export(runs: Path, demo: Path, out: Path) -> Path:
    if out.exists() and not (out / MARKER).exists():
        raise SystemExit(f"refusing to replace {out}: it was not made by this script")
    pairs, words = private_values()
    build = Path(tempfile.mkdtemp(prefix="witness-site-", dir=out.parent))
    try:
        written = 0
        for where, content in pages(runs, demo):
            if where.endswith(".html"):
                content = rewrite_links(content, where).replace("</main>", NOTE + "\n</main>", 1)
            content = sanitize(content, pairs, words)
            file = build / where
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(content, encoding="utf-8", newline="\n")
            written += 1
        shutil.copytree(STATIC, build / "static")
        (build / "_headers").write_text(HEADERS, encoding="utf-8", newline="\n")
        (build / MARKER).write_text("made by scripts/export_static.py\n", encoding="utf-8")

        broken = broken_links(build)
        found = scan(build, words)
        files = sum(1 for f in build.rglob("*") if f.is_file())
        (build / "PRIVACY-SCAN.txt").write_text(
            f"Privacy scan of this export: {files} files (fonts skipped).\n"
            f"Checked for: this machine's user name, home folder, host name and git email "
            f"({len(words)} values); drive paths; home and temp folders; private folder names; "
            f"API key, token and private key patterns ({len(PATHS) + len(SECRETS)} patterns, "
            f"listed in scripts/export_static.py).\n"
            f"Matches: {len(found)}\n", encoding="utf-8", newline="\n")
        print(f"pages and documents written: {written}; files in site: {files + 1}")
        print(f"broken links: {len(broken)}")
        for b in broken:
            print(f"  BROKEN {b}")
        print(f"privacy scan matches: {len(found)}")
        for f in found:
            print(f"  FOUND {f}")
        found += scan_one(build, "PRIVACY-SCAN.txt", words)
        if broken or found:
            raise SystemExit("export failed: nothing was written to " + str(out))
        if out.exists():
            shutil.rmtree(out)
        build.rename(out)
        return out
    finally:
        if build.exists():
            shutil.rmtree(build, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="scripts/export_static.py")
    parser.add_argument("--skip-demo", action="store_true", help="use the existing runs as they are")
    parser.add_argument("--runs", type=Path, default=ROOT / "runs" / "demo")
    parser.add_argument("--demo", type=Path, default=ROOT / "runs" / "demo-src")
    parser.add_argument("--out", type=Path, default=ROOT / "site")
    options = parser.parse_args(argv)
    if not options.skip_demo:
        code = subprocess.call([sys.executable, str(ROOT / "scripts" / "demo.py"), "--no-serve"],
                               cwd=ROOT)
        if code:
            raise SystemExit(f"demo failed with exit code {code}")
    out = export(options.runs.resolve(), options.demo.resolve(), options.out.resolve())
    print(f"\nstatic site: {out}\nPublish: drag this folder onto https://app.netlify.com/drop")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
