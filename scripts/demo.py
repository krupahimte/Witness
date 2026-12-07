"""One-command Witness demo. Run through scripts/demo.ps1 (Windows) or scripts/demo.sh (Linux).

    uv run python scripts/demo.py [--no-serve] [--port 8765]

Steps (no SIE calls, no credits: every command uses its no-model default):
  1. C001, a natural Freezegun failure: `python -m witness triage --replay` of the
     saved run in fixtures/person_b/C001-saved-run (no tests are run).
  2. SYNTHETIC cases from demo/make_demo.py: a local repo is built and the agent
     really runs pytest on it (case 1 regression, case 2 flake, case 4 blocked delete).
  3. The web UI serves every run folder in runs/demo.

Only runs/demo and runs/demo-src (gitignored) are deleted and rebuilt.
"""

import argparse
import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUNS = ROOT / "runs" / "demo"
SRC = ROOT / "runs" / "demo-src"
EPISODE = ROOT / "fixtures" / "person_b" / "freezegun-C001-episode.jsonl"
SAVED = ROOT / "fixtures" / "person_b" / "C001-saved-run"
PY = sys.executable


def banner(text: str) -> None:
    print(f"\n=== {text} ===", flush=True)


def run(args: list[str], *, quiet: bool = False, check: bool = True) -> subprocess.CompletedProcess:
    """Run a Witness command from the repo root. quiet: keep only the last lines."""
    print("$ python " + " ".join(args), flush=True)
    done = subprocess.run([PY, *args], cwd=ROOT, text=True, encoding="utf-8",
                          errors="replace", capture_output=True)
    out = (done.stdout + done.stderr).rstrip()
    lines = out.splitlines()
    print("\n".join(lines[-4:] if quiet else lines), flush=True)
    if check and done.returncode != 0:
        raise SystemExit(f"demo stopped: the command above exited with {done.returncode}")
    return done


def remove(path: Path) -> None:
    if path.parent != ROOT / "runs" or path.name not in ("demo", "demo-src"):
        raise SystemExit(f"refusing to delete {path}")
    def writable(func, p, _exc):  # git object files are read-only on Windows
        os.chmod(p, stat.S_IWRITE)
        func(p)
    if path.exists():
        shutil.rmtree(path, onerror=writable)


def folders() -> list[Path]:
    return sorted(p for p in RUNS.iterdir() if p.is_dir() and p.name != "web-actions")


def report(folder: Path) -> dict:
    path = folder / "agent_report.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def summary() -> None:
    banner("Run folders in runs/demo (open them in the web UI)")
    for folder in folders():
        rep, recipe, triage = (report(folder), folder / "recipe.json", folder / "triage.json")
        verdict = (rep.get("verdict") or {}).get("verdict")
        test = rep.get("test_id")
        what = rep.get("outcome")
        if triage.exists():
            data = json.loads(recipe.read_text(encoding="utf-8"))
            verdict, test = data["verdict"]["verdict"], data["test_id"]
            pred = json.loads((folder / "prediction.json").read_text(encoding="utf-8"))
            what = f"{pred['action']} (B triage, replay, {pred['cost']['reruns']} saved reruns)"
        elif not rep:
            what, verdict, test = "command check (agent propose)", "-", "-"
        print(f"  {folder.name}  {verdict or '-':<10} {what or '-':<45} {test or ''}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="scripts/demo.py")
    parser.add_argument("--no-serve", action="store_true", help="do not start the web UI")
    parser.add_argument("--port", type=int, default=8765)
    options = parser.parse_args(argv)

    for path in (RUNS, SRC):
        remove(path)
    RUNS.mkdir(parents=True)

    banner("1. C001 (natural Freezegun failure): B triage, replay of a saved run, no reruns")
    run(["-m", "witness", "triage", "--method", "no_model_triage", "--backend", "none",
         "--episode", str(EPISODE), "--replay", str(SAVED), "--runs", str(RUNS),
         "--config-id", "demo-c001-replay"])

    banner("2. SYNTHETIC demo repo and failure records (demo/make_demo.py)")
    run(["-m", "demo.make_demo", "--out", str(SRC)], quiet=True)
    repo, records = SRC / "repo", SRC / "records"

    for case in ("case1-regression", "case2-flake"):
        banner(f"3. Agent triage, {case} (SYNTHETIC; runs pytest locally, no model)")
        before = set(folders())
        run(["-m", "witness.agent", "triage", "--record", str(records / f"{case}.json"),
             "--repo", str(repo), "--runs", str(RUNS)], quiet=True)
        (new,) = set(folders()) - before
        if case == "case2-flake":
            if report(new).get("outcome") == "quarantine_proposal":
                banner("4. Local quarantine PR branch for case 2 (prepare only: no approve, no push)")
                run(["-m", "witness.pr", "prepare", "--run", str(new), "--repo", str(repo),
                     "--owner", "@demo", "--issue", "#1"], check=False)
            else:
                print("case 2 did not prove a flake this time (it is random; about 2 in 100). "
                      "No PR branch is prepared.")

    banner("5. Blocked delete (case 4): denied by the allowlist before any model")
    run(["-m", "witness.agent", "propose", "--runs", str(RUNS), "--purpose",
         "remove the flaky test", "--", "rm", "tests/test_cache.py"], check=False)

    summary()
    if options.no_serve:
        print(f"\nweb UI not started. Start it with:\n  uv run python -m webui --runs runs/demo "
              f"--demo runs/demo-src --records runs/demo-src/records --port {options.port}")
        return 0
    banner(f"Web UI: open http://127.0.0.1:{options.port}/  (Ctrl+C to stop)")
    try:
        return subprocess.call([PY, "-m", "webui", "--runs", str(RUNS), "--demo", str(SRC),
                                "--records", str(records), "--port", str(options.port)],
                               cwd=ROOT)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
