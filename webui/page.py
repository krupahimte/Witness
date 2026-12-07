"""Render the Investigation Detail page as one HTML document.

Reading order, at every width: Answer (the verdict and why) -> Proof (the reruns by axis)
-> Decision (who acts next) -> How Witness got here (triage.json / prediction.json)
-> Receipts (suspects, recipe, audit log, every saved run).
"""

from datetime import date, datetime
from html import escape
from urllib.parse import quote

from webui import actions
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
SOON_DAYS = 3
NOT_MEASURED = "not measured"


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
  <symbol id="unclear" viewBox="0 0 20 20"><path d="M7 7.2a3 3 0 1 1 4.2 2.8c-.8.4-1.2 1-1.2 1.8v.7M10 15.6v.1"/></symbol>
  <symbol id="error" viewBox="0 0 20 20"><path d="M6 4.5h8M6 10h6M6 15.5h8M6 4.5v11"/></symbol>
  <symbol id="timeout" viewBox="0 0 20 20"><path d="M4.5 4.5h11M10 4.5v11"/></symbol>
  <symbol id="skipped" viewBox="0 0 20 20"><path d="M4 16L16 4"/></symbol>
  <symbol id="ok" viewBox="0 0 16 16"><path d="M3 8.5l3 3 7-7"/></symbol>
  <symbol id="no" viewBox="0 0 16 16"><path d="M4 4l8 8M12 4l-8 8"/></symbol>
  <symbol id="copy" viewBox="0 0 16 16"><rect x="5" y="5" width="8.5" height="8.5" rx="1.2"/><path d="M3 10.5V3.8C3 3.4 3.4 3 3.8 3h6.7"/></symbol>
  <symbol id="arrow" viewBox="0 0 16 16"><path d="M3 8h10M9 4l4 4-4 4"/></symbol>
  <symbol id="doc" viewBox="0 0 16 16"><path d="M4 2.5h5.5L12.5 5.5v8H4z M9.5 2.5v3h3"/></symbol>
  <symbol id="v-regression" viewBox="0 0 16 16"><rect x="2.5" y="2.5" width="11" height="11" rx="1.5"/><path d="M5.5 5.5l5 5M10.5 5.5l-5 5"/></symbol>
  <symbol id="v-flake" viewBox="0 0 16 16"><path d="M1.5 6.5c2-2.6 4.5-2.6 6.5 0s4.5 2.6 6.5 0M1.5 10.5c2-2.6 4.5-2.6 6.5 0s4.5 2.6 6.5 0"/></symbol>
  <symbol id="v-infra" viewBox="0 0 16 16"><path d="M5.5 1.5v4M10.5 1.5v4M3.5 5.5h9v2.5a4.5 4.5 0 0 1-9 0zM8 12.5v2"/></symbol>
  <symbol id="v-unknown" viewBox="0 0 16 16"><circle cx="8" cy="8" r="6.5"/><path d="M6.1 6.3a1.95 1.95 0 1 1 2.7 1.8c-.5.2-.8.6-.8 1.1v.5M8 11.6v.1"/></symbol>
  <symbol id="v-denied" viewBox="0 0 16 16"><circle cx="8" cy="8" r="6.5"/><path d="M3.4 3.4l9.2 9.2"/></symbol>
  <symbol id="v-allowed" viewBox="0 0 16 16"><circle cx="8" cy="8" r="6.5"/><path d="M5 8.3l2 2 4-4.3"/></symbol>
  <symbol id="v-none" viewBox="0 0 16 16"><circle cx="8" cy="8" r="6.5"/><path d="M5 8h6"/></symbol>
  <symbol id="v-running" viewBox="0 0 16 16"><circle cx="8" cy="8" r="6.5"/><path d="M8 4.5V8l2.5 1.5"/></symbol>
