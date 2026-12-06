"""Witness triage (Step 12): one failure in, one proposal or escalation out.

D62  A code-driven pipeline. Code runs every step; the LLM only suggests the
     axis order and writes prose (witness/agent_llm.py). Only the verdict
     engine issues a verdict.
D65  Routing:
       decide=infra                -> escalate, no reruns spent
       decide=existing_quarantine  -> escalate: comment on that quarantine
       anything else               -> investigate, then by verdict:
         flake      -> quarantine proposal (a person approves; Step 13 opens the PR)
         regression -> escalate (suspect commits come with Step 14)
         unknown    -> escalate, naming the missing evidence
         infra      -> escalate
D66  The LLM's explanation is used only if code accepts it and both Qwen3Guard
     checks say Safe; otherwise the explanation written by code is used.
D70  The LLM explanation is off unless --llm-explain is given: on 2026-12-06
     Qwen/Qwen3.5-4B made up facts in 2 of 2 live explanations (both were
     rejected by code), while its axis order was valid in 2 of 2. By default
     the LLM only orders the axes, and the code writes the explanation.
D67  Nothing leaves the machine. The run folder gets agent_report.json and
     proposal.md or escalation.md, and every step is in audit.jsonl.
D68  The only way to run a command is audited_action (allowlist, then
     Qwen3Guard, then the audit log): `propose` below. Even an allowed command
     is not run here; a person approves it first (Step 13).

  python -m witness.agent triage --record failure.json --repo PATH [--llm none|sie]
  python -m witness.agent propose --purpose "why" -- rm tests/test_x.py
"""

import argparse
import json
import sys
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from witness.agent_llm import (
    MAX_TOKENS, PROMPT_VERSION, Explanation, TextModel, code_explanation, explain, plan_order,
)
from witness.attribution import SUSPECTS_FILE, Attribution, SieReranker, Target, attribute
from witness.audit import AuditLog, audited_action, audited_text, render, verify_audit
from witness.guard.model_gate import GuardModel
from witness.harness.budget import Runner
from witness.harness.runner import run_single_test
from witness.harness.store import (
    RECIPE_MD, _write_synced, create_run_dir, record_investigation, write_recipe,
)
from witness.repro import Recipe, build_recipe
from witness.rules import Rules, load_rules
from witness.schemas import Axis, Contract, FailureRecord, NonEmpty, Verdict
from witness.verdict import verdict as decide_verdict

# Not triage.json: that name belongs to Person B's recipe.py format, which C's eval reads.
TRIAGE_FILE, PROPOSAL_FILE, ESCALATION_FILE = "agent_report.json", "proposal.md", "escalation.md"
EXPLAIN_PURPOSE = "Explain a test verdict to the developer who owns the test."

# infra_gate / existing_quarantine: A's own Decide routes; infra_rule /
# not_investigated: B's pipeline (its infra rule fired, or its policy skipped reruns).
Route = Literal["infra_gate", "existing_quarantine", "investigated", "infra_rule",
                "not_investigated"]
# llm / rules: A's agent; model / override: B's pipeline (category guess, replay).
OrderSource = Literal["llm", "rules", "model", "override"]
Attributor = Callable[[FailureRecord, AuditLog], Attribution]  # Step 14
Outcome = Literal["quarantine_proposal", "escalation"]


class TriageReport(Contract):
    """agent_report.json: what Witness concluded and proposes. Nothing is done yet."""

    failure_id: NonEmpty
    test_id: NonEmpty
    route: Route
    verdict: Verdict | None
    order: list[Axis] | None
    order_source: OrderSource | None
    explanation_source: Literal["llm", "code"] | None
    outcome: Outcome
    document: NonEmpty
    expires: NonEmpty | None  # ISO date, quarantine proposals only
    needs_approval: bool
    summary: NonEmpty


class NoGuard:
    """Used when no guard model is configured: every check is denied."""

    name = "none"

    def classify(self, purpose: str | None, content: str) -> str:
        raise RuntimeError("no guard model configured")


# ---- documents (all text written by code, except the accepted explanation) ----


def _quarantine_doc(record: FailureRecord, recipe: Recipe, expl: Explanation,
                    expires: str) -> str:
    v = recipe.verdict
    return "\n".join([
        f"# Quarantine proposal: `{record.test_id}`",
        "",
        "**Draft. Nothing has been changed.** A person must approve this; "
        "Witness has not opened a pull request (Step 13 does that after approval).",
        "",
        f"- Verdict: **flake**, from {len(v.evidence)} runs of evidence "
        f"({v.fail_count} matching failures, {v.pass_count} passes)",
        f"- Proposed marker: `@pytest.mark.quarantined(until=\"{expires}\", issue=...)`",
        f"- Expires: {expires}",
        "- Owner: to be assigned by the approver",
        f"- Reproduction recipe: `{RECIPE_MD}` in this folder",
        "",
        f"## Explanation ({'written by the LLM, checked' if expl.source == 'llm' else 'written by code'})",
        "",
        expl.text,
        "",
    ])


