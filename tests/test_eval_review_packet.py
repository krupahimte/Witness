from pathlib import Path

import pytest

from eval.contracts import Answer, PairAnswer
from eval.io import read_jsonl
from eval.review_packet import prepare


def test_review_packet_contains_only_pending_evidence_without_predictions(tmp_path):
    root = Path(__file__).resolve().parents[1]
    output = tmp_path/"private-review"
    result = prepare(root, output)
    assert result == dict(answer_drafts=3, pair_drafts=3, predictions_copied=0, verified_labels_created=0)
    answers = read_jsonl(output/"answers.pending.jsonl", Answer)
    assert all(a.truth == "unresolved" and a.review_status == "pending" and not a.prior_flake_verified for a in answers)
    assert len({a.group_id for a in answers}) == 1
    assert all(p.truth == "unresolved" for p in read_jsonl(output/"pairs.pending.jsonl", PairAnswer))
    assert not list(output.rglob("*prediction*"))
    with pytest.raises(FileExistsError):
        prepare(root, output)


def test_review_answers_cannot_be_written_inside_checkout():
    root = Path(__file__).resolve().parents[1]
    with pytest.raises(ValueError, match="outside"):
        prepare(root, root/"eval/private-labels")