</svg>"""


def vchip(key: str, word: str | None = None, extra: str = "") -> str:
    """A verdict or state chip: always the word and a drawn glyph, never colour alone.
    Keeps the `lv lv-<key>` classes the list has always used."""
    glyph = {"regression": "v-regression", "flake": "v-flake", "infra": "v-infra",
             "unknown": "v-unknown", "check": "v-denied", "denied": "v-denied",
             "allowed": "v-allowed", "running": "v-running"}.get(key, "v-none")
    text = word or VERDICT_WORD.get(key, key)
    return f'<span class="lv lv-{e(key)}{extra}">{icon(glyph)}{e(text)}</span>'


# ---- Proof: the line score -------------------------------------------------------------------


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


def counts(runs: list[Run]) -> tuple[int, int, int, bool]:
    p = sum(1 for r in runs if r.kind == "pass")
    s = sum(1 for r in runs if r.kind == "same")
    d = sum(1 for r in runs if r.kind in ("diff", "unclear"))
    return p, s, d, any(r.kind == "diff" for r in runs)


def line_score(inv: Investigation) -> str:
    runs_for = inv.rules.get("axis_runs", {})
    heads = "".join(
        f'<th scope="col"><span class="ah">{e(AXIS_LABEL[a])}</span>'
        f'<span class="ax">{e(AXIS_CHANGES[a])}</span>'
        f'<span class="ap">{e(runs_for.get(a, "?"))} planned</span></th>' for a in inv.order)

    def totals(runs: list[Run]) -> str:
        p, s, d, differ = counts(runs)
        cls = lambda n, hot: f'tot{" hot-" + hot if n and hot else ""}{"" if n else " z"}'
        return (f'<td class="{cls(p, "")}">{p}</td><td class="{cls(s, "same")}">{s}</td>'
                f'<td class="{cls(d, "diff" if differ else "")}">{d}</td>')

    red_cells = "".join(f"<td>{cell(inv, inv.red, a, True)}</td>" for a in inv.order)
    green_cells = "".join(f"<td>{cell(inv, inv.green, a, False)}</td>" for a in inv.order)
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
    <th scope="col" class="tot-h"><abbr title="passed">Pass</abbr></th>
    <th scope="col" class="tot-h"><abbr title="failed the same way as the original">Same</abbr></th>
    <th scope="col" class="tot-h"><abbr title="failed differently, or not yet compared">Other</abbr></th></tr></thead>
  <tbody>
    <tr><th scope="row" class="who"><b>Failing</b><span class="role">under test</span><code>{e(short(inv.commit))}</code></th>{red_cells}{totals(inv.red)}</tr>
    {green_row}
  </tbody>
</table>"""


def phone_score(inv: Investigation) -> str:
    """The same evidence for narrow screens: totals first, then one row per axis."""
    def tot(runs: list[Run]) -> str:
        p, s, d, differ = counts(runs)
        return (f'<span><b>{p}</b>pass</span><span class="{"hs" if s else ""}"><b>{s}</b>same</span>'
                f'<span class="{"hd" if d and differ else ""}"><b>{d}</b>other</span>')
    green_h = (f'<div class="pt ctl"><h3>Last good <code>{e(short(inv.last_green))}</code></h3>'
               f'<p>{tot(inv.green)}</p></div>') if inv.last_green else ""
    rows = "".join(
        f'<tr><th scope="row">{e(AXIS_LABEL[a])}<small>{e(AXIS_CHANGES[a])}</small></th>'
        f'<td>{cell(inv, inv.red, a, True)}</td>'
        f'<td class="ctl">{cell(inv, inv.green, a, False)}</td></tr>' for a in inv.order)
    return f"""
<div class="phone">
  <div class="ptots"><div class="pt"><h3>Failing <code>{e(short(inv.commit))}</code></h3><p>{tot(inv.red)}</p></div>{green_h}</div>
  <table class="pls"><thead><tr><th scope="col">Axis</th><th scope="col">Failing</th><th scope="col" class="ctl">Last good</th></tr></thead><tbody>{rows}</tbody></table>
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


def infra_route(inv: Investigation) -> bool:
    return (inv.triage or {}).get("route") == "infra_rule"


def proof(inv: Investigation) -> str:
    n = len(inv.runs)
    if not inv.runs and infra_route(inv):
        reasons = "".join(f"<li>{e(r)}</li>" for r in (inv.triage.get("infra") or {}).get("reasons") or [])
        return f"""
