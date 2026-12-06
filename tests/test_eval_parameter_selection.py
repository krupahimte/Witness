import pytest

from eval.pilot import repeat_selection, target_outcomes


def test_parameter_repeat_preserves_identity_and_rejects_neighbour(tmp_path):
    node = "tests/test_errors.py::test_ignore_errors_in_start[ImportError]"
    assert repeat_selection(node, 1) == [node]
    assert repeat_selection(node, 2) == [node.split("[")[0], "-k", "ImportError"]
    xml = tmp_path/"report.xml"
    xml.write_text('<testsuite>' + ''.join(
        f'<testcase classname="tests.test_errors" name="test_ignore_errors_in_start[{param}-{i}-2]"/>'
        for param in ("ImportError", "TypeError") for i in (1, 2)) + '</testsuite>')
    rows = target_outcomes(xml, node)
    assert len(rows) == 2
    assert all("ImportError" in r["reported_name"] for r in rows)


def test_complex_parameter_cannot_be_silently_broadened():
    with pytest.raises(ValueError, match="simple parameter"):
        repeat_selection("tests/test_x.py::test_x[a-b]", 2)
