"""Risks: a quarantined test still breaks the build, a quarantine never ends,
or a marker without a date or issue is silently accepted.

Runs real pytest in-process (pytester) on small throwaway test files. Dates
are relative to the real today, as the hook itself uses the real date.
"""

from datetime import date, timedelta

import pytest

from witness.quarantine_edit import PLUGIN_LINE, PLUGIN_SOURCE

pytest_plugins = ["pytester"]
FUTURE = (date.today() + timedelta(days=5)).isoformat()
TODAY = date.today().isoformat()
PAST = (date.today() - timedelta(days=1)).isoformat()


@pytest.fixture
def repo(pytester):
    pytester.makepyfile(witness_quarantine=PLUGIN_SOURCE.read_text("utf-8"))
    pytester.makeconftest(PLUGIN_LINE)
    pytester.syspathinsert()
    return pytester


def run(repo, body, until=FUTURE, marker=None, *args):
    marker = marker or f'@pytest.mark.quarantined(until="{until}", issue="#1")'
    repo.makepyfile(test_q=f"import pytest\n\n{marker}\ndef test_q():\n    {body}\n")
    return repo.runpytest("-p", "no:randomly", "-p", "no:cacheprovider", *args)


@pytest.mark.parametrize("until", [FUTURE, TODAY])  # the until day itself still counts
def test_a_quarantined_failure_does_not_break_the_build(repo, until):
    result = run(repo, "assert False", until)
    assert result.ret == 0
    result.assert_outcomes(xfailed=1)


def test_a_quarantined_test_that_passes_shows_as_xpass_even_with_strict_xfail(repo):
    repo.makeini("[pytest]\nxfail_strict = true\n")
    result = run(repo, "assert True")
    assert result.ret == 0
    result.assert_outcomes(xpassed=1)


def test_after_expiry_the_test_counts_again_and_is_listed(repo):
    result = run(repo, "assert False", PAST)
    assert result.ret == 1
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(["*expired quarantines*", f"*test_q* (expired {PAST}, #1)"])


@pytest.mark.parametrize("marker", [
    "@pytest.mark.quarantined(until='2026-13-40', issue='#1')",   # not a date
    "@pytest.mark.quarantined(until=None, issue='#1')",
    f"@pytest.mark.quarantined(until='{FUTURE}')",                 # no issue
    f"@pytest.mark.quarantined(until='{FUTURE}', issue='  ')",
    "@pytest.mark.quarantined('#1')",                              # no date
    f"@pytest.mark.quarantined(until='{FUTURE}', issue='#1', forever=True)",
])
def test_a_marker_without_a_valid_date_and_issue_stops_the_run(repo, marker):
    result = run(repo, "assert False", marker=marker)
    assert result.ret == pytest.ExitCode.USAGE_ERROR


def test_the_plugin_needs_nothing_but_pytest():
    """It is copied into other repos, which do not have Witness installed."""
    import ast
    tree = ast.parse(PLUGIN_SOURCE.read_text("utf-8"))
    imported = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import)
                for a in n.names} | {n.module.split(".")[0] for n in ast.walk(tree)
                                     if isinstance(n, ast.ImportFrom) and n.module}
    assert imported == {"datetime", "pytest"}
