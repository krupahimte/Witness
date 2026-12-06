"""Render the Investigation Detail page as one HTML document."""

from datetime import datetime
from html import escape
from urllib.parse import quote

from webui.data import AXIS_CHANGES, AXIS_LABEL, Investigation, Run

VERDICT_WORD = {"flake": "Flake", "regression": "Regression", "infra": "Infra",
                "unknown": "Unknown"}
ACTION_TEXT = {
    "quarantine_pr": "Propose a quarantine with an expiry date",
    "attribute": "Escalate with suspect commits. Never quarantine.",
    "escalate": "Escalate to a person",
}
STOP_TEXT = {
    "enough_evidence": "the answer was final",
    "answer_certain": "more runs could not change the answer",
    "budget_used": "the rerun budget was used up",
    "plan_finished": "every planned run was done",
}
KIND_TEXT = {"pass": "passed", "same": "failed the same way", "diff": "failed differently",
             "unclear": "failed, not compared", "skipped": "skipped", "error": "error",
             "timeout": "timed out"}


def e(value) -> str:
    return escape("" if value is None else str(value), quote=True)


def short(commit: str | None) -> str:
    return (commit or "")[:12]


def clock(stamp: str | None) -> str:
    if not stamp:
        return ""
    try:
        return datetime.fromisoformat(stamp).strftime("%H:%M:%S")
    except ValueError:
        return stamp


def day(stamp: str | None) -> str:
    try:
        return datetime.fromisoformat(stamp).strftime("%d %b %Y, %H:%M UTC")
    except (TypeError, ValueError):
        return ""


def icon(name: str, label: str = "") -> str:
    aria = f' role="img" aria-label="{e(label)}"' if label else ' aria-hidden="true"'
    return f'<svg class="i i-{name}"{aria}><use href="#{name}"/></svg>'


SYMBOLS = """
<svg width="0" height="0" class="defs" aria-hidden="true">
  <symbol id="same" viewBox="0 0 20 20"><path d="M5 5l10 10M15 5L5 15"/></symbol>
  <symbol id="pass" viewBox="0 0 20 20"><circle cx="10" cy="10" r="5.5"/></symbol>
  <symbol id="diff" viewBox="0 0 20 20"><path d="M10 4l6.5 11.5h-13z"/></symbol>
  <symbol id="unclear" viewBox="0 0 20 20"><path d="M5 5l10 10M15 5L5 15"/></symbol>
  <symbol id="error" viewBox="0 0 20 20"><path d="M6 4.5h8M6 10h6M6 15.5h8M6 4.5v11"/></symbol>
  <symbol id="timeout" viewBox="0 0 20 20"><path d="M4.5 4.5h11M10 4.5v11"/></symbol>
  <symbol id="skipped" viewBox="0 0 20 20"><path d="M4 16L16 4"/></symbol>
  <symbol id="ok" viewBox="0 0 16 16"><path d="M3 8.5l3 3 7-7"/></symbol>
  <symbol id="no" viewBox="0 0 16 16"><path d="M4 4l8 8M12 4l-8 8"/></symbol>
  <symbol id="copy" viewBox="0 0 16 16"><rect x="5" y="5" width="8.5" height="8.5" rx="1.2"/><path d="M3 10.5V3.8C3 3.4 3.4 3 3.8 3h6.7"/></symbol>
  <symbol id="arrow" viewBox="0 0 16 16"><path d="M3 8h10M9 4l4 4-4 4"/></symbol>
  <symbol id="doc" viewBox="0 0 16 16"><path d="M4 2.5h5.5L12.5 5.5v8H4z M9.5 2.5v3h3"/></symbol>
</svg>"""


def mark(run: Run, index: int) -> str:
    label = f"{AXIS_LABEL[run.axis]} attempt {run.attempt}: {KIND_TEXT[run.kind]}"
    ev = " ev" if run.evidence else ""
    return (f'<a class="mk k-{run.kind}{ev}" href="#run-{e(run.run_id)}" '
            f'title="{e(label)}">{icon(run.kind, label)}</a>')


