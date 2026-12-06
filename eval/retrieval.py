"""Separate same-cause matching evaluation; never reuse Witness as label oracle."""

from eval.contracts import Answer, PairAnswer, PairPrediction
from eval.io import unique
from eval.manifest import validate_manifest
from eval.scoring import rate


def score_pairs(answers: list[Answer], pairs: list[PairAnswer], predictions: list[PairPrediction],
                threshold: float) -> dict:
    if not 0 <= threshold <= 1:
        raise ValueError("threshold must be between 0 and 1; freeze it on development data")
    validate_manifest(answers)
    episodes = unique(answers, "failure_id")
    expected = unique(pairs, "pair_id")
    found = unique(predictions, "pair_id")
    if expected.keys() != found.keys():
        raise ValueError("pair prediction membership differs")
    checked = []
    seen_pairs = set()
    for pair in pairs:
        if pair.left_id == pair.right_id:
            raise ValueError("a pair must contain two different episodes")
        if pair.left_id not in episodes or pair.right_id not in episodes:
            raise ValueError("pair references an absent episode")
        identity = tuple(sorted((pair.left_id, pair.right_id)))
        if identity in seen_pairs:
            raise ValueError("duplicate episode pair, including reversed pairs")
        seen_pairs.add(identity)
        left, right = episodes[pair.left_id], episodes[pair.right_id]
        if (left.repo, left.test_id) != (right.repo, right.test_id):
            raise ValueError("signature pairs must preserve the exact test/parameter identity")
        if left.split != right.split:
            raise ValueError("split episodes before forming pairs; cross-split pair rejected")
        if left.review_status != "verified" or right.review_status != "verified":
            continue
        if pair.truth != "unresolved":
            checked.append(pair)
    tp = sum(p.truth == "same" and found[p.pair_id].score >= threshold for p in checked)
    positive = sum(found[p.pair_id].score >= threshold for p in checked)
    same = sum(p.truth == "same" for p in checked)
    ids = {episode for p in checked for episode in (p.left_id, p.right_id)}
    return {"threshold": threshold, "pairs": len(pairs), "scored_pairs": len(checked),
            "excluded_pairs": len(pairs)-len(checked), "episodes": len(ids),
            "causes": len({episodes[i].cause_id for i in ids if episodes[i].cause_id}),
            "precision": rate(tp, positive), "recall": rate(tp, same),
            "note": "Pairs sharing episodes are not independent samples."}


def ranked_hits(rankings: dict[str, list[str]], eligible: dict[str, set[str]], k: int) -> dict:
    """eligible must already exclude future/unverified history, using the cutoff."""
    if k < 1 or rankings.keys() != eligible.keys():
        raise ValueError("positive k and complete ranking membership required")
    if any(len(ids) != len(set(ids)) for ids in rankings.values()):
        raise ValueError("duplicate retrieved observation IDs")
    cases = [i for i in eligible if eligible[i]]
    hits = sum(bool(set(rankings[i][:k]) & eligible[i]) for i in cases)
    return {"k": k, "eligible_cases": len(cases), "no_eligible_match": len(eligible)-len(cases),
            "hit_rate": rate(hits, len(cases))}
