"""Score frozen recommendations against independent, private episode labels.

Missing outputs are never silently converted to unknown or safe decisions.
Natural and constructed evidence is always reported in separate strata.
"""

import math
from collections import Counter

from eval.contracts import Answer, Prediction
from eval.io import unique
from eval.manifest import validate_manifest

TRUTHS = ("flake", "regression", "infra")
VERDICTS = (*TRUTHS, "unknown")


def rate(numerator: int, denominator: int, independent: bool = False) -> dict:
    """Wilson 95% interval only when episode groups are independent."""
    result = {"numerator": numerator, "denominator": denominator,
              "value": numerator / denominator if denominator else None,
              "wilson95": None}
    if denominator and independent:
        z = 1.959963984540054
        p = numerator / denominator
        scale = 1 + z*z/denominator
        centre = (p + z*z/(2*denominator)) / scale
        half = z * math.sqrt(p*(1-p)/denominator + z*z/(4*denominator**2)) / scale
        result["wilson95"] = [max(0.0, centre-half), min(1.0, centre+half)]
    return result


def _stratum(answers: list[Answer], predictions: dict[str, Prediction]) -> dict:
    verified = [a for a in answers if a.review_status == "verified" and a.truth in TRUTHS]
    eligible = [a for a in verified if a.truth == "regression" and a.prior_flake_verified]
    independent = len({a.group_id for a in eligible}) == len(eligible)
    matrix = {truth: dict.fromkeys(VERDICTS, 0) for truth in TRUTHS}
    for answer in verified:
        matrix[answer.truth][predictions[answer.failure_id].verdict] += 1
    metrics = {}
    for truth in ("regression", "flake"):
        correct = sum(a.truth == truth and predictions[a.failure_id].verdict == truth
                      for a in verified)
        flagged = sum(predictions[a.failure_id].verdict == truth for a in verified)
        actual = sum(a.truth == truth for a in verified)
        metrics[f"{truth}_precision"] = rate(correct, flagged)
        metrics[f"{truth}_recall"] = rate(correct, actual)
    unsafe = sum(predictions[a.failure_id].action == "quarantine" for a in eligible)
    releases = sum(predictions[a.failure_id].action == "release" for a in eligible)
    all_regressions = [a for a in verified if a.truth == "regression"]
    suspects = [a for a in all_regressions if a.culprit_commit]
    return {
        "episodes": len(answers), "independent_groups": len({a.group_id for a in answers}),
        "verified_causes": len(verified),
        "unresolved": sum(a.truth == "unresolved" for a in answers),
        "review_status": dict(Counter(a.review_status for a in answers)),
        "eligible_regressions": len(eligible),
        "eligible_regression_groups": len({a.group_id for a in eligible}),
        "fqr": rate(unsafe, len(eligible), independent),
        "unsafe_release": rate(releases, len(eligible), independent),
        "unknown_rate": rate(sum(predictions[a.failure_id].verdict == "unknown"
                                 for a in answers), len(answers)),
        "escalation_rate": rate(sum(predictions[a.failure_id].action == "escalate"
                                    for a in answers), len(answers)),
        "all_regression_quarantine": rate(
            sum(predictions[a.failure_id].action == "quarantine" for a in all_regressions),
            len(all_regressions)),
        "attribution_hit_at_1": rate(sum(a.culprit_commit in
            predictions[a.failure_id].ranked_commits[:1] for a in suspects), len(suspects)),
        "attribution_hit_at_3": rate(sum(a.culprit_commit in
            predictions[a.failure_id].ranked_commits[:3] for a in suspects), len(suspects)),
        "confusion": matrix,
        **metrics,
    }


def score(answers: list[Answer], rows: list[Prediction], *, allow_incomplete: bool = False) -> dict:
    validate_manifest(answers)
    expected = unique(answers, "failure_id")
    predictions = unique(rows, "failure_id")
    methods = {p.method for p in rows}
    configs = {p.config_id for p in rows}
    if len(methods) > 1 or len(configs) > 1:
        raise ValueError("score exactly one method and frozen configuration at a time")
    toy_flags = {a.failure_id.upper().startswith(("TOY", "MOCK")) or
                 a.repo.startswith(("toy/", "mock/", "mock-owner/")) for a in answers}
    if len(toy_flags) > 1:
        raise ValueError("toy/mock cases cannot be mixed with benchmark episodes")
    missing = sorted(expected.keys() - predictions.keys())
    unexpected = sorted(predictions.keys() - expected.keys())
    reconciliation = {"expected": len(expected), "received": len(predictions),
                      "missing_ids": missing, "unexpected_ids": unexpected,
                      "complete": not missing and not unexpected}
    if missing or unexpected:
        if not allow_incomplete:
            raise ValueError(f"prediction membership differs: missing={missing}, unexpected={unexpected}")
        # Diagnostics only: publishing a percentage from a selected subset can
        # make a broken method look safer than a complete method.
        return {"reconciliation": reconciliation, "metrics": None}
    mode_counts = Counter(p.cost.mode for p in rows)
    cost = {}
    for field in ("reruns", "worker_compute_s", "wall_s", "model_calls", "cache_hits", "spend_inr"):
        measurements = [getattr(p.cost, field) for p in rows]
        known = [v for v in measurements if v is not None]
        cost[field] = {"measured_cases": len(known), "total_cases": len(rows),
                       "observed_total": sum(known) if known else None,
                       "per_100": sum(known)*100/len(rows)
                       if rows and len(known) == len(rows) else None}
    limitations = ["Pilot selection is not a representative production benchmark."]
    if any(n > 1 for n in Counter(a.group_id for a in answers).values()):
        limitations.append("Related episode variants are correlated; episode-level intervals are omitted.")
    if mode_counts.get("replay"):
        limitations.append("Replay counts are evidence consumption, not fresh execution cost or speedup.")
    if any(p.cost.spend_inr is None for p in rows):
        limitations.append("Unmeasured rupee spend is N/A; no cost-saving claim is supported.")
    return {
        "schema_version": 1,
        "data_kind": "toy" if True in toy_flags else "pilot",
        "method": next(iter(methods), "no_predictions"),
        "config_id": next(iter(configs), "no_configuration"),
        "reconciliation": reconciliation,
        "metrics": _stratum(answers, predictions),
        "by_origin": {origin: _stratum([a for a in answers if a.origin == origin], predictions)
                      for origin in ("natural", "constructed")},
        "cost_modes": dict(mode_counts), "cost": cost, "limitations": limitations,
    }
