"""Start a command, enforce a time limit, and stop everything it started."""

import os
import signal
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

TAIL_BYTES = 4000


@dataclass(frozen=True)
class ProcessResult:
    exit_status: int | None  # None: timed out or never started
    timed_out: bool
    duration_s: float
    output_tail: str


def _kill_tree(process: subprocess.Popen) -> None:
    if os.name == "nt":
        if process.poll() is None:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(process.pid)],
                capture_output=True,
                check=False,
            )
    else:
        # The child leads its own process group, so this reaches leftovers too.
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    if process.poll() is None:
        process.kill()
    process.wait()


def _read_tail(path: Path) -> str:
    with path.open("rb") as file:
        size = file.seek(0, os.SEEK_END)
        file.seek(max(0, size - TAIL_BYTES))
        return file.read().decode("utf-8", errors="replace")


def run_process(
    argv: list[str], cwd: Path, env: dict[str, str], timeout_s: float, log: Path
) -> ProcessResult:
    """Run argv without a shell. Output goes to a file so a pipe can't block us."""
    timed_out = False
    exit_status = None
    started = time.monotonic()
    with log.open("wb") as output:
        try:
            process = subprocess.Popen(
                argv, cwd=cwd, env=env,
                stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
                start_new_session=(os.name != "nt"),
            )
        except OSError as error:
            return ProcessResult(None, False, time.monotonic() - started,
                                 f"could not start: {error}")
        try:
            exit_status = process.wait(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            timed_out = True
        finally:
            _kill_tree(process)
    return ProcessResult(
        exit_status, timed_out, time.monotonic() - started, _read_tail(log)
    )
