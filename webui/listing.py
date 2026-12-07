"""Render the Investigations list: every run folder, newest first, filterable by verdict."""

from urllib.parse import quote

from webui.data import Investigation
from webui.page import counts, day, e, icon, not_reproduced, vchip
from webui.shell import shell

# Filter keys, in the order the tabs show them. The four verdicts always show,
# even at zero, so an empty "Flake" tab reads as "none yet", not as a missing feature.
FILTERS = [("all", "All"), ("flake", "Flake"), ("regression", "Regression"),
           ("infra", "Infra"), ("unknown", "Unknown"), ("running", "Running"),
           ("check", "Command checks"), ("none", "No verdict")]
OUTCOME_TEXT = {"quarantine_proposal": "Quarantine proposal", "escalation": "Escalation"}


def verdict_key(inv: Investigation) -> str:
    if inv.command_check:
        return "check"
    if inv.verdict:
        return inv.verdict["verdict"]
    return "running" if inv.status == "running" else "none"


def waiting(inv: Investigation) -> bool:
    return bool(inv.needs_approval) and not inv.approvals and not inv.prs


def approval(inv: Investigation) -> str:
    """Who owns the next step, in words. Approval itself happens only in the CLI."""
    if inv.command_check:
        return '<span class="ap quiet">Nothing ran</span>'
    if inv.prs:
        return '<span class="ap done">Pull request opened after approval</span>'
    if inv.approvals:
        return '<span class="ap done">Approved by a person</span>'
    if waiting(inv):
        return '<span class="ap wait">Waiting for a person</span>'
    if inv.status == "running":
        return '<span class="ap quiet">Not yet: reruns in progress</span>'
    if inv.outcome:
        return '<span class="ap quiet">Nothing to approve</span>'
    return '<span class="ap quiet">No report was written; nothing is waiting</span>'


def outcome(inv: Investigation) -> str:
    if inv.command_check:
        last = inv.actions[-1]
        return e(("Allowed, not run: " if last.allowed else "Denied: ")
                 + last.summary.split(" - ", 1)[-1])
    if inv.outcome:
        text = OUTCOME_TEXT.get(inv.outcome, inv.outcome)
        if inv.outcome == "quarantine_proposal" and not inv.prs:
            text += " (draft)"
        if inv.expires:
            text += f" · expires {inv.expires}"
        return e(text)
    if inv.status == "running":
        return "Decided when reruns stop"
    if inv.prediction and inv.prediction.get("action"):
        return e(f"Route: {inv.prediction['action']} (triage prediction; nothing was drafted)")
    return "None recorded"


def why(inv: Investigation) -> str:
    """One line on why the verdict is what it is."""
    if not inv.rule:
        return ""
    if not_reproduced(inv):
        n = len(inv.red)
        text = f"No reproduction: the failure did not recur in {n} rerun{'s' if n != 1 else ''}"
    else:
        text = inv.rule.title
    if inv.replayed:
        text += " · replayed from saved runs"
    return f'<span class="why">{e(text)}</span>'


def flags(inv: Investigation) -> str:
    """Problems with the saved evidence, so nobody trusts a row the detail page would warn about."""
    out = []
    if inv.audit_problems:
        out.append("audit chain broken")
    if inv.damaged_lines or inv.runs_unreadable or inv.missing_evidence_runs or (
            inv.unfinished_line and inv.status != "running"):
        out.append("evidence incomplete")
    if inv.status == "incomplete":
        out.append("stopped without a closing entry")
    if not out:
        return ""
    return f'<p class="flag">{icon("no")}{e("; ".join(out)).capitalize()}</p>'


def verdict_cell(inv: Investigation) -> str:
    key = verdict_key(inv)
    if key == "check":
        denied = not inv.actions[-1].allowed
        state = vchip("denied", "Denied", " st") if denied else vchip("allowed", "Allowed", " st")
        return f'<span class="lv lv-check">Command check</span>{state}'
    if key == "running":
        return '<span class="lv lv-running"><span class="pulse"></span>Running</span>'
    if key == "none":
        return vchip("none", "No verdict")
    rule = f'<small>rule {inv.rule.number}</small>' if inv.rule else ""
    return f'{vchip(key)}{rule}'


