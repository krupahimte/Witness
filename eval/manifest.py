"""Prevent overlap of related incidents, parameter variants and commits."""

import hashlib

from eval.contracts import Answer
from eval.io import unique


def validate_manifest(answers: list[Answer]) -> None:
    unique(answers, "failure_id")
    owners: dict[tuple, str] = {}
    for answer in answers:
        # Group IDs must cover related incidents/variants, not just one episode.
        for key in (("group", answer.group_id), ("commit", answer.repo, answer.commit)):
            previous = owners.setdefault(key, answer.split)
            if previous != answer.split:
                raise ValueError(f"split leakage: {key} occurs in both splits")


def assign_splits(answers: list[Answer], seed: str, test_fraction: float = 0.25) -> list[Answer]:
    """Hash connected groups, including commits shared by different groups.

    Labels and predictions do not affect assignment. Small pilots may end up
    with an empty split; never move a case after seeing its prediction.
    """
    if not 0 < test_fraction < 1:
        raise ValueError("test_fraction must be strictly between 0 and 1")
    unique(answers, "failure_id")
    parents = {a.group_id: a.group_id for a in answers}

    def root(group: str) -> str:
        while parents[group] != group:
            parents[group] = parents[parents[group]]
            group = parents[group]
        return group

    commits: dict[tuple[str, str], str] = {}
    for answer in answers:
        key = answer.repo, answer.commit
        if key in commits:
            first, second = sorted((root(answer.group_id), root(commits[key])))
            parents[second] = first
        else:
            commits[key] = answer.group_id
    result = []
    for answer in answers:
        material = f"{seed}:{root(answer.group_id)}".encode()
        fraction = int(hashlib.sha256(material).hexdigest(), 16) / 2**256
        split = "test" if fraction < test_fraction else "development"
        result.append(answer.model_copy(update={"split": split}))
    validate_manifest(result)
    return result