<section class="card board" aria-labelledby="bh" id="live-board">
  <h2 id="bh">Proof <small>no reruns</small></h2>
  <p class="stop">No reruns: the deterministic infra rule fired on the CI failure, so no rerun could make this a flake or a regression.</p>
  {f'<ul class="reasons">{reasons}</ul>' if reasons else ''}
</section>"""
    return f"""
<section class="card board" aria-labelledby="bh" id="live-board">
  <h2 id="bh">Proof <small>{n} run{'s' if n != 1 else ''} saved{' · replayed' if inv.replayed else ''} · select a mark to open its run</small></h2>
  <div class="lswrap">{line_score(inv)}</div>
  {phone_score(inv)}
  {legend(inv)}
  {stop_note(inv)}
  {integrity_note(inv)}
  {budget(inv)}
</section>"""


# ---- Answer ------------------------------------------------------------------------------------


def not_reproduced(inv: Investigation) -> bool:
    return bool(inv.rule) and inv.rule.title == "No reproduction"


def answer(inv: Investigation) -> str:
    if not inv.verdict:
        if inv.status == "running":
            return """
<aside class="card verdict pending" aria-labelledby="vh" id="live-verdict">
  <h2 class="lbl">Answer</h2>
  <p id="vh" class="v">""" + vchip("running", "No verdict yet") + """</p>
  <p class="signoff"><span class="pulse"></span>In progress · the harness decides when reruns stop</p>
  <p>Witness gives no verdict while evidence is still coming in. The marks below fill in as each run is saved.</p>
</aside>"""
        return """
<aside class="card verdict pending" aria-labelledby="vh" id="live-verdict">
  <h2 class="lbl">Answer</h2>
  <p id="vh" class="v">""" + vchip("none", "No verdict saved") + """</p>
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
    if n_ev:
        ev_link = (f'<a class="evlink" href="#runs">Open the {n_ev} evidence run{"s" if n_ev != 1 else ""} '
                   f'{icon("arrow")}</a>')
    elif inv.runs:
        n = len(inv.runs)
        ev_link = (f'<p class="evlink none">No run is cited as evidence: none failed the way the original did. '
                   f'<a href="#runs">Open the {n} saved run{"s" if n != 1 else ""} {icon("arrow")}</a></p>')
    else:
        ev_link = '<p class="evlink none">No runs are cited: this verdict needed none.</p>'
    head = (f"<b>{e(rule.title)}:</b> " if rule.title.lower() != v else "")
    summary = rule.summary
    if not_reproduced(inv):
        head, summary = "<b>No reproduction:</b> ", "the failure did not recur. " + tally(inv) + \
            " Witness escalates to a person instead of calling it a flake."
    action = ACTION_TEXT.get(inv.verdict.get("action"), inv.verdict.get("action"))
    return f"""
<aside class="card verdict v-{e(v)}" aria-labelledby="vh" id="live-verdict">
  <h2 class="lbl">Answer</h2>
  <div class="vrow">
    <p id="vh" class="v">{vchip(v)}</p>
    <p class="signoff"><b>Final</b> · decided by the harness under rule {rule.number}, not by a model</p>
  </div>
  <p class="rule">{head}{e(summary)}</p>
  <p class="act">Action: <b>{e(action)}</b></p>
  <ul class="conds">{conds}</ul>
  {ev_link}
  {model_line(inv)}
  {explanation_line(inv)}
</aside>"""


