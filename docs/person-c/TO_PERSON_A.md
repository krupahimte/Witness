# Person A handoff: decision safety and execution

Historical review. The E102, signature and Windows cleanup findings below have
since been fixed and rechecked on A at `f20bd3d`. Read the
[current follow-up](TO_PERSON_A_FOLLOWUP.md) for results and attribution cases.

Reviewed snapshot: `51132d2239298b08b32ce6e7eeb7f4bf5d597863`.
The matching/verdict/runner implementation inherited by B at `fe3132a` has the same relevant core code. These are review findings, not edits to your branch.

## Fix first: an intermittent product regression can be quarantined

C ran the real pipeline against two explicitly constructed product defects in real Freezegun. E101 is deterministic; E102 randomly leaves the real datetime class installed instead of the fake one. The test itself is unchanged. Independent direct-pytest controls pass before the product change and after restoring the parent. Labels were frozen before Witness inference.

E101 returns regression/escalate. **E102 returns flake/quarantine although the product change caused its failures.** Passing and failing reruns alone cannot establish that a newly introduced intermittent defect is safe to quarantine. Review the prior-history/last-good evidence required before quarantining. Escalate when the cause remains ambiguous; do not simply raise a repetition threshold and call the problem solved.

Evidence: [native predictions](../../eval/results/controlled-development-v1/no-model/), [E102 product patch and controls](../../eval/results/controlled-development-v1/E102/), [score](../../eval/results/controlled-development-v1/no-model-score.json). The pilot has two episodes from ONE correlated development group. Its 1/2 false-quarantine result is a counterexample, not a population risk estimate. Labels have automated matched-control verification, not independent human review.

Acceptance: add an owned regression test for an intermittent product defect; show that the new rule blocks unsafe quarantine without using evaluation labels at runtime. Re-run C's frozen predictions/evaluation after the fix. Peer-review the controls with C.

## Fix first: signature matching hides assertion changes

In B's checkout, run:

```text
python -m pytest tests/test_b_adversarial_matching.py --runxfail -q
```

Result: 3 failed, 3 passed. Same stack frames with `assert 3 == 2` versus `assert 7 == 2` match; numeric message normalization also matches different values; a pass plus different-valued failures can lead to quarantine. Preserve meaningful assertion values and distinguish a new symptom from known history. These tests are adversarial software fixtures, not benchmark episodes. Review frame equivalence and message fallback together.

## Windows child-process cleanup

A bounded probe spawned a child that wrote a marker two seconds after its parent exited successfully. The child survived the runner's normal-exit path. On Windows, cleanup conditioned on the parent still being alive misses this case. Timeout cleanup alone is insufficient. Consider a Windows Job Object with kill-on-close or an equivalent ownership mechanism; test both successful parent exit and timeout with a child/grandchild. The private probe recorded parent exit 0, no timeout, and `child_completed_after_parent=true`.

Reproduce with `python -m eval.process_probe --private <new-outside-checkout-directory>` from C. The child is harmless and exits after two seconds. C inherits the reviewed A runner; the command records the actual checkout HEAD.

## C001 needs same-process repetition

The current isolated-process axes do not reproduce C001's second-invocation state. With the required plugins installed on this Windows machine, repeat/isolation/shuffled/xdist worked; the environment axis errored because Windows ignores TZ, so B stopped that axis early (19 total attempts). Add an explicit, opt-in same-process repetition adapter and record its process boundaries. Keep unsupported-axis errors separate from passes.

C also tested the one-line cleanup from PR 407. It removes the original failing assertion but reveals a different failure (`get_datetime() is datetime.datetime`). C001 therefore remains cause-unresolved. Do not advertise a verified natural cause based on that cleanup.

## Remaining feature scope

The checked A tree has the harness, contracts, deterministic verdict engine and tests. The planned guard/agent/quarantine-PR/attribution workflow is not a completed executable workflow in this snapshot. Clarify ownership and finish the agreed demonstration path; a `quarantine_pr` decision is not proof that a PR was safely created. Root README and licensing are also absent in this A snapshot; settle repository documentation/licensing with the team.

What works: isolated worktree execution, evidence persistence, replay checks, conservative unknown on unreproduced C001, and a model-only infra suggestion being rejected by deterministic evidence rules. Preserve these properties.

Needed from A: decision-rule fix, process cleanup fix, same-process adapter, and a declared scope for the production action/attribution path. C needs your reviewed failure/cause evidence, not guessed labels.