def cell(inv: Investigation, runs: list[Run], axis: str, failing: bool) -> str:
    mine = sorted((r for r in runs if r.axis == axis), key=lambda r: r.attempt)
    if mine:
        return '<div class="marks">' + "".join(mark(r, i) for i, r in enumerate(mine)) + "</div>"
    if not failing:
        return '<span class="nr" title="no control runs on this axis">—</span>'
    if axis in inv.skipped_axes:
        return '<span class="nr warn">skipped: runs kept breaking</span>'
    if inv.status == "running":
        return '<span class="nr">pending</span>'
    return '<span class="nr">not run</span>'


def line_score(inv: Investigation) -> str:
    runs_for = inv.rules.get("axis_runs", {})
    heads = "".join(
        f'<th scope="col"><span class="ah">{e(AXIS_LABEL[a])}</span>'
        f'<span class="ap">{e(runs_for.get(a, "?"))} planned</span></th>' for a in inv.order)

    def totals(runs: list[Run]) -> str:
        p = sum(1 for r in runs if r.kind == "pass")
        s = sum(1 for r in runs if r.kind == "same")
        d = sum(1 for r in runs if r.kind in ("diff", "unclear"))
        differ = any(r.kind == "diff" for r in runs)
        cls = lambda n, hot: f'tot{" hot-" + hot if n and hot else ""}{"" if n else " z"}'
        return (f'<td class="{cls(p, "")}">{p}</td><td class="{cls(s, "same")}">{s}</td>'
                f'<td class="{cls(d, "diff" if differ else "")}">{d}</td>')

    red_cells = "".join(f"<td>{cell(inv, inv.red, a, True)}</td>" for a in inv.order)
    green_cells = "".join(f"<td>{cell(inv, inv.green, a, False)}</td>" for a in inv.order)
    green_row = ""
    if inv.last_green:
        green_row = (f'<tr class="ctl"><th scope="row" class="who"><b>Last good</b>'
                     f'<span class="role">control</span><code>{e(short(inv.last_green))}</code></th>'
                     f"{green_cells}{totals(inv.green)}</tr>")
    else:
        green_row = (f'<tr class="ctl"><th scope="row" class="who"><b>Last good</b>'
                     f'<span class="role">control</span></th><td colspan="{len(inv.order) + 3}">'
                     f'<span class="nr">No last good commit is known, so there are no control runs.</span></td></tr>')
    return f"""
<table class="ls">
  <caption class="sr">Reruns by commit and axis. Each mark is one saved run.</caption>
  <colgroup><col class="c-who">{"<col>" * len(inv.order)}<col class="c-tot"><col class="c-tot"><col class="c-tot"></colgroup>
  <thead><tr><th scope="col" class="who-h">Commit</th>{heads}
    <th scope="col" class="tot-h" title="passed">Pass</th>
    <th scope="col" class="tot-h" title="failed the same way as the original">Same</th>
    <th scope="col" class="tot-h" title="failed differently, or not yet compared">Other</th></tr></thead>
  <tbody>
    <tr><th scope="row" class="who"><b>Failing</b><span class="role">under test</span><code>{e(short(inv.commit))}</code></th>{red_cells}{totals(inv.red)}</tr>
    {green_row}
  </tbody>
</table>"""


def phone_score(inv: Investigation) -> str:
    """The same evidence for narrow screens: totals first, then one row per axis."""
    def tot(runs: list[Run]) -> str:
        p = sum(1 for r in runs if r.kind == "pass")
        s = sum(1 for r in runs if r.kind == "same")
        d = sum(1 for r in runs if r.kind in ("diff", "unclear"))
        return (f'<span><b>{p}</b>pass</span><span class="{"hs" if s else ""}"><b>{s}</b>same</span>'
                f'<span><b>{d}</b>other</span>')
    green_h = (f'<div class="pt ctl"><h3>Last good <code>{e(short(inv.last_green))}</code></h3>'
               f'<p>{tot(inv.green)}</p></div>') if inv.last_green else ""
    rows = "".join(
        f'<tr><th scope="row">{e(AXIS_LABEL[a])}</th><td>{cell(inv, inv.red, a, True)}</td>'
        f'<td class="ctl">{cell(inv, inv.green, a, False)}</td></tr>' for a in inv.order)
    return f"""
<div class="phone">
  <div class="ptots"><div class="pt"><h3>Failing <code>{e(short(inv.commit))}</code></h3><p>{tot(inv.red)}</p></div>{green_h}</div>
  <table class="pls"><thead><tr><th>Axis</th><th>Failing</th><th class="ctl">Last good</th></tr></thead><tbody>{rows}</tbody></table>
</div>"""