def tally(inv: Investigation) -> str:
    """'8 passed, 6 errored (3 axes skipped).' for the failing commit's reruns."""
    words = {"pass": "passed", "error": "errored", "timeout": "timed out", "skipped": "skipped",
             "same": "failed the same way", "diff": "failed differently", "unclear": "failed, not compared"}
    parts = []
    for kind, word in words.items():
        n = sum(1 for r in inv.red if r.kind == kind)
        if n:
            parts.append(f"{n} {word}")
    text = ", ".join(parts) or "no reruns"
    if inv.skipped_axes:
        k = len(inv.skipped_axes)
        text += f" ({k} ax{'es' if k != 1 else 'is'} skipped)"
    return f"Of {len(inv.red)} rerun{'s' if len(inv.red) != 1 else ''}: {text}."


def order_words(inv: Investigation) -> str:
    source = (inv.triage or {}).get("axis_order_source") or inv.order_source
    return {"rules": "rules.yaml", "llm": "the agent model", "model": "a triage model",
            "override": "the saved investigation (replayed)"}.get(source or "", source or "not recorded")


def model_line(inv: Investigation) -> str:
    """Model proposals, only when a model took part. Otherwise say plainly that none did."""
    if not inv.models_ran:
        why = " (models skipped by the method)" if (inv.triage or {}).get("models_skipped") else ""
        return (f'<p class="models none">No model was used{e(why)}. '
                f'Axis order from <b>{e(order_words(inv))}</b>.</p>')
    decide = (f"{e(inv.decide)} ({inv.decide_conf:.2f})" if inv.decide and inv.decide_conf is not None
              else e(inv.decide) if inv.decide else "none")
    reason = f" ({e(inv.order_reason)})" if inv.order_reason else ""
    return f"""
<dl class="models">
  <dt>Proposed by models</dt>
  <dd>Decide route: <b>{decide}</b>. Axis order from <b>{e(order_words(inv))}</b>{reason}. Proposals change the order of the reruns, never the verdict.</dd>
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


# ---- Decision ----------------------------------------------------------------------------------


def expiry_state(expires: str | None, today: date) -> tuple[str, str]:
    """(css key, words) for an `until=` date."""
    try:
        until = date.fromisoformat(expires or "")
    except ValueError:
        return "none", "no expiry recorded"
    days = (until - today).days
    if days < 0:
        return "expired", f"expired {-days} day{'s' if days != -1 else ''} ago"
    if days <= SOON_DAYS:
        return "soon", "expires today" if days == 0 else f"expires in {days} day{'s' if days != 1 else ''}"
    return "active", f"{days} days left"


def expiry_line(inv: Investigation) -> str:
    if not inv.expires:
        return ""
    key, words = expiry_state(inv.expires, actions.today().date())
    return f'<p class="exp ex-{key}">Quarantine until <b>{e(inv.expires)}</b> · {e(words)}</p>'


def decision(inv: Investigation) -> str:
    if not inv.verdict:
        return ""
    doc = ""
    if inv.document in ("proposal.md", "escalation.md"):
        name = "quarantine proposal" if inv.document == "proposal.md" else "escalation"
        doc = f'<a class="btn primary" href="file/{quote(inv.document)}">{icon("doc")}Read the {name}</a>'
    if inv.prs:
        state = f"Pull request opened after approval. {e(inv.prs[-1].summary)}"
    elif inv.approvals:
        last = inv.approvals[-1]
        state = f"Approved by a person at {e(day(last.time))}. {e(last.summary)}"
    elif inv.needs_approval:
        if inv.outcome == "quarantine_proposal":
            state = "<b>Waiting for a person.</b> Nothing has been changed; the quarantine is a draft."
        else:
            state = "<b>Waiting for a person.</b> Nothing was posted or changed. A person decides what happens next."
    elif not inv.outcome:
        state = "No report was written; nothing is waiting for a person."
    else:
        state = "No person has acted on this yet."
    action = ACTION_TEXT.get(inv.verdict.get("action"), inv.verdict.get("action"))
    return f"""