def row(inv: Investigation) -> str:
    href = f"/investigation/{quote(inv.folder)}/"
    test = inv.test_id or (" ".join(inv.actions[-1].details.get("argv") or []) if inv.command_check else "") or inv.folder
    name = test.split("::")[-1]
    where = test[: -len(name)].rstrip(":") if name != test else ""
    syn = '<span class="syntag">Synthetic</span>' if inv.synthetic else ""
    red, green = len(inv.red), len(inv.green)
    p, s, d, _ = counts(inv.red)
    totals = f"{p} pass · {s} same · {d} other" if red else "no reruns"
    when = day(inv.started) or "not recorded"
    return f"""
<tr class="{'wait' if waiting(inv) else ''}">
  <td class="tn">
    <a href="{href}"><code>{e(name)}</code></a>
    <span class="sub">{e(where) + ' · ' if where else ''}{e(inv.repo or 'repo not recorded')} {syn}</span>
    {why(inv)}
    {flags(inv)}
  </td>
  <td class="vc">{verdict_cell(inv)}</td>
  <td>{outcome(inv)}</td>
  <td>{approval(inv)}</td>
  <td class="num"><b class="stat">{red}</b><span class="unit"> rerun{"s" if red != 1 else ""}</span><span class="sub">{green} control · {totals}</span></td>
  <td class="when"><time datetime="{e(inv.started or '')}">{e(when)}</time></td>
</tr>"""


def tabs(counts: dict[str, int], active: str) -> str:
    items = []
    for key, label in FILTERS:
        n = counts.get(key, 0)
        if key in ("running", "check", "none") and not n and active != key:
            continue  # only shown when such folders exist
        cur = ' aria-current="page"' if key == active else ""
        href = "/" if key == "all" else f"/?verdict={key}"
        items.append(f'<li><a href="{href}"{cur}>{e(label)} <span>{n}</span></a></li>')
    return f'<nav class="filters" aria-label="Filter by verdict"><ul>{"".join(items)}</ul></nav>'


def render_list(invs: list[Investigation], active: str, root: str) -> str:
    counts = {"all": len(invs)}
    for inv in invs:
        counts[verdict_key(inv)] = counts.get(verdict_key(inv), 0) + 1
    waiting_n = sum(1 for inv in invs if waiting(inv))
    shown = invs if active == "all" else [i for i in invs if verdict_key(i) == active]
    live = ' data-live="4000"' if any(i.status == "running" for i in invs) else ""
    any_syn = any(i.synthetic for i in shown)
    label = dict(FILTERS).get(active, active)

    if shown:
        first = [i for i in shown if waiting(i)]
        rest = [i for i in shown if not waiting(i)]

        def group(name: str, items: list[Investigation]) -> str:
            head = (f'<tr><th scope="colgroup" colspan="6" class="grp">{e(name)}</th></tr>'
                    if first else "")  # only label the groups when there are two
            return f"<tbody>{head}{''.join(row(i) for i in items)}</tbody>" if items else ""

        body = f"""
<div class="tbl"><table class="runs-list">
  <thead><tr><th scope="col">Test</th><th scope="col">Verdict</th><th scope="col">Outcome</th>
  <th scope="col">Next step</th><th scope="col" class="num">Reruns</th><th scope="col">Started</th></tr></thead>
  {group("Waiting for a person", first)}{group("Everything else", rest)}
</table></div>"""
    elif not invs:
        body = f'<p class="empty">No investigation run folders in <code>{e(root)}</code> yet.</p>'
    else:
        body = (f'<p class="empty">No investigation has the verdict <b>{e(label)}</b>. '
                f'<a href="/">Show all {len(invs)}</a>.</p>')

    wait_note = (f'<span class="ap wait">{waiting_n} waiting for a person</span>' if waiting_n
                 else '<span>Nothing is waiting for a person</span>')
    return shell("Investigations", "/", f"""
  <header class="head glow">
    <h1>Investigations</h1>
    <div class="meta" id="live-meta">
      <span>{len(invs)} run folder{'s' if len(invs) != 1 else ''} in <code>{e(root)}</code>, newest first</span>
      {wait_note}
    </div>
  </header>
  <section class="board list" aria-labelledby="lh" id="live-board">
    <h2 id="lh" class="sr">{e(label)} investigations</h2>
    {tabs(counts, active)}
    {body}
    <p class="note">Verdicts are issued by the harness's rules, never by a model. Approving happens in the CLI (<code>python -m witness.pr</code>), never on this page.</p>
  </section>
  <footer class="foot">This page only reads the run folders. Actions are on their own pages and are logged.</footer>""",
                 live=bool(live), synthetic=any_syn, skip="Skip to the list")