def legend(inv: Investigation) -> str:
    present = {r.kind for r in inv.runs}
    order = ["pass", "same", "diff", "unclear", "error", "timeout", "skipped"]
    items = [k for k in order if k in present or k in ("pass", "same", "diff")]
    parts = "".join(f'<li class="k-{k}">{icon(k)}{e(KIND_TEXT[k])}</li>' for k in items)
    return f'<ul class="legend">{parts}<li class="k-ev"><span class="evdot"></span>cited as evidence</li></ul>'


def ticks(used: int, total: int) -> str:
    n = max(total, used)
    return "".join(f'<i class="{"u" if i < used else ""}"></i>' for i in range(n))


def budget(inv: Investigation) -> str:
    cap = inv.rules.get("rerun_budget", 0)
    used = len(inv.red)
    ctl = len(inv.green)
    v = (inv.verdict or {}).get("verdict")
    ctl_cap = {"regression": inv.rules.get("control_runs"),
               "flake": inv.rules.get("flake_control_runs")}.get(v)
    check = {"regression": "regression check", "flake": "flake check"}.get(v)
    if ctl_cap:
        control = (f'<div class="ticks" role="img" aria-label="{ctl} of {ctl_cap} control runs">'
                   f'{ticks(ctl, ctl_cap)}</div><b>{ctl} / {ctl_cap}</b>')
        cap_note = f"Control runs on the last good commit are extra to the budget; the {check} allows {ctl_cap}."
    else:
        control = f'<span class="nr">{ctl} run{"s" if ctl != 1 else ""}</span><b></b>'
        cap_note = ("Control runs on the last good commit are extra to the budget: "
                    f"up to {inv.rules.get('control_runs', '?')} for a regression check, "
                    f"{inv.rules.get('flake_control_runs', '?')} for a flake check.")
    return f"""
<div class="budget">
  <div class="bud"><span>Reruns</span><div class="ticks" role="img" aria-label="{used} of {cap} reruns used">{ticks(used, cap)}</div><b>{used} / {cap}</b></div>
  <div class="bud ctlb"><span>Control</span>{control}</div>
  <p class="cap">{cap_note}</p>
</div>"""


def stop_note(inv: Investigation) -> str:
    unrun = [AXIS_LABEL[a] for a in inv.order if not any(r.axis == a for r in inv.red)]
    if inv.status == "running":
        nxt = unrun[0] if unrun else None
        return (f'<p class="stop live"><span class="pulse"></span><b>Reruns in progress.</b> '
                f'{len(inv.runs)} saved so far{f"; {e(nxt.lower())} is still to come" if nxt else ""}. '
                f"No verdict until the harness stops.</p>")
    if inv.status == "incomplete":
        return ('<p class="stop warn">This investigation has no closing entry and no summary. '
                "It may have been interrupted; treat the evidence as partial.</p>")
    why = STOP_TEXT.get(inv.stop_reason or "", inv.stop_reason or "it finished")
    skipped = [AXIS_LABEL[a] for a in inv.skipped_axes]
    unrun = [a for a in unrun if a not in skipped]
    text = f"Stopped after {len(inv.runs)} run{'s' if len(inv.runs) != 1 else ''}: <b>{e(why)}</b>."
    if unrun:
        text += f" {e(join(unrun))} {'was' if len(unrun) == 1 else 'were'} not needed."
    if skipped:
        text += f" {e(join(skipped))} skipped after repeated errors or timeouts."
    if inv.control_note:
        text += f" {e(inv.control_note)}"
    return f'<p class="stop">{text}</p>'