<section class="card owner" aria-labelledby="dh" id="live-decision">
  <h2 id="dh" class="lbl">Decision</h2>
  <div class="orow">
    <div>
      <p class="act">Next step: <b>{e(action)}</b></p>
      <p class="who-owns">{state}</p>
      {expiry_line(inv)}
    </div>
    {doc}
  </div>
  <p class="cli">Approving happens in the CLI (<code>python -m witness.pr</code>), never on this page.</p>
</section>"""


# ---- How Witness got here: triage.json / prediction.json ---------------------------------------


def measured(value, unit: str = "", digits: int = 2) -> str:
    """A cost value as saved. None means not measured, never zero."""
    if value is None:
        return f'<span class="nm">{NOT_MEASURED}</span>'
    if isinstance(value, float):
        return f"{value:.{digits}f}{unit}"
    return f"{e(value)}{unit}"


def listing(items, empty: str = "none") -> str:
    items = [x for x in (items or []) if x not in (None, "")]
    if not items:
        return f'<span class="nm">{e(empty)}</span>'
    return '<ul class="plain">' + "".join(f"<li>{e(x)}</li>" for x in items) + "</ul>"


ROUTE_TEXT = {"investigate": "Investigated with reruns",
              "infra_rule": "Infra rule fired: no reruns",
              "no_reruns": "No reruns (existing-quarantine policy)"}
MODE_TEXT = {"fresh": "Fresh reruns, run now", "replay": "Replayed from saved runs; no test ran now",
             "policy_only": "No reruns (decided by policy)"}


def triage_panel(inv: Investigation) -> str:
    t, p = inv.triage, inv.prediction
    if t is None and p is None:
        return ""
    t, p = t or {}, p or {}
    cost = p.get("cost") or {}
    infra = t.get("infra") or {}
    guess = t.get("guess")
    calls = t.get("model_calls") or []
    rows = []

    def row(label: str, value: str) -> None:
        rows.append(f"<dt>{e(label)}</dt><dd>{value}</dd>")

    method = t.get("method") or p.get("method")
    row("Method", f"<code>{e(method)}</code>" + (f'<small>{e(t["method_semantics"])}</small>'
                                                  if t.get("method_semantics") else ""))
    row("Config", f"<code>{e(t.get('config_id') or p.get('config_id'))}</code>")
    if cost.get("mode"):
        src = ((t.get("input") or {}).get("replayed_from"))
        row("Runs", e(MODE_TEXT.get(cost["mode"], cost["mode"]))
            + (f' · from <code>{e(src)}</code>' if src else ""))
    if t.get("route"):
        row("Route", e(ROUTE_TEXT.get(t["route"], t["route"])))
    if infra:
        fired = "fired" if infra.get("signal") else "did not fire"
        extra = ""
        if infra.get("matched_patterns"):
            extra += f"<small>Matched: {e(', '.join(infra['matched_patterns']))}</small>"
        if infra.get("corroborating_ids"):
            extra += f"<small>Corroborating failures: {e(', '.join(infra['corroborating_ids']))}</small>"
        row("Infra rule", f"<code>{e(infra.get('rule_version'))}</code> {fired}"
            + listing(infra.get("reasons"), "no reasons recorded") + extra)
    if t:
        if t.get("models_skipped"):
            models = "Skipped: no triage model was asked."
        elif guess:
            parts = []
            if guess.get("category_guess") is not None:
                parts.append(f"category {e(guess['category_guess'])} ({measured(guess.get('category_conf'))})")
            if guess.get("decide") is not None:
                parts.append(f"route {e(guess['decide'])} ({measured(guess.get('decide_conf'))})")
            if guess.get("axis_order"):
                parts.append("axis order " + e(", ".join(guess["axis_order"])))
            if guess.get("error"):
                parts.append(f"error: {e(guess['error'])}")
            models = ("Guesses: " + "; ".join(parts) if parts else "Asked; no guess was kept.") + \
                " Guesses fill triage fields only; they never set the verdict or the infra signal."
        else:
            models = "Not asked."
        credits = "" if t.get("model_credits_known", True) else " Credits used are not known for every call."
        row("Models", models + f" {len(calls)} model call{'s' if len(calls) != 1 else ''}.{credits}")
        if t.get("axis_order"):
            row("Axis order", e(" → ".join(AXIS_LABEL.get(a, a) for a in t["axis_order"]))
                + f"<small>from {e(order_words(inv))}</small>")
        ret = t.get("retrieval")
        if ret is not None:
            row("Similar past failures", listing(ret.get("similar_past"))
                + f"<small>{e(ret.get('method'))}" + (f" · error: {e(ret['error'])}" if ret.get("error") else "")
                + "</small>")
    if p:
        ranked = p.get("ranked_commits") or []
        row("Prediction", f"{vchip(p.get('verdict', ''))} → route <b>{e(p.get('action'))}</b>"
            f"<small>Reason: “{e(p.get('reason'))}” · {len(p.get('evidence') or [])} evidence run"
            f"{'s' if len(p.get('evidence') or []) != 1 else ''}"
            + (f" · ranked commits {e(', '.join(short(c) for c in ranked))}" if ranked else "") + "</small>")
    if cost:
        spend = cost.get("spend_inr")
        spend_text = (measured(spend) + (" (no model calls)" if spend == 0 and not cost.get("model_calls") else "")
                      if spend is not None else measured(None))
        cells = [("Reruns", measured(cost.get("reruns"))),
                 ("Worker compute", measured(cost.get("worker_compute_s"), " s")),
                 ("Wall time", measured(cost.get("wall_s"), " s")),
                 ("Model calls", measured(cost.get("model_calls"))),
                 ("Cache hits", measured(cost.get("cache_hits"))),
                 ("Spend, INR", spend_text)]
        rows.append('<dt>Cost</dt><dd><table class="cost"><tbody>' + "".join(
            f'<tr><th scope="row">{e(k)}</th><td>{v}</td></tr>' for k, v in cells) + "</tbody></table></dd>")
    if t:
        row("Notes", listing(t.get("notes")))
        row("Errors", listing(t.get("errors")))
    return f"""
