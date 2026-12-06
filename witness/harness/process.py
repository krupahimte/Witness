"""Start a command, enforce a time limit, and stop everything it started.

Every command passes the hard allowlist before it starts (decision D41).
Everything the command starts is stopped afterwards, even when the command
itself has already exited: on POSIX through its process group, on Windows
through a Job Object that owns the whole process tree.
"""

import os
import signal
import subprocess
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from witness.guard.allowlist import require_allowed
from witness.rules import AllowRule

TAIL_BYTES = 4000


@dataclass(frozen=True)
class ProcessResult:
    exit_status: int | None  # None: timed out or never started
    timed_out: bool
    duration_s: float
    output_tail: str


if os.name == "nt":
    import ctypes
    from ctypes import wintypes

    _KERNEL32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _NTDLL = ctypes.WinDLL("ntdll")
    _CREATE_SUSPENDED = 0x4
    _KILL_ON_JOB_CLOSE = 0x2000
    _EXTENDED_LIMITS = 9

    class _BasicLimits(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class _IoCounters(ctypes.Structure):
        _fields_ = [(name, ctypes.c_uint64) for name in (
            "Read", "Write", "Other", "ReadBytes", "WriteBytes", "OtherBytes")]

    class _ExtendedLimits(ctypes.Structure):
        _fields_ = [
            ("Basic", _BasicLimits),
            ("Io", _IoCounters),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    _KERNEL32.CreateJobObjectW.restype = wintypes.HANDLE
    _KERNEL32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    _KERNEL32.SetInformationJobObject.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    _KERNEL32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    _KERNEL32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    _KERNEL32.CloseHandle.argtypes = [wintypes.HANDLE]
    _NTDLL.NtResumeProcess.argtypes = [wintypes.HANDLE]

    def _new_job() -> int | None:
        """A job whose processes all die when it is closed; None if refused."""
        job = _KERNEL32.CreateJobObjectW(None, None)
        if not job:
            return None
        limits = _ExtendedLimits()
        limits.Basic.LimitFlags = _KILL_ON_JOB_CLOSE
        if not _KERNEL32.SetInformationJobObject(
            job, _EXTENDED_LIMITS, ctypes.byref(limits), ctypes.sizeof(limits)
        ):
            _KERNEL32.CloseHandle(job)
            return None
        return job

    def _start_in_job(process: subprocess.Popen, job: int) -> bool:
        """The process was started suspended, so nothing escapes before this."""
        handle = int(process._handle)  # type: ignore[attr-defined]
        joined = bool(_KERNEL32.AssignProcessToJobObject(job, handle))
        _NTDLL.NtResumeProcess(handle)
        return joined

    def _end_job(job: int) -> None:
        _KERNEL32.TerminateJobObject(job, 1)
        _KERNEL32.CloseHandle(job)


def _kill_tree(process: subprocess.Popen, job: int | None) -> None:
    if os.name == "nt":
        if job is not None:
            _end_job(job)  # also reaches children of a parent that already exited
        elif process.poll() is None:
            argv = ["taskkill", "/F", "/T", "/PID", str(process.pid)]
            require_allowed(argv)
            subprocess.run(argv, capture_output=True, check=False)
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
    argv: list[str],
    cwd: Path,
    env: dict[str, str],
    timeout_s: float,
    log: Path,
    extra_rules: Sequence[AllowRule] = (),
) -> ProcessResult:
    """Run argv without a shell. Output goes to a file so a pipe can't block us.

    Raises CommandDenied, before anything starts, if the allowlist refuses argv.
    """
    require_allowed(argv, extra_rules)
    timed_out = False
    exit_status = None
    started = time.monotonic()
    job = _new_job() if os.name == "nt" else None
    with log.open("wb") as output:
        try:
            process = subprocess.Popen(
                argv, cwd=cwd, env=env,
                stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
                start_new_session=(os.name != "nt"),
                creationflags=_CREATE_SUSPENDED if job is not None else 0,
            )
        except OSError as error:
            if job is not None:
                _end_job(job)
            return ProcessResult(None, False, time.monotonic() - started,
                                 f"could not start: {error}")
        if job is not None and not _start_in_job(process, job):
            _end_job(job)
            job = None  # fall back to taskkill
        try:
            exit_status = process.wait(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            timed_out = True
        finally:
            _kill_tree(process, job)
    return ProcessResult(
        exit_status, timed_out, time.monotonic() - started, _read_tail(log)
    )
