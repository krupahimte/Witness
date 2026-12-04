"""A green command or an unrelated XML record must not prove a target passed."""

from eval.pilot import target_outcomes


def test_pilot_retains_duplicate_target_executions_and_matches_documented_assertion(tmp_path):
    path = tmp_path / "trigger.xml"
    path.write_text('''<testsuites><testsuite>
      <testcase classname="tests.test_class_import" name="test_import_after_start[1-2]"/>
      <testcase classname="tests.test_class_import" name="test_import_after_start[2-2]">
        <failure>assert 'tests.another_module' not in sys.modules.keys()</failure>
      </testcase>
      <testcase classname="other" name="test_import_after_start"/>
    </testsuite></testsuites>''')
    rows = target_outcomes(path)
    assert [r["outcome"] for r in rows] == ["passed", "failed"]
    assert [r["documented_assertion_seen"] for r in rows] == [False, True]


def test_pilot_skips_and_setup_errors_are_not_passes(tmp_path):
    path = tmp_path / "control.xml"
    path.write_text('''<testsuite><testcase classname="tests.test_class_import"
      name="test_import_after_start"><error>missing import</error></testcase></testsuite>''')
    assert target_outcomes(path)[0]["outcome"] == "error"