<section class="card triage" aria-labelledby="th">
  <h2 id="th">How Witness got here <small><code>triage.json</code> · <code>prediction.json</code></small></h2>
  <dl class="kv">{''.join(rows)}</dl>
  <p class="note">Written by <code>python -m witness triage</code>. Models only fill triage fields; the verdict above comes from the harness's rules.</p>
</section>"""


# ---- Receipts ----------------------------------------------------------------------------------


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
        return f'<section class="card col" aria-labelledby="sh"><h2 id="sh">Suspect commits</h2>{body}</section>'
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
            diff = f'<span class="diff off">git show {e(short(sus["commit"]))}</span>'
        what = ", ".join(c.get("symbols") or []) or ", ".join(c.get("files") or []) or sus["symbol"]
        kind = "function" if c.get("symbols") else "file only"
        rows.append(f"""<li><span class="n">{n}</span><code>{e(short(sus['commit']))}</code><span class="s">{sus['score']:.1f}</span>{bar}
          <small>{f"“{e(c.get('subject'))}” · " if c.get('subject') else ""}changed <code>{e(what)}</code> ({kind}) · {diff}</small></li>""")
    method = {"coverage": "by coverage", "stack_fallback": "by stack trace", "none": "not ranked"}.get(s.get("method"), s.get("method"))
    body = f'<ol class="sus">{"".join(rows)}</ol>' if rows else f'<p class="empty">{e(s.get("note"))}</p>'
    off = ("" if repo_known or not rows else
           '<p class="note">Diffs need the repo checkout, which this server does not know for this run.</p>')
    return f"""
<section class="card col" aria-labelledby="sh">
  <h2 id="sh">Suspect commits <small>{e(method)} · {len(s.get('window', []))} in window</small></h2>
  {body}
  {off}
  <p class="note">Suspects, not proven causes: {e(s.get('note'))}.</p>