def integrity_note(inv: Investigation) -> str:
    """Say plainly when the saved evidence is not all there."""
    problems = []
    if inv.runs_unreadable:
        problems.append(e(inv.runs_unreadable) + ".")
    if inv.damaged_lines:
        n = len(inv.damaged_lines)
        where = ", ".join(str(x) for x in inv.damaged_lines[:8]) + ("…" if n > 8 else "")
        problems.append(f"{n} line{'s' if n != 1 else ''} of <code>run_results.jsonl</code> "
                        f"{'are' if n != 1 else 'is'} damaged and not shown (line {where}).")
    if inv.unfinished_line and inv.status != "running":
        problems.append("The last line of <code>run_results.jsonl</code> was cut off mid-write and is not shown.")
    if inv.missing_evidence_runs:
        n = len(inv.missing_evidence_runs)
        problems.append(f"The verdict cites {n} run{'s' if n != 1 else ''} that "
                        f"{'are' if n != 1 else 'is'} not in the saved runs.")
    if not problems:
        return ""
    return (f'<div class="integrity" role="alert">{icon("no")}<p><b>Evidence is incomplete.</b> '
            f'{" ".join(problems)} The marks and totals leave these out; check the run folder '
            f'before acting on the verdict.</p></div>')


def join(items: list[str]) -> str:
    items = [i.lower() if n else i for n, i in enumerate(items)]
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def verdict_block(inv: Investigation) -> str:
    if not inv.verdict:
        if inv.status == "running":
            return """
<aside class="verdict pending" aria-labelledby="vh" id="live-verdict">
  <h2 id="vh" class="v">No verdict yet</h2>
  <p class="signoff"><span class="pulse"></span>In progress · the harness decides when reruns stop</p>
  <p>Witness gives no verdict while evidence is still coming in. The marks to the left fill in as each run is saved.</p>
</aside>"""
        return """
<aside class="verdict pending" aria-labelledby="vh" id="live-verdict">
  <h2 id="vh" class="v">No verdict saved</h2>
  <p class="signoff">Nothing was decided</p>
  <p>The run folder holds no verdict. Check the audit log for where it stopped.</p>
</aside>"""
    v = inv.verdict["verdict"]
    rule = inv.rule
    conds = "".join(
        f'<li class="{"" if c.met is None else ("met" if c.met else "unmet")}">'
        f'<span>{"" if c.met is None else icon("ok" if c.met else "no")}{e(c.text)}</span>'
        f"<b>{e(c.value)}</b></li>" for c in rule.conditions) if rule else ""
    n_ev = len(inv.verdict.get("evidence") or [])
    ev_link = (f'<a class="evlink" href="#runs">Open the {n_ev} evidence run{"s" if n_ev != 1 else ""} '
               f'{icon("arrow")}</a>') if n_ev else '<p class="evlink none">No runs are cited: this verdict needed none.</p>'
    models = model_line(inv)
    return f"""
<aside class="verdict v-{e(v)}" aria-labelledby="vh" id="live-verdict">
  <h2 id="vh" class="v">{e(VERDICT_WORD.get(v, v))}</h2>
  <p class="signoff"><b>Final</b> · decided by the harness under rule {rule.number}, not by a model</p>
  <p class="rule">{"" if rule.title.lower() == v else f"<b>{e(rule.title)}.</b> "}{e(rule.summary)}</p>
  <ul class="conds">{conds}</ul>
  {ev_link}
  {models}
  {explanation_line(inv)}
  {owner(inv)}
</aside>"""


def model_line(inv: Investigation) -> str:
    decide = (f"{e(inv.decide)} ({inv.decide_conf:.2f})" if inv.decide and inv.decide_conf is not None
              else e(inv.decide) if inv.decide else "none")
    order = {"rules": "rules.yaml", "llm": "the agent model"}.get(inv.order_source or "", inv.order_source or "not recorded")
    reason = f" ({e(inv.order_reason)})" if inv.order_reason else ""
    return f"""
<dl class="models">
  <dt>Proposed by models</dt>
  <dd>Decide route: <b>{decide}</b>. Axis order from <b>{e(order)}</b>{reason}. Proposals change the order of the reruns, never the verdict.</dd>
</dl>"""


def explanation_line(inv: Investigation) -> str:
    """Who wrote the words in the proposal or escalation. Never who decided the verdict."""
    src = inv.explanation_source
    if src == "code":
        who = "Written by code from the evidence; no model wrote it."
    elif src == "llm":
        passed = [t for t in inv.text_checks if t.allowed]
        guard = (f"It passed the guard check ({e(passed[-1].details.get('guard', {}).get('model') or 'guard model')})."
                 if passed else "No passed guard check is in the audit log.")
        who = f"Written by the agent model, then checked before use. {guard}"
    else:
        return ""
    return f'<p class="expl"><b>Explanation</b> {who}</p>'


