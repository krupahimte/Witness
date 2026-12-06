"""Risks: the PR edits the wrong test, breaks the file, replaces a repo's own
pytest_plugins, or writes a marker that differs from the approved one.
Pure text tests; no repo, no pytest run."""

import ast

import pytest

from witness.quarantine_edit import (
    PLUGIN_LINE, PLUGIN_SOURCE, EditError, add_marker, add_plugin_line, plugin_file,
)

MARK = '@pytest.mark.quarantined(until="2026-12-20", issue="#7")'


def edit(source, test_id="tests/test_a.py::test_x"):
    return add_marker(source, test_id, "2026-12-20", "#7")


def test_marker_and_import_on_a_plain_function():
    source = '"""Doc."""\nfrom __future__ import annotations\nimport os\n\n\ndef test_x():\n    assert 1\n'
    out = edit(source)
    lines = out.splitlines()
    assert lines[:3] == ['"""Doc."""', "from __future__ import annotations", "import pytest"]
    assert lines[lines.index("def test_x():") - 1] == MARK
    ast.parse(out)


def test_method_in_a_class_keeps_its_indent_and_goes_above_other_decorators():
    source = ("import pytest\r\n\r\nclass TestA:\r\n    @pytest.mark.slow\r\n"
              "    def test_x(self):\r\n        pass\r\n\r\n    def test_y(self):\r\n        pass\r\n")
    out = edit(source, "tests/test_a.py::TestA::test_x[1-2]")  # parametrized: whole function
    assert f"    {MARK}\r\n    @pytest.mark.slow\r\n    def test_x" in out
    assert out.count("import pytest") == 1 and out.count("quarantined") == 1
    assert "\n" not in out.replace("\r\n", "")  # line endings kept


def test_an_aliased_import_still_gets_a_plain_one():
    out = edit("import pytest as pt\n\ndef test_x():\n    pass\n")
    assert out.startswith("import pytest\nimport pytest as pt")


@pytest.mark.parametrize("source,test_id", [
    ("def test_y():\n    pass\n", "tests/test_a.py::test_x"),                 # not there
    ("def test_x():\n    pass\ndef test_x():\n    pass\n", "tests/test_a.py::test_x"),
    ("class B:\n    def test_x(self): pass\n", "tests/test_a.py::A::test_x"),  # wrong class
    (f"import pytest\n{MARK}\ndef test_x():\n    pass\n", "tests/test_a.py::test_x"),  # already
    ("def test_x(:\n", "tests/test_a.py::test_x"),                            # does not parse
    ("def test_x():\n    pass\n", "tests/test_a.py"),                          # no function
])
def test_anything_unexpected_is_refused(source, test_id):
    with pytest.raises(EditError):
        edit(source, test_id)


@pytest.mark.parametrize("issue,until", [('#7", x="y', "2026-12-20"), ("#7", "soon"),
                                         ("a\nb", "2026-12-20"), ("", "2026-12-20")])
def test_text_that_could_break_out_of_the_marker_is_refused(issue, until):
    with pytest.raises(EditError):
        add_marker("def test_x():\n    pass\n", "t.py::test_x", until, issue)


def test_plugin_line_is_added_once_and_never_replaces_existing_plugins():
    assert add_plugin_line(None) == PLUGIN_LINE + "\n"
    assert add_plugin_line("import os") == f"import os\n\n{PLUGIN_LINE}\n"
    assert add_plugin_line(f"{PLUGIN_LINE}\n") is None
    with pytest.raises(EditError, match="by hand"):
        add_plugin_line('pytest_plugins = ["myplugin"]\n')
    with pytest.raises(EditError):
        add_plugin_line("pytest_plugins: list = []\n")


def test_plugin_file_is_written_unless_the_same_file_is_there():
    source = PLUGIN_SOURCE.read_text("utf-8")
    assert plugin_file(None) == source
    assert plugin_file(source.replace("\n", "\r\n")) is None
    with pytest.raises(EditError):
        plugin_file("# someone else's file\n")