</section>"""


def recipe_col(inv: Investigation) -> str:
    r = inv.recipe
    if not r or not r.get("steps"):
        msg = ("The recipe is written when the investigation ends." if inv.status == "running"
               else "No reproduction recipe was saved for this investigation.")
        return f'<section class="card col recipe" aria-labelledby="rh"><h2 id="rh">Reproduction recipe</h2><p class="empty">{msg}</p></section>'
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
<section class="card col recipe" aria-labelledby="rh">
  <h2 id="rh">Reproduction recipe <small>{len(r['steps'])} step{'s' if len(r['steps']) != 1 else ''} · <a href="file/recipe.md">recipe.md</a></small></h2>
  {''.join(steps)}
  <p class="note">A POSIX shell (Linux, macOS or Git Bash), with the target repo's own Python. Witness never runs this text; it is here so a person can check the claim.</p>
</section>"""


def actor_name(x) -> str:
    return "person (web)" if x.actor == "human" and x.details.get("via") == "web" else x.actor


def audit_item(x) -> str:
    denied = x.allowed is False
    tag = f'<span class="denied-tag">{icon("v-denied")}denied</span>' if denied else ""
    return (f'<li class="a-{e(x.actor)}{" denied" if denied else ""}"><code>{x.seq}</code>'
            f'<time datetime="{e(x.time)}">{e(clock(x.time))}</time>'
            f'<span><b class="actor">{e(actor_name(x))}</b> {tag}{e(x.summary)}</span></li>')


def audit_col(inv: Investigation) -> str:
    if inv.audit_problems:
        status = f'<span class="chain bad">{icon("no")}chain broken</span>'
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
<section class="card col" aria-labelledby="ah" id="live-audit">
  <h2 id="ah">Audit log {status}</h2>
  {extra}
  <ol class="audit">{items}</ol>
  <p class="note">{len(inv.audit)} entries, hash-chained. Who did what: <b>witness</b>, <b>agent</b> or a person (<b>human</b>, or <b>person (web)</b> from this UI). Denied actions are marked "denied".</p>
</section>"""


def damaged_count(inv: Investigation) -> str:
    n = len(inv.damaged_lines)
    return f" · {n} damaged line{'s' if n != 1 else ''} not shown" if n else ""


def ledger(inv: Investigation) -> str:
    if not inv.runs:
        msg = "No runs saved yet." if inv.status == "running" else "This investigation saved no runs."
        return f'<section class="card ledger" id="runs" aria-labelledby="lh"><h2 id="lh">Runs</h2><p class="empty">{msg}</p></section>'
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
    replay = " · replayed from a saved run folder" if inv.replayed else ""
    return f"""
<section class="card ledger" id="runs" aria-labelledby="lh">
  <h2 id="lh">Runs <small>{len(inv.runs)} saved in order{damaged_count(inv)}{replay} · <code>run_results.jsonl</code></small></h2>
  <div class="tbl"><table>
    <thead><tr><th scope="col">Outcome</th><th scope="col">Commit</th><th scope="col">Axis</th><th scope="col">Setting</th><th scope="col" class="num">Time</th><th scope="col"><span class="sr">Evidence</span></th><th scope="col"><span class="sr">Details</span></th></tr></thead>
    <tbody>{''.join(rows)}</tbody>
  </table></div>
</section>"""


# ---- frame ---------------------------------------------------------------------------------------


NAV = [("/", "Investigations"), ("/quarantines", "Quarantines"), ("/start", "Start an investigation"),
       ("/demo", "Demo"), ("/allowlist", "Allowlist check")]


def nav(current: str = "") -> str:
    """The rail's page links. `current` is the path of the page being shown."""
    on = ' class="on" aria-current="page"'
    items = "".join(f'<li><a href="{href}"{on if href == current else ""}>{e(label)}</a></li>'
                    for href, label in NAV)
    return f'<ul class="pages">{items}</ul>'


