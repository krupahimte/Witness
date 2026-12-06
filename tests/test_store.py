import pytest

from conftest import GREEN, fake_runner, mock_record
from witness.harness.budget import investigate
from witness.harness.store import (
    RESULTS_FILE, StoreError, append_result, load_investigation, load_results,
    record_investigation, replay_runner,
)


def mixed(setting, n):
    return {"repeat": "passed", "shuffled_order": "failed"}.get(setting.axis, "error")


def record(root, rules, outcome_for=mixed, green=lambda n: "passed"):
    return record_investigation(
        root, mock_record(), rules, fake_runner(outcome_for, green)
    )


def test_earlier_results_survive_a_crash(tmp_path, rules):
    def crash_on_third(setting, n):
        if n == 3:
            raise KeyboardInterrupt
        return "failed"

    with pytest.raises(KeyboardInterrupt):
        record(tmp_path, rules, crash_on_third)
    (run_dir,) = tmp_path.iterdir()
    assert [r.run_id for r in load_results(run_dir)] == ["MOCK-1", "MOCK-2"]
    with pytest.raises(StoreError, match="missing"):
        load_investigation(run_dir)  # unfinished must not look finished


def test_saved_investigation_replays_identically(tmp_path, rules):
    order = ["isolation", "repeat", "xdist", "shuffled_order", "environment"]
    # Fails on the last good commit too, so it ends as a flake.
    run_dir, done = record_investigation(
        tmp_path, mock_record(), rules, fake_runner(mixed, lambda n: "failed"), order
    )
    assert done.stop_reason == "enough_evidence"
    assert done.results[-1].commit == GREEN  # replay covers the flake check
    assert done.skipped_axes == ["xdist"]  # isolation has only 2 runs to skip
    saved = load_results(run_dir)
    assert saved == done.results

    summary = load_investigation(run_dir)
    again = investigate(
        summary.rules, replay_runner(saved, "MOCK"), mock_record(), summary.order
    )
    assert again == done


def test_replay_covers_runs_on_the_last_good_commit(tmp_path, rules):
    run_dir, done = record(tmp_path, rules, lambda setting, n: "failed")
    assert done.stop_reason == "enough_evidence"  # a regression
    assert sum(r.commit == GREEN for r in done.results) == rules.control_runs
    again = investigate(rules, replay_runner(load_results(run_dir), "MOCK"), mock_record())
    assert again == done


def test_replay_stops_when_a_result_is_missing(tmp_path, rules):
    _, done = record(tmp_path, rules)
    del done.results[1]
    with pytest.raises(StoreError, match="missing result: repeat #2"):
        investigate(rules, replay_runner(done.results, "MOCK"), mock_record())


def test_replay_refuses_a_changed_setting(tmp_path, rules):
    _, done = record(tmp_path, rules)
    changed = [r.model_copy(update={"seed": 999}) if r.axis == "shuffled_order" else r
               for r in done.results]
    with pytest.raises(StoreError, match="missing result: shuffled_order #1"):
        investigate(rules, replay_runner(changed, "MOCK"), mock_record())


def test_replay_refuses_duplicates_and_mixed_tests(tmp_path, rules):
    _, done = record(tmp_path, rules)
    first = done.results[0]
    with pytest.raises(StoreError, match="two saved results"):
        replay_runner([first, first.model_copy(update={"run_id": "other"})], "MOCK")
    with pytest.raises(StoreError, match="one test"):
        replay_runner([first, first.model_copy(update={"test_id": "t.py::other"})], "MOCK")
    with pytest.raises(StoreError, match="found 0"):
        replay_runner(done.results, "someone-else")


def test_only_a_half_written_last_line_is_ignored(tmp_path, rules):
    run_dir, done = record(tmp_path, rules)
    path = run_dir / RESULTS_FILE
    good = path.read_bytes()

    path.write_bytes(good + b'{"run_id": "half')
    with pytest.warns(UserWarning, match="half-written"):
        assert load_results(run_dir) == done.results

    for damaged in (b"{}\n" + good, good + b"not json\n", b"\n" + good):
        path.write_bytes(damaged)
        with pytest.raises(StoreError, match="damaged"):
            load_results(run_dir)


def test_summary_must_match_the_results(tmp_path, rules):
    run_dir, done = record(tmp_path, rules)
    append_result(run_dir, done.results[0])
    with pytest.raises(StoreError, match="same run twice"):
        load_results(run_dir)
    lines = (run_dir / RESULTS_FILE).read_bytes().splitlines(keepends=True)
    (run_dir / RESULTS_FILE).write_bytes(b"".join(lines[:2]))
    with pytest.raises(StoreError, match="does not match"):
        load_investigation(run_dir)


def test_each_investigation_gets_its_own_folder(tmp_path, rules):
    assert len({record(tmp_path, rules)[0] for _ in range(5)}) == 5


def test_results_of_another_failure_are_refused(tmp_path, rules):
    with pytest.raises(StoreError, match="belongs to MOCK"):
        record_investigation(
            tmp_path, mock_record(failure_id="other"), rules, fake_runner(mixed)
        )