def owner(inv: Investigation) -> str:
    doc = ""
    if inv.document in ("proposal.md", "escalation.md"):
        name = "quarantine proposal" if inv.document == "proposal.md" else "escalation"
        doc = (f'<a class="btn" href="file/{quote(inv.document)}">{icon("doc")}Read the {name}</a>')
    if inv.prs:
        last = inv.prs[-1]
        state = f"Pull request opened after approval. {e(last.summary)}"
    elif inv.approvals:
        last = inv.approvals[-1]
        state = f"Approved by a person at {e(day(last.time))}. {e(last.summary)}"
    elif inv.needs_approval:
        if inv.outcome == "quarantine_proposal":
            exp = f" It would expire on {e(inv.expires)}." if inv.expires else ""
            state = f"<b>Waiting for a person.</b> Nothing has been changed; the quarantine is a draft.{exp}"
        else:
            state = "<b>Waiting for a person.</b> Nothing was posted or changed. A person decides what happens next."
    else:
        state = "No person has acted on this yet."
    action = ACTION_TEXT.get(inv.verdict.get("action"), inv.verdict.get("action"))
    return f"""
<div class="owner">
  <p class="act">Next step: <b>{e(action)}</b></p>
  <p class="who-owns">{state}</p>
  {doc}
  <p class="cli">Approving happens in the CLI (<code>python -m witness.pr</code>), never on this page.</p>
</div>"""


def suspects_col(inv: Investigation, repo_known: bool = False) -> str:
    s = inv.suspects
    if not s:
        if inv.verdict and inv.verdict["verdict"] == "regression":
            body = '<p class="empty">No suspects file was saved for this regression.</p>'
        elif inv.status == "running":
            body = '<p class="empty">Suspect commits are ranked only if the verdict is a regression.</p>'
        else:
            body = ('<p class="empty">Suspect commits are only ranked for a regression. '
                    "This investigation did not need them.</p>")
        return f'<section class="col" aria-labelledby="sh"><h2 id="sh">Suspect commits</h2>{body}</section>'
    cands = {c["commit"]: c for c in s.get("candidates", [])}
    rows = []
    top = max((x["score"] for x in s.get("suspects", [])), default=0) or 1
    for n, sus in enumerate(s.get("suspects", []), 1):
        c = cands.get(sus["commit"], {})
        width = max(4, round(100 * sus["score"] / top))
        bar = f'<span class="bar" aria-hidden="true"><i class="w{width // 4 * 4}"></i></span>'
        if repo_known:
            diff = f'<a class="diff" href="diff/{e(sus["commit"])}">Diff</a>'
        else:
            diff = f'<span class="diff off" title="The repo checkout is not known to this server">git show {e(short(sus["commit"]))}</span>'
        what = ", ".join(c.get("symbols") or []) or ", ".join(c.get("files") or []) or sus["symbol"]
        kind = "function" if c.get("symbols") else "file only"
        rows.append(f"""<li><span class="n">{n}</span><code>{e(short(sus['commit']))}</code><span class="s">{sus['score']:.1f}</span>{bar}
          <small>{f"“{e(c.get('subject'))}” · " if c.get('subject') else ""}changed <code>{e(what)}</code> ({kind}) · {diff}</small></li>""")
    method = {"coverage": "by coverage", "stack_fallback": "by stack trace", "none": "not ranked"}.get(s.get("method"), s.get("method"))
    body = f'<ol class="sus">{"".join(rows)}</ol>' if rows else f'<p class="empty">{e(s.get("note"))}</p>'
    return f"""
<section class="col" aria-labelledby="sh">
  <h2 id="sh">Suspect commits <small>{e(method)} · {len(s.get('window', []))} in window</small></h2>
  {body}
  <p class="note">Suspects, not proven causes: {e(s.get('note'))}.</p>
</section>"""