def rail_list(current: str, others: list[tuple[str, str, str | None]]) -> str:
    """Every investigation, for the detail page's rail."""
    items = []
    for folder, test, verdict in others:
        cur = ' aria-current="page" class="on"' if folder == current else ""
        name = (test or folder).split("::")[-1]
        tag = VERDICT_WORD.get(verdict, {"running": "Running", "check": "Check"}.get(verdict, "No verdict"))
        items.append(f'<li><a href="/investigation/{quote(folder)}/"{cur}><span class="t">{e(name)}</span>'
                     f'<span class="vt vt-{e(verdict or "none")}">{e(tag)}</span></a></li>')
    return (f'<h2 class="rh">Investigations <span>{len(others)}</span></h2>'
            f'<ul class="runs">{"".join(items)}</ul>')


def status_line(inv: Investigation) -> str:
    if inv.status == "running":
        return f'<span class="st live"><span class="pulse"></span><b>Running</b> since {e(clock(inv.started))} UTC · updates every 4 s</span>'
    if inv.status == "finished":
        when = day(inv.ended) or day(inv.started)
        return f'<span class="st done"><i></i><b>Finished</b> {e(when)}</span>'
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
  {icon('v-allowed' if x.allowed else 'v-denied')}<p class="cw">{word}</p>
  <pre class="argv">{e(' '.join(argv))}</pre>
  <dl>
    <dt>Purpose</dt><dd>{e(d.get('purpose'))}</dd>
    <dt>Layer 1 · allowlist</dt><dd>{e(layer)}{': ' + e(allow.get('reason')) if allow.get('reason') else ''}</dd>
    <dt>Layer 2 · guard model</dt><dd>{g}</dd>
  </dl>
  <p class="after">{after}</p>
</div>""")
    return f"""
<section class="card board" aria-labelledby="bh">
  <h2 id="bh">Command check <small>an agent asked to run a command · <code>witness.agent propose</code></small></h2>
  {''.join(rows)}
  <p class="note">The allowlist runs first and needs no model. Only a command it allows is shown to the guard model, and even then a person must approve it.</p>
</section>"""


def render(inv: Investigation, others: list[tuple[str, str, str | None]], repo_known: bool = False) -> str:
    from webui.shell import shell  # shell imports this module

    orig = ""
    if inv.original_type:
        loc = f' at <code>{e(inv.original_location)}</code>' if inv.original_location else ""
        orig = f'<span>Original failure <b>{e(inv.original_type)}</b>{loc}</span>'
    syn = '<span class="syntag">Synthetic</span>' if inv.synthetic else ""
    replay = '<span class="chip">Replayed from saved runs</span>' if inv.replayed else ""
    title = inv.test_id or ("Command check" if inv.command_check else inv.folder)
    body = (check_panel(inv) + '<div class="receipts one">' + audit_col(inv) + '</div>'
            if inv.command_check else main_body(inv, repo_known))
    return shell(title, "", f"""
  <header class="head">
    <p class="crumb"><a href="/">Investigations</a> / {e(inv.failure_id or inv.folder)}</p>
    <h1><code>{e(title)}</code></h1>
    <div class="meta" id="live-meta">
      {syn}{replay}
      {repo_meta(inv, orig)}
      {status_line(inv)}
    </div>
  </header>
  {body}
  <footer class="foot">Run folder <code>{e(inv.folder)}</code>. Read-only: this page changes nothing.</footer>""",
                 live=inv.status == "running", synthetic=inv.synthetic,
                 skip="Skip to the investigation", rail=rail_list(inv.folder, others))


def main_body(inv: Investigation, repo_known: bool) -> str:
    regression = bool(inv.verdict) and inv.verdict["verdict"] == "regression"
    receipts = (f'{suspects_col(inv, repo_known)}<div class="receipts two">{recipe_col(inv)}{audit_col(inv)}</div>'
                if regression else
                f'<div class="receipts">{suspects_col(inv, repo_known)}{recipe_col(inv)}{audit_col(inv)}</div>')
    return f"""
  {answer(inv)}
  {proof(inv)}
  {decision(inv)}
  {triage_panel(inv)}
  {receipts}
  {ledger(inv)}"""