def _escalation_doc(record: FailureRecord, title: str, body: list[str]) -> str:
    return "\n".join([
        f"# Escalation: `{record.test_id}`", "", f"**{title}**", "", *body, "",
        "Nothing was posted or changed. A person decides what happens next.", "",
    ])


def _suspect_lines(found: Attribution | None) -> list[str]:
    if found is None:
        return ["- Suspect commits: attribution was not run."]
    lines = [f"- Suspect commits ({found.method}; suspects, not proven causes): {found.note}"]
    for n, s in enumerate(found.suspects, start=1):
        lines.append(f"  {n}. `{s.commit[:12]}` score {s.score}: changed `{s.symbol}`")
    if not found.suspects:
        lines.append("  none")
    return lines


def _verdict_escalation(record: FailureRecord, recipe: Recipe, expl: Explanation,
                        found: Attribution | None = None) -> str:
    v = recipe.verdict
    title = {
        "regression": "Real failure (regression): do not quarantine.",
        "unknown": "Not proven either way (unknown).",
        "infra": "Infrastructure problem.",
    }[v.verdict]
    body = []
    if v.verdict == "regression":
        body += _suspect_lines(found)
    if v.missing_evidence:
        body += [f"- Missing evidence: {v.missing_evidence}"]
    body += [f"- Reproduction recipe: `{RECIPE_MD}` in this folder", "",
             f"## Explanation ({'written by the LLM, checked' if expl.source == 'llm' else 'written by code'})",
             "", expl.text]
    return _escalation_doc(record, title, body)


# ---- the pipeline ------------------------------------------------------------------


def _finish(run_dir: Path, log: AuditLog, report: TriageReport, text: str) -> TriageReport:
    _write_synced(run_dir / report.document, "x", text)
    _write_synced(run_dir / TRIAGE_FILE, "x", report.model_dump_json(indent=2) + "\n")
    kind = "proposal" if report.outcome == "quarantine_proposal" else "escalation"
    log.record(kind, "witness", report.summary,
               {"document": report.document, "outcome": report.outcome,
                "verdict": report.verdict.verdict if report.verdict else None,
                "expires": report.expires, "needs_approval": report.needs_approval})
    return report


def _checked_explanation(log: AuditLog, verdict: Verdict, recipe: Recipe,
                         llm: TextModel | None, guard: GuardModel,
                         llm_explain: bool) -> Explanation:
    if llm is not None and not llm_explain:
        return Explanation(code_explanation(verdict, recipe), "code",
                           "LLM explanation is off (D70)", None)
    expl = explain(verdict, recipe, llm)
    if expl.source != "llm":
        return expl
    decision = audited_text(log, EXPLAIN_PURPOSE, expl.text, guard)
    if decision.allowed:
        return expl
    return Explanation(code_explanation(verdict, recipe), "code",
                       f"LLM text refused by the guard: {decision.reason}", expl.raw)