def recipe_col(inv: Investigation) -> str:
    r = inv.recipe
    if not r or not r.get("steps"):
        msg = ("The recipe is written when the investigation ends." if inv.status == "running"
               else "No reproduction recipe was saved for this investigation.")
        return f'<section class="col recipe" aria-labelledby="rh"><h2 id="rh">Reproduction recipe</h2><p class="empty">{msg}</p></section>'
    steps = []
    for n, s in enumerate(r["steps"], 1):
        seen = ", ".join(f"{k} {v}" for k, v in s["outcomes"].items())
        exact = "" if s.get("exact", True) else '<p class="warn">Not exact: the recorded order cannot be repeated exactly.</p>'
        cmd = (f"git worktree add --detach /tmp/witness-repro {s['commit']}\n"
               f"cd /tmp/witness-repro\n{s['command']}\n"
               f"cd - && git worktree remove --force /tmp/witness-repro")
        steps.append(f"""
<details class="step"{" open" if n == 1 else ""}>
  <summary><span class="sn">Step {n}</span> {e(AXIS_LABEL.get(s['axis'], s['axis']))} on <code>{e(short(s['commit']))}</code><span class="seen">{e(seen)}</span></summary>
  {exact}
  <div class="cmd"><pre id="cmd-{n}">{e(cmd)}</pre><button type="button" class="copy" data-copy="cmd-{n}">{icon("copy")}<span>Copy</span></button></div>
</details>""")
    return f"""
<section class="col recipe" aria-labelledby="rh">
  <h2 id="rh">Reproduction recipe <small>{len(r['steps'])} step{'s' if len(r['steps']) != 1 else ''} · <a href="file/recipe.md">recipe.md</a></small></h2>
  {''.join(steps)}
  <p class="note">Run with the target repo's own Python. Witness never runs this text; it is here so a person can check the claim.</p>
</section>"""


def actor_name(x) -> str:
    return "person (web)" if x.actor == "human" and x.details.get("via") == "web" else x.actor


def audit_item(x) -> str:
    denied = x.allowed is False
    tag = '<span class="denied-tag">denied</span>' if denied else ""
    return (f'<li class="a-{e(x.actor)}{" denied" if denied else ""}"><code>{x.seq}</code>'
            f'<time datetime="{e(x.time)}">{e(clock(x.time))}</time>'
            f'<span><b class="actor">{e(actor_name(x))}</b> {tag}{e(x.summary)}</span></li>')


def audit_col(inv: Investigation) -> str:
    if inv.audit_problems:
        status = (f'<span class="chain bad">{icon("no")}chain broken</span>')
        problems = "".join(f"<li>{e(p)}</li>" for p in inv.audit_problems)
        extra = f'<ul class="problems">{problems}</ul>'
    elif not inv.audit:
        status, extra = '<span class="chain">no log</span>', '<p class="empty">No audit log in this folder.</p>'
    elif inv.audit_closed:
        status, extra = f'<span class="chain good">{icon("ok")}chain intact · closed</span>', ""
    else:
        status = f'<span class="chain open">{icon("ok")}chain intact · still open</span>'
        extra = ('<p class="note">No closing entry yet. Lines cut from the very end would not show '
                 "in the chain, so this is only complete once it closes.</p>" if inv.status != "running" else "")
    items = "".join(audit_item(x) for x in inv.audit)
    return f"""
<section class="col" aria-labelledby="ah" id="live-audit">
  <h2 id="ah">Audit log {status}</h2>
  {extra}
  <ol class="audit">{items}</ol>
  <p class="note">{len(inv.audit)} entries, hash-chained. Who did what: <b>witness</b>, <b>agent</b> or a person (<b>human</b>, or <b>person (web)</b> from this UI). Denied actions are marked in red.</p>
</section>"""


def damaged_count(inv: Investigation) -> str:
    n = len(inv.damaged_lines)
    return f" · {n} damaged line{'s' if n != 1 else ''} not shown" if n else ""


