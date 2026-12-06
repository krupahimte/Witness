"""Witness quarantine marker (D71). Copied into a repo as witness_quarantine.py.

Standalone: needs only pytest and the standard library, never Witness itself.
A root conftest.py loads it with:  pytest_plugins = ["witness_quarantine"]

    @pytest.mark.quarantined(until="2026-12-21", issue="#123")
    def test_sometimes_fails(): ...

Until that date (inclusive) the test still runs, as a non-strict expected
failure: a failure does not break the build, a pass shows as XPASS. From the
next day the marker does nothing, so the test counts again and a failure breaks
the build; the summary lists every expired quarantine. A marker without a valid
until date or an issue stops the run, so nothing is quarantined forever.
"""

import datetime

import pytest

MARKER = "quarantined"
_EXPIRED = pytest.StashKey[list]()


def pytest_configure(config):
    config.addinivalue_line(
        "markers",
        f'{MARKER}(until="YYYY-MM-DD", issue="..."): flaky test; does not fail the '
        "build until the date, then counts again (Witness)",
    )
    config.stash[_EXPIRED] = []


def _check(item, mark):
    until, issue = mark.kwargs.get("until"), mark.kwargs.get("issue")
    if mark.args or set(mark.kwargs) != {"until", "issue"}:
        raise pytest.UsageError(
            f"{item.nodeid}: use @pytest.mark.{MARKER}(until=\"YYYY-MM-DD\", issue=\"...\")")
    try:
        date = datetime.date.fromisoformat(until)
    except (TypeError, ValueError):
        raise pytest.UsageError(f"{item.nodeid}: {MARKER} until={until!r} is not a "
                                "YYYY-MM-DD date") from None
    if not isinstance(issue, str) or not issue.strip():
        raise pytest.UsageError(f"{item.nodeid}: {MARKER} needs an issue")
    return date, issue


def pytest_collection_modifyitems(config, items):
    today = datetime.date.today()
    for item in items:
        for mark in item.iter_markers(MARKER):
            until, issue = _check(item, mark)
            if today <= until:
                item.add_marker(pytest.mark.xfail(
                    strict=False, reason=f"quarantined until {until.isoformat()} ({issue})"))
            else:
                config.stash[_EXPIRED].append(
                    f"{item.nodeid} (expired {until.isoformat()}, {issue})")


def pytest_terminal_summary(terminalreporter, exitstatus, config):
    expired = config.stash.get(_EXPIRED, [])
    if expired:
        terminalreporter.section("expired quarantines: these tests count again")
        for line in expired:
            terminalreporter.line(line)
