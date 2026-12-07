"""scripts/export_static.py: sanitizing, the privacy scan, relative links, and a full export."""

import importlib.util
import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures" / "webui"
spec = importlib.util.spec_from_file_location("export_static", ROOT / "scripts" / "export_static.py")
export_static = importlib.util.module_from_spec(spec)
spec.loader.exec_module(export_static)


def test_sanitize_replaces_every_spelling_of_a_path_and_a_name():
    pairs = [(r"C:\Users\Jane Doe", "[home]")]
    text = ("rootdir: C:\\Users\\Jane Doe\\tmp | c:/users/jane doe/x | "
            '"C:\\\\Users\\\\Jane Doe\\\\y" | by Jane')
    out = export_static.sanitize(text, pairs, ["Jane Doe", "Jane"])
    assert "Jane" not in out and "Users" not in out
    assert out.count("[home]") == 3 and "by [user]" in out


def test_sanitize_replaces_other_users_home_folders():
    text = (r"rootdir: C:\Users\admin1\AppData\x | C:\\Users\\Jo Ann\\y | "
            "/home/runner/work | /Users/kim/z | /usr/home/x")
    out = export_static.sanitize(text, [], [])
    assert out == (r"rootdir: [home]\AppData\x | [home]\\y | "
                   "[home]/work | [home]/z | /usr/home/x")


def test_scan_finds_paths_and_secrets_but_allows_the_recipe_worktree(tmp_path):
    (tmp_path / "a.html").write_text(
        "D:\\private\\x  sk-abcdefghijklmnopqrstu  /tmp/witness-repro  /home/someone", "utf-8")
    (tmp_path / "f.woff2").write_bytes(b"C:\\ignored")
    found = export_static.scan(tmp_path, ["Jane"])
    assert len(found) == 3
    assert not any("witness-repro" in f.split("...")[0] for f in found)


@pytest.mark.parametrize(("where", "href", "want"), [
    ("investigation/f/index.html", "/static/app.css", "../../static/app.css"),
    ("investigation/f/index.html", "/", "../../index.html"),
    ("investigation/f/index.html", "/?verdict=flake", "../../verdict-flake.html"),
    ("investigation/f/index.html", "/quarantines", "../../quarantines/index.html"),
    ("investigation/f/index.html", "file/recipe.md", "file/recipe.md.txt"),
    ("investigation/f/index.html", "diff/abc", "diff/abc/index.html"),
    ("investigation/f/index.html", "#run-1", "#run-1"),
    ("investigation/f/diff/abc/index.html", "../../", "../../index.html"),
    ("quarantines/index.html", "/investigation/f/file/proposal.md",
     "../investigation/f/file/proposal.md.txt"),
    ("index.html", "/investigation/f/#runs", "investigation/f/index.html#runs"),
])
def test_links_become_relative_to_the_exported_file(where, href, want):
    page = export_static.rewrite_links(f'<a href="{href}">x</a>', where)
    assert page == f'<a href="{want}">x</a>'


def finished_runs(tmp_path: Path) -> Path:
    runs = tmp_path / "runs"
    for folder in FIXTURES.iterdir():
        if folder.is_dir() and not folder.name.endswith("running0"):
            shutil.copytree(folder, runs / folder.name)
    return runs


def test_export_of_saved_runs_has_no_broken_links(tmp_path):
    out = export_static.export(finished_runs(tmp_path), tmp_path / "no-demo", tmp_path / "site")
    assert (out / "index.html").is_file() and (out / "static" / "app.css").is_file()
    assert export_static.broken_links(out) == []
    assert "Matches: 0" in (out / "PRIVACY-SCAN.txt").read_text("utf-8")
    pages = list((out / "investigation").glob("*/index.html"))
    assert len(pages) == 4
    for page in out.rglob("*.html"):
        text = page.read_text("utf-8")
        assert 'href="/' not in text and 'src="/' not in text and "data-live" not in text
    export_static.export(finished_runs(tmp_path / "again"), tmp_path / "no-demo", out)  # replaces


def test_export_refuses_a_running_investigation(tmp_path):
    runs = finished_runs(tmp_path)
    running = next(f for f in FIXTURES.iterdir() if f.name.endswith("running0"))
    shutil.copytree(running, runs / running.name)
    with pytest.raises(SystemExit, match="still running"):
        export_static.export(runs, tmp_path / "no-demo", tmp_path / "site")
    assert not (tmp_path / "site").exists()


def test_export_never_replaces_a_folder_it_did_not_make(tmp_path):
    (tmp_path / "site").mkdir()
    (tmp_path / "site" / "keep.txt").write_text("x", "utf-8")
    with pytest.raises(SystemExit, match="refusing"):
        export_static.export(finished_runs(tmp_path), tmp_path / "no-demo", tmp_path / "site")
    assert (tmp_path / "site" / "keep.txt").is_file()