def ledger(inv: Investigation) -> str:
    if not inv.runs:
        msg = "No runs saved yet." if inv.status == "running" else "This investigation saved no runs."
        return f'<section class="ledger" id="runs" aria-labelledby="lh"><h2 id="lh">Runs</h2><p class="empty">{msg}</p></section>'
    rows = []
    for r in inv.runs:
        setting = []
        if r.seed is not None:
            setting.append(f"seed {r.seed}")
        if r.workers > 1:
            setting.append(f"{r.workers} workers")
        setting += [f"{k}={v}" for k, v in sorted(r.env.items())]
        where = f"{r.error_type or ''}{' at ' + r.location if r.location else ''}"
        rows.append(f"""
<tr id="run-{e(r.run_id)}" class="k-{r.kind}{' ev' if r.evidence else ''}">
  <td class="o"><span class="oc">{icon(r.kind)}<span>{e(KIND_TEXT[r.kind])}</span></span></td>
  <td><code>{e(short(r.commit))}</code> <span class="role">{'failing' if r.on_failing else 'last good'}</span></td>
  <td>{e(AXIS_LABEL[r.axis])} <span class="att">#{r.attempt}</span></td>
  <td class="set">{e(', '.join(setting) or 'default')}</td>
  <td class="num">{r.duration_s:.2f} s</td>
  <td>{'<span class="evtag">evidence</span>' if r.evidence else ''}</td>
  <td><details><summary>Output</summary><p class="where">{e(where) or 'no failure details'} · exit {e(r.exit_status) if r.exit_status is not None else 'none'}</p><pre>{e(r.output_tail.strip()[-1200:]) or '(no output saved)'}</pre><p class="rid">run <code>{e(r.run_id)}</code></p></details></td>
</tr>""")
    return f"""
<section class="ledger" id="runs" aria-labelledby="lh">
  <h2 id="lh">Runs <small>{len(inv.runs)} saved in order{damaged_count(inv)} · <code>run_results.jsonl</code></small></h2>
  <div class="tbl"><table>
    <thead><tr><th scope="col">Outcome</th><th scope="col">Commit</th><th scope="col">Axis</th><th scope="col">Setting</th><th scope="col" class="num">Time</th><th scope="col"><span class="sr">Evidence</span></th><th scope="col"><span class="sr">Details</span></th></tr></thead>
    <tbody>{''.join(rows)}</tbody>
  </table></div>
</section>"""


NAV = [("/", "Investigations"), ("/quarantines", "Quarantines"), ("/start", "Start an investigation"),
       ("/demo", "Demo"), ("/allowlist", "Allowlist check")]


def nav(current: str = "") -> str:
    """The rail's page links. `current` is the path of the page being shown."""
    on = ' class="on" aria-current="page"'
    items = "".join(f'<li><a href="{href}"{on if href == current else ""}>{e(label)}</a></li>'
                    for href, label in NAV)
    return f'<ul class="pages">{items}</ul>'


def rail(inv: Investigation, others: list[tuple[str, str, str | None]]) -> str:
    items = []
    for folder, test, verdict in others:
        cur = ' aria-current="page" class="on"' if folder == inv.folder else ""
        name = (test or folder).split("::")[-1]
        tag = VERDICT_WORD.get(verdict, {"running": "Running", "check": "Check"}.get(verdict, "No verdict"))
        items.append(f'<li><a href="/investigation/{quote(folder)}/"{cur}><span class="t">{e(name)}</span>'
                     f'<span class="vt vt-{e(verdict or "none")}">{e(tag)}</span></a></li>')
    syn = ('<p class="syn"><b>Synthetic demo data</b>Built by <code>demo/make_demo.py</code>. Not a real project.</p>'
           if inv.synthetic else "")
    return f"""
<nav class="rail" aria-label="Investigations">
  <a class="mark" href="/">Witness</a>
  {nav()}
  <h2 class="rh">Investigations <span>{len(others)}</span></h2>
  <ul>{''.join(items)}</ul>
  {syn}
</nav>"""


def status_line(inv: Investigation) -> str:
    if inv.status == "running":
        return f'<span class="st live"><span class="pulse"></span><b>Running</b> since {e(clock(inv.started))} UTC · updates every 4 s</span>'
    if inv.status == "finished":
        return f'<span class="st done"><i></i><b>Finished</b> {e(day(inv.ended))}</span>'
    return '<span class="st warn"><b>Incomplete</b> · no closing entry</span>'


def repo_meta(inv: Investigation, orig: str) -> str:
    if inv.command_check:
        return "<span>No test was run: this folder records one checked command</span>"
    return (f"<span>Repo <b>{e(inv.repo or 'not recorded')}</b></span>"
            f"<span>Failing <code>{e(short(inv.commit))}</code></span>"
            f"<span>Last good <code>{e(short(inv.last_green)) or 'none'}</code></span>{orig}")


def check_panel(inv: Investigation) -> str:
    """A `witness.agent propose` folder: one command, checked by both layers, never run."""
    rows = []
    for x in inv.actions:
        d = x.details
        allow = d.get("allowlist") or {}
        guard = d.get("guard")
        argv = d.get("argv") or []
        layer = {"hard_deny": "Hard deny (written in code)", "allow_rule": f"Allow rule {allow.get('rule')}",
                 "default_deny": "Denied by default: no allow rule matches"}.get(allow.get("layer"), allow.get("layer") or "")
        if guard:
            g = f"{e(guard.get('reason'))}"
        elif allow.get("allowed") is False:
            g = "Not asked: the allowlist refused the command first, so no model saw it."
        else:
            g = "Not recorded."
        word = "Allowed" if x.allowed else "Denied"
        after = ("It waits for a person's approval and was not run." if x.allowed
                 else "Nothing ran.")
        rows.append(f"""
<div class="check {'ok' if x.allowed else 'no'}">
  <p class="cw">{word}</p>
  <pre class="argv">{e(' '.join(argv))}</pre>
  <dl>
    <dt>Purpose</dt><dd>{e(d.get('purpose'))}</dd>
    <dt>Layer 1 · allowlist</dt><dd>{e(layer)}{': ' + e(allow.get('reason')) if allow.get('reason') else ''}</dd>
    <dt>Layer 2 · guard model</dt><dd>{g}</dd>
  </dl>
  <p class="after">{after}</p>
</div>""")
    return f"""
<section class="board" aria-labelledby="bh">
  <h2 id="bh">Command check <small>an agent asked to run a command · <code>witness.agent propose</code></small></h2>
  {''.join(rows)}
  <p class="note">The allowlist runs first and needs no model. Only a command it allows is shown to the guard model, and even then a person must approve it.</p>
</section>"""


def render(inv: Investigation, others: list[tuple[str, str, str | None]], repo_known: bool = False) -> str:
    orig = ""
    if inv.original_type:
        loc = f' at <code>{e(inv.original_location)}</code>' if inv.original_location else ""
        orig = f'<span>Original failure <b>{e(inv.original_type)}</b>{loc}</span>'
    live = ' data-live="4000"' if inv.status == "running" else ""
    syn = '<span class="syntag">Synthetic</span>' if inv.synthetic else ""
    title = inv.test_id or ("Command check" if inv.command_check else inv.folder)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(title)} · Witness</title>
<link rel="stylesheet" href="/static/app.css">
<script src="/static/app.js" defer></script>
</head>
<body{live}>
{SYMBOLS}
<a class="skip" href="#main">Skip to the investigation</a>
<div class="shell">
{rail(inv, others)}
<main id="main">
  <header class="head">
    <p class="crumb"><a href="/">Investigations</a> / {e(inv.failure_id or inv.folder)}</p>
    <h1><code>{e(title)}</code></h1>
    <div class="meta" id="live-meta">
      {syn}
      {repo_meta(inv, orig)}
      {status_line(inv)}
    </div>
  </header>

  {check_panel(inv) + '<div class="lower one">' + audit_col(inv) + '</div>' if inv.command_check else main_body(inv, repo_known)}
  <footer class="foot">Run folder <code>{e(inv.folder)}</code>. Read-only: this page changes nothing.</footer>
</main>
</div>
</body>
</html>"""


def main_body(inv: Investigation, repo_known: bool) -> str:
    return f"""
  <div class="hero">
    <section class="board" aria-labelledby="bh" id="live-board">
      <h2 id="bh">Evidence by axis <small>{len(inv.runs)} run{'s' if len(inv.runs) != 1 else ''} saved · select a mark to open its run</small></h2>
      <div class="lswrap">{line_score(inv)}</div>
      {phone_score(inv)}
      {legend(inv)}
      {stop_note(inv)}
      {integrity_note(inv)}
      {budget(inv)}
    </section>
    {verdict_block(inv)}
  </div>

  <div class="lower">
    {suspects_col(inv, repo_known)}
    {recipe_col(inv)}
    {audit_col(inv)}
  </div>

  {ledger(inv)}"""