def triage(record: FailureRecord, rules: Rules, root: Path, run: Runner,
           llm: TextModel | None = None, guard: GuardModel | None = None,
           today: date | None = None, llm_explain: bool = False,
           attributor: Attributor | None = None) -> tuple[Path, TriageReport]:
    guard = guard or NoGuard()
    run_dir = create_run_dir(root)
    log = AuditLog(run_dir)
    log.record("triage_start", "witness",
               f"triage {record.test_id} at {record.commit} (Decide: {record.decide or 'none'})",
               {"failure_id": record.failure_id, "test_id": record.test_id,
                "decide": record.decide, "decide_conf": record.decide_conf,
                "llm": getattr(llm, "model", None), "llm_explain": llm_explain,
                "guard": guard.name})

    def report(**fields: Any) -> TriageReport:
        base = {"failure_id": record.failure_id, "test_id": record.test_id,
                "verdict": None, "order": None, "order_source": None,
                "explanation_source": None, "expires": None, "needs_approval": True}
        return TriageReport(**(base | fields))

    if record.decide in ("infra", "existing_quarantine"):
        if record.decide == "infra":
            title = "Routed to infra by the Decide gate; no reruns were spent."
            next_step = "- Next step: check the build machines and the network for this run."
        else:
            title = "Matches an existing quarantine (Decide gate); no reruns were spent."
            next_step = "- Next step: add a comment to that quarantine's issue (not posted)."
        body = [f"- Decide confidence: {record.decide_conf}", f"- Error: {record.error_signature}",
                next_step]
        route = "infra_gate" if record.decide == "infra" else "existing_quarantine"
        done = report(route=route, outcome="escalation", document=ESCALATION_FILE,
                      summary=f"escalated {record.test_id}: {title}")
        return run_dir, _finish(run_dir, log, done, _escalation_doc(record, title, body))

    plan = plan_order(record, rules, llm)
    log.record("plan", "agent" if plan.source == "llm" else "witness",
               f"axis order from {plan.source}: {', '.join(plan.order)} ({plan.reason})",
               {"order": list(plan.order), "source": plan.source, "reason": plan.reason,
                "raw": plan.raw})
    _, investigation = record_investigation(root, record, rules, run, plan.order, run_dir=run_dir)
    verdict = decide_verdict(record, investigation.results, rules)
    recipe = build_recipe(record, investigation.results, verdict, investigation.control_note)
    write_recipe(run_dir, recipe)
    return run_dir, act(run_dir, record, verdict, recipe, rules, llm=llm, guard=guard,
                        today=today, llm_explain=llm_explain, attributor=attributor,
                        order=list(plan.order), order_source=plan.source)


def act(run_dir: Path, record: FailureRecord, verdict: Verdict, recipe: Recipe, rules: Rules,
        *, llm: TextModel | None = None, guard: GuardModel | None = None,
        today: date | None = None, llm_explain: bool = False,
        attributor: Attributor | None = None, route: Route = "investigated",
        order: list[Axis] | None = None, order_source: OrderSource | None = None,
        ) -> TriageReport:
    """D87: everything after the verdict, in the run folder the verdict came from.

    Person B's `python -m witness triage` calls this once it has written the
    recipe, so both pipelines end the same way: an explanation written by code
    (or a checked LLM one), a proposal or an escalation, suspect commits after
    a regression (Step 14), agent_report.json, and the audit entries.

    D88: the returned report's verdict carries the suspects. Person B writes
    that verdict to triage.json and its suspects to prediction.json's
    ranked_commits, which is where Person C's eval reads them.
    """
    guard = guard or NoGuard()
    log = AuditLog(run_dir)
    expl = _checked_explanation(log, verdict, recipe, llm, guard, llm_explain)
    fields: dict[str, Any] = {
        "failure_id": record.failure_id, "test_id": record.test_id, "route": route,
        "verdict": verdict, "order": order, "order_source": order_source,
        "explanation_source": expl.source, "expires": None, "needs_approval": True}
    if verdict.verdict == "flake":
        expires = ((today or datetime.now(UTC).date())
                   + timedelta(days=rules.quarantine_expiry_days)).isoformat()
        done = TriageReport(**fields | {
            "outcome": "quarantine_proposal", "document": PROPOSAL_FILE, "expires": expires,
            "summary": f"proposed quarantine of {record.test_id} until {expires} "
                       f"(waiting for a person's approval)"})
        return _finish(run_dir, log, done, _quarantine_doc(record, recipe, expl, expires))
    found = None
    if verdict.verdict == "regression" and attributor is not None:  # D79, after the verdict
        found = attributor(record, log)
        _write_synced(run_dir / SUSPECTS_FILE, "x", found.model_dump_json(indent=2) + "\n")
        fields["verdict"] = verdict.model_copy(update={"suspects": found.suspects})
    done = TriageReport(**fields | {
        "outcome": "escalation", "document": ESCALATION_FILE,
        "summary": f"escalated {record.test_id}: verdict {verdict.verdict}"})
    return _finish(run_dir, log, done, _verdict_escalation(record, recipe, expl, found))


# ---- command line --------------------------------------------------------------------


def _sie(options: argparse.Namespace) -> tuple[Any, Any]:
    """One SIE client and one spend limit for every model in this run."""
    if not hasattr(options, "sie_client"):
        from sie_sdk import SIEClient  # needs SIE_API_KEY

        from witness.sie_chat import CreditBudget
        options.sie_client = (SIEClient(), CreditBudget(options.max_spend))
    return options.sie_client


