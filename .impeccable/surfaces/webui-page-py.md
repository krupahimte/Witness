---
version: 1
slug: "webui-page-py"
primary_target: "webui/page.py"
related_targets: []
---

# Investigation Detail

Scope: the Investigation Detail screen of the Witness web UI (one investigation run folder). Mode: Operate.

Audience and job: an on-call developer or release engineer reviewing how Witness reached a verdict on one failing test, then deciding (outside this screen, through the existing CLI) whether to approve a quarantine proposal or act on an escalation. Secondary: judges reading the same screen on the synthetic demo.

Content: only what the run folder holds (audit.jsonl, run_results.jsonl, investigation.json, recipe.json, suspects.json, agent_report.json, proposal.md / escalation.md). Read-only; no backend changes. Synthetic data is labelled.

Constraints: PRODUCT.md Screen Rules 1-8. No metric is added without data behind it.

Unresolved: approval actions stay in the CLI (`witness.pr`); the page shows approval state, it does not perform it. Investigation list and other pages are not designed yet.

## Direction contract

THESIS: The investigation is scored like a game: a two-row line score (failing commit against last good commit) by five axis columns, one scorer's mark per rerun, so the comparison that decides the verdict is visible before any prose. It refuses the category default of a run table with a coloured verdict pill.

OWN-WORLD: Scoreboard green (#123c2f) rail and verdict block; cool white board (#fbfcfb) on a pale green-grey ground; ink #14201b; vermilion #d4442a for failed-the-same-way, amber #c48a10 for failed-differently, muted sage for not-run. Barlow Condensed for numerals, column heads and the verdict word; Public Sans for prose; JetBrains Mono only for commits, IDs and commands. Hairline rules, 4px radii, drawn SVG marks.

STORY: The visitor sees what test, which commits and whether the investigation is still running; reads the line score and totals; reads the verdict with its deciding rule and conditions; opens any mark's saved run; copies the recipe; checks suspects and the audit chain; sees who owns the next decision.

FIRST VIEWPORT: Left green rail (navigation, synthetic label). Header: test ID, repo, commits, original error type and location, status. Hero row: line score board (two-thirds) with legend, early-stop note and budget ticks; verdict block (one third) with FINAL or IN PROGRESS, verdict word at 64px, deciding rule, condition counts, model proposals line, evidence link, decision owner. Below: suspects, recipe, audit in three columns; the run ledger follows.

FORM: Scorekeeping line score, grounded candidate 6 of 7. seed:caa0e7af585ca9e0

FINISH: unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance
