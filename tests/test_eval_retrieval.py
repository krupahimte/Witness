"""Protect signature scores from pair leakage and misleading retrieval coverage."""

import pytest

from eval.contracts import PairAnswer, PairPrediction
from eval.retrieval import ranked_hits, score_pairs
from test_eval import answer


def pair(**changes):
    return PairAnswer(**(dict(pair_id="TOY-pair", left_id="TOY-0", right_id="TOY-1",
                             truth="same", rationale="TOY mechanism", reviewer="TOY") | changes))


def test_pair_scores_count_episodes_and_causes_not_independent_pairs():
    rows = [answer(0, cause_id="C1"), answer(1, cause_id="C1")]
    result = score_pairs(rows, [pair()], [PairPrediction(pair_id="TOY-pair", score=.8)], .7)
    assert result["precision"]["value"] == result["recall"]["value"] == 1
    assert result["episodes"] == 2 and result["causes"] == 1


def test_cross_split_pairs_and_parameter_mismatch_are_rejected():
    guesses = [PairPrediction(pair_id="TOY-pair", score=.8)]
    with pytest.raises(ValueError, match="cross-split"):
        score_pairs([answer(0), answer(1, split="development")], [pair()], guesses, .5)
    with pytest.raises(ValueError, match="parameter"):
        score_pairs([answer(0), answer(1, test_id="t.py::test_x[other]")], [pair()], guesses, .5)


def test_unresolved_and_pending_pairs_are_excluded():
    guesses = [PairPrediction(pair_id="TOY-pair", score=.8)]
    result = score_pairs([answer(0), answer(1, review_status="pending")], [pair()], guesses, .5)
    assert result["precision"]["value"] is None and result["excluded_pairs"] == 1
    result = score_pairs([answer(0), answer(1)], [pair(truth="unresolved")], guesses, .5)
    assert result["scored_pairs"] == 0


def test_ranked_hits_excludes_queries_with_no_eligible_history_and_requires_complete_outputs():
    result = ranked_hits({"q1": ["miss", "hit"], "q2": []}, {"q1": {"hit"}, "q2": set()}, 3)
    assert result["hit_rate"]["value"] == 1
    assert result["no_eligible_match"] == 1
    with pytest.raises(ValueError, match="membership"):
        ranked_hits({}, {"q1": {"hit"}}, 1)
    with pytest.raises(ValueError, match="duplicate"):
        ranked_hits({"q1": ["hit", "hit"]}, {"q1": {"hit"}}, 1)


def test_reversed_pairs_cannot_inflate_pair_counts():
    pairs = [pair(), pair(pair_id="TOY-reversed", left_id="TOY-1", right_id="TOY-0")]
    guesses = [PairPrediction(pair_id=p.pair_id, score=.8) for p in pairs]
    with pytest.raises(ValueError, match="duplicate episode pair"):
        score_pairs([answer(0), answer(1)], pairs, guesses, .5)