def _sie_models(options: argparse.Namespace) -> tuple[TextModel | None, GuardModel]:
    """Real SIE models; needs sie-sdk and SIE_API_KEY. One spend limit for all."""
    from witness.guard.sie_guard import SieGuard
    from witness.sie_chat import SieChat

    client, budget = _sie(options)
    guard = SieGuard(client, budget=budget)
    if options.llm != "sie":
        return None, guard
    if not options.agent_model:
        raise SystemExit("--llm sie needs --agent-model (see python -m witness.sie_models)")
    llm = SieChat(client, options.agent_model, options.agent_revision, MAX_TOKENS, budget,
                  options.agent_max_hold, PROMPT_VERSION, Path(options.runs) / "sie-cache")
    return llm, guard


def main(argv: list[str] | None = None, models: Any = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m witness.agent")
    sub = parser.add_subparsers(dest="command", required=True)
    tri = sub.add_parser("triage", help="investigate one failure and write a proposal or escalation")
    tri.add_argument("--record", type=Path, required=True, help="a FailureRecord as JSON")
    tri.add_argument("--repo", type=Path, required=True)
    tri.add_argument("--python", type=Path, default=Path(sys.executable),
                     help="the target repo's Python")
    tri.add_argument("--rules", type=Path, default=Path("rules.yaml"))
    tri.add_argument("--llm", choices=["none", "sie"], default="none")
    tri.add_argument("--llm-explain", action="store_true",
                     help="also let the LLM write the explanation (off by default, D70)")
    tri.add_argument("--agent-model")
    tri.add_argument("--agent-revision", default="unpinned")
    # Measured 2026-12-06 on Qwen/Qwen3.5-4B: each call holds 299 while it runs and
    # charged 10 (order) and 10-12 (explanation). A triage costs about 10, or about 27
    # with --llm-explain (two guard checks on the text).
    tri.add_argument("--agent-max-hold", type=int, default=300)
    tri.add_argument("--max-spend", type=int, default=60, help="SIE credits for the whole run")
    tri.add_argument("--rerank", choices=["none", "sie"], default="none",
                     help="reorder suspect commits with rules.yaml's `rerank` model (D84)")
    tri.add_argument("--no-attribution", action="store_true",
                     help="skip suspect commits after a regression (saves one test run)")
    pro = sub.add_parser("propose", help="check one command the agent wants to run")
    pro.add_argument("--purpose", required=True)
    pro.add_argument("--guard", choices=["none", "sie"], default="none")
    pro.add_argument("--max-spend", type=int, default=20)
    pro.add_argument("argv", nargs="+")
    for each in (tri, pro):
        each.add_argument("--runs", default="runs")
    options = parser.parse_args(argv)
    root = Path(options.runs)

    if options.command == "propose":
        if models is not None:
            guard = models[1]
        elif options.guard == "sie":
            options.llm = "none"
            guard = _sie_models(options)[1]
        else:
            guard = NoGuard()
        run_dir = create_run_dir(root)
        decision = audited_action(AuditLog(run_dir), options.argv, options.purpose, guard)
        verdict = "ALLOWED by both layers; it waits for a person's approval and was not run" \
            if decision.allowed else f"DENIED: {decision.reason}"
        print(f"{verdict}\n\n{render(*verify_audit(run_dir))}\n\nrun folder: {run_dir}")
        return 0 if decision.allowed else 2

    if options.llm_explain and options.llm != "sie":
        parser.error("--llm-explain needs --llm sie")
    record = FailureRecord.model_validate_json(options.record.read_text(encoding="utf-8"))
    rules = load_rules(options.rules)
    # SIE is used only when asked for: no surprise credits from a key in the env.
    llm, guard = models if models is not None else (
        _sie_models(options) if options.llm == "sie" else (None, NoGuard()))

    def run(setting, attempt, commit):
        return run_single_test(repo_dir=options.repo, python=options.python,
                               failure_id=record.failure_id, commit=commit,
                               test_id=record.test_id, attempt=attempt, setting=setting)

    reranker = None
    if options.rerank == "sie":
        if "rerank" not in rules.models:
            parser.error("--rerank sie needs a `rerank:` model line in rules.yaml (Person B)")
        client, budget = models[2] if models is not None and len(models) > 2 else _sie(options)
        reranker = SieReranker(client, rules.models["rerank"], budget, root / "sie-cache")

    def attributor(rec: FailureRecord, log: AuditLog) -> Attribution:
        return attribute(options.repo, options.python, Target.of(rec), rules, log, reranker)

    run_dir, report = triage(record, rules, root, run, llm, guard,
                             llm_explain=options.llm_explain,
                             attributor=None if options.no_attribution else attributor)
    print(json.dumps(json.loads(report.model_dump_json()), indent=2))
    print(f"\n{report.summary}\nrun folder: {run_dir} (see {report.document})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
