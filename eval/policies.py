"""Declared baselines, using only pre-triage observations and saved reruns.

These are deliberately unsafe reference policies, never production actions.
All outputs are recommendations; this module cannot edit a test or open a PR.
"""

import re

from eval.contracts import Cost, Observation, Prediction

METHODS = ("blanket_quarantine", "always_escalate", "retry", "exact_match")
_ADDRESS = re.compile(r"0x[0-9a-fA-F]+")


def normalize_exact(text: str) -> str:
    """Normalize whitespace and addresses; preserve meaningful assertion numbers.

    'expected 1, got 2' must not equal 'expected 1, got 1'. This is intentionally
    independent of A's broader signature matcher, whose quality we evaluate.
    """
    return " ".join(_ADDRESS.sub("<addr>", text).split())


def eligible_history(observation: Observation):
    record = observation.record
    return [h for h in observation.history if
            (h.repo, h.test_id) == (record.repo, record.test_id)
            and h.observed_at < record.failed_at
            and h.verified_at < record.failed_at
            and h.verified_flake]


def baseline(observation: Observation, method: str, retry_cap: int = 3) -> Prediction:
    if method not in METHODS:
        raise ValueError(f"unknown baseline: {method}")
    if retry_cap < 1:
        raise ValueError("retry_cap must be positive")
    record = observation.record
    values = dict(
        failure_id=record.failure_id, method=method,
        config_id=f"{method}-v1-cap{retry_cap}" if method == "retry" else f"{method}-v1",
        verdict="unknown", action="escalate", reason="no evidence to release",
        cost=Cost(mode="policy_only", reruns=0, model_calls=0, cache_hits=0),
    )
    if method == "always_escalate":
        values["reason"] = "workload reference: investigate every episode"
    elif method == "blanket_quarantine":
        if observation.historically_flaky:
            values.update(verdict="flake", action="quarantine",
                          reason="unsafe reference: dismiss all historically flaky tests")
    elif method == "exact_match":
        matches = [h.observation_id for h in eligible_history(observation)
                   if normalize_exact(h.signature) == normalize_exact(record.error_signature)]
        if matches:
            values.update(verdict="flake", action="quarantine", evidence=matches,
                          reason="normalized exact match to a prior verified flake")
    elif method == "retry":
        # Preserve recorded order; never retry on the last-good revision. Errors
        # consume budget, but skipped/error/timeout outcomes are not target passes.
        used = []
        for result in observation.results:
            if result.commit != record.commit or result.axis != "repeat":
                continue
            used.append(result)
            if result.outcome == "passed" or len(used) == retry_cap:
                break
        values["cost"] = Cost(mode="replay", reruns=len(used))
        values["evidence"] = [r.run_id for r in used]
        if any(r.outcome == "passed" for r in used):
            values.update(verdict="flake", action="quarantine",
                          reason="unsafe retry reference: suppress after the first target pass")
        else:
            values["reason"] = "no target pass within available reruns and declared cap"
    return Prediction(**values)


def witness_replay(observation: Observation, rules, config_id: str) -> Prediction:
    """Call A's pure verdict function; no tests, models or private labels run here."""
    from witness.verdict import verdict

    answer = verdict(observation.record, observation.results, rules)
    return Prediction(
        failure_id=answer.failure_id, method="witness_replay", config_id=config_id,
        verdict=answer.verdict,
        action="quarantine" if answer.action == "quarantine_pr" else "escalate",
        evidence=answer.evidence,
        reason=answer.missing_evidence or f"A's verdict engine: {answer.action}",
        cost=Cost(mode="replay", reruns=len(observation.results)),
        ranked_commits=[s.commit for s in answer.suspects or []],
    )
