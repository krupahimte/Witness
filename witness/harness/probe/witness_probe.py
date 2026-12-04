"""Pytest plugin loaded inside the target repo's Python. Standard library only.

Writes one JSON line per test phase (setup, call, teardown), immediately, so
the lines already written survive a crash. At the end it also lists any module
that was loaded from the original repo instead of the worktree, and any
environment setting that did not really take effect.
"""

import json
import locale
import os
import sys
import sysconfig
import time

import pytest

MESSAGE_LIMIT = 500


def _write(line):
    with open(os.environ["WITNESS_REPORT"], "a", encoding="utf-8") as file:
        file.write(json.dumps(line) + "\n")


def _clean(path):
    return os.path.normcase(os.path.realpath(path))


def _inside(path, folder):
    return path == folder or path.startswith(folder.rstrip(os.sep) + os.sep)


def _foreign_modules():
    original = _clean(os.environ["WITNESS_ORIGINAL_REPO"])
    # The repo's own venv often lives inside it; installed libraries are fine.
    names = ("stdlib", "platstdlib", "purelib", "platlib")
    libraries = [_clean(sysconfig.get_path(name)) for name in names]
    found = set()
    for name, module in list(sys.modules.items()):
        file = getattr(module, "__file__", None)
        if name == __name__ or not isinstance(file, str):
            continue
        path = _clean(file)
        if _inside(path, original) and not any(_inside(path, lib) for lib in libraries):
            found.add(path)
    return sorted(found)


def _timezone_problem(wanted):
    """Compare the clock Python really uses with the time zone we asked for."""
    if not hasattr(time, "tzset"):
        return "this system ignores TZ"
    try:
        from datetime import datetime
        from zoneinfo import ZoneInfo

        zone = ZoneInfo(wanted)
        for moment in (1767225600, 1782864000):  # January and July 2026
            expected = datetime.fromtimestamp(moment, zone).utcoffset().total_seconds()
            if time.localtime(moment).tm_gmtoff != expected:
                return f"TZ={wanted} did not change the clock"
    except Exception as error:
        return f"TZ={wanted} could not be checked: {error!r}"
    return None


def _locale_problem():
    before = locale.setlocale(locale.LC_ALL)
    try:
        locale.setlocale(locale.LC_ALL, "")
    except locale.Error as error:
        return f"LC_ALL={os.environ.get('LC_ALL')} was refused: {error}"
    finally:
        locale.setlocale(locale.LC_ALL, before)
    return None


def pytest_configure(config):
    """Let pytest-randomly change the order but not the random numbers.

    Its --randomly-dont-reset-seed option still resets them at session start
    and while shuffling. Both go through _reseed, whose return value is the
    seed used for the shuffle.
    """
    if not os.environ.get("WITNESS_SHUFFLE"):
        return
    plugin = sys.modules.get("pytest_randomly")
    blocked = callable(getattr(plugin, "_reseed", None))
    if blocked:
        plugin._reseed = lambda config, offset=0: (
            config.getoption("randomly_seed") + offset
        )
    problem = "pytest-randomly would also reset random numbers"
    _write({"setting_problems": [] if blocked else [problem]})


def pytest_collection_modifyitems(session, config, items):
    """Isolation runs: run the target after every other test in its file."""
    target = os.environ.get("WITNESS_TARGET_LAST")
    if target:
        items.sort(key=lambda item: item.nodeid == target)  # stable sort


def pytest_sessionstart(session):
    wanted = json.loads(os.environ["WITNESS_EXPECTED_ENV"])
    if not wanted:
        return
    problems = [
        f"{name} is not {value}"
        for name, value in wanted.items() if os.environ.get(name) != value
    ]
    if "TZ" in wanted:
        problems.append(_timezone_problem(wanted["TZ"]))
    if "LC_ALL" in wanted:
        problems.append(_locale_problem())
    _write({"setting_problems": [problem for problem in problems if problem]})


def _signature(item, excinfo):
    """Type, first message line and code path, keeping repo files only."""
    root = _clean(str(item.config.rootpath))
    frames = []
    for entry in excinfo.traceback:
        path = _clean(str(entry.path))
        if not _inside(path, root):
            continue  # pytest, the standard library, installed packages
        code = entry.frame.code.raw
        frames.append({
            "file": os.path.relpath(path, root).replace(os.sep, "/"),
            "symbol": getattr(code, "co_qualname", code.co_name),
            "line": entry.lineno + 1,
        })
    kind = excinfo.type
    name = kind.__qualname__ if kind.__module__ == "builtins" else (
        f"{kind.__module__}.{kind.__qualname__}"
    )
    lines = str(excinfo.value).splitlines()
    message = lines[0][:MESSAGE_LIMIT] if lines else ""
    return {"error_type": name, "message": message, "frames": frames}


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item, call):
    report = yield
    if call.when == "call" and report.failed and call.excinfo is not None:
        try:
            report.witness_signature = _signature(item, call.excinfo)
        except Exception:
            pass  # no signature: the failure then counts as "can't tell"
    return report


def pytest_runtest_logreport(report):
    if os.environ.get("PYTEST_XDIST_WORKER"):
        return  # the xdist controller receives the same report
    line = {"nodeid": report.nodeid, "when": report.when, "outcome": report.outcome}
    signature = getattr(report, "witness_signature", None)
    if signature is not None:
        line["signature"] = signature
    _write(line)


def pytest_sessionfinish(session):
    # Runs in xdist workers too: they are the ones importing the code.
    worker = os.environ.get("PYTEST_XDIST_WORKER")
    _write({"foreign": _foreign_modules(), "worker": worker})
