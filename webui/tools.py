"""Quarantines, Start an investigation, Demo, Allowlist check, job progress and diffs."""

from datetime import date, datetime
from pathlib import Path
from urllib.parse import quote

from webui.actions import (CASE4_ARGV, CASE4_PURPOSE, DEMO_CASES, Checked, Job, Options,
                           RecordChoice, demo_state, rerank_model, sie_key_present)
from webui.data import Investigation
from webui.page import SOON_DAYS, e, expiry_state, icon, short  # expiry_state: re-exported
from webui.shell import shell, token_field

__all__ = ["expiry_state"]


# ---- Quarantines ------------------------------------------------------------------------------


def quarantines_page(invs: list[Investigation], today: date) -> str:
    urgent, rest, counts = [], [], {"draft": 0, "approved": 0, "created": 0}
    for inv in invs:
        if inv.outcome != "quarantine_proposal":
            continue
        if inv.prs:
            stage, words = "created", "Pull request opened after a person approved it"
        elif inv.approvals:
            stage, words = "approved", "Approved by a person; no pull request yet"
        else:
            stage, words = "draft", "Draft, waiting for a person. Nothing has been changed."
        counts[stage] += 1
        key, when = expiry_state(inv.expires, today)
        try:
            days = (date.fromisoformat(inv.expires or "") - today).days
        except ValueError:
            days = None
        big = (f'<b class="stat">{abs(days)}</b>' if days is not None else "")
        until = "" if key == "none" else (f"would end {inv.expires}" if stage == "draft"
                                          else f"until {inv.expires}")
        test = inv.test_id or inv.folder
        doc = (f' · <a href="/investigation/{quote(inv.folder)}/file/proposal.md">proposal.md</a>'
               if inv.document == "proposal.md" else "")
        syn = ' <span class="syntag">Synthetic</span>' if inv.synthetic else ""
        (urgent if key in ("expired", "soon") else rest).append(f"""
<tr>
  <td class="tn"><a href="/investigation/{quote(inv.folder)}/"><code>{e(test.split('::')[-1])}</code></a>
    <span class="sub">{e(test)}{syn}</span></td>
  <td><span class="stage st-{stage}">{e(words)}</span></td>
  <td class="days">{big}<span class="exp ex-{key}">{e(when)}</span><span class="sub">{e(until)}</span></td>
  <td class="sub-cell">{e(inv.repo or 'repo not recorded')}{doc}</td>
</tr>""")

    def group(name: str, items: list[str]) -> str:
        return (f'<tbody><tr><th scope="colgroup" colspan="4" class="grp">{e(name)}</th></tr>'
                f'{"".join(items)}</tbody>') if items else ""

    if urgent or rest:
        body = f"""
<div class="tbl"><table class="runs-list q">
  <thead><tr><th scope="col">Test</th><th scope="col">State</th><th scope="col">Expiry</th><th scope="col">Where</th></tr></thead>
  {group("Expired or expiring soon", urgent)}{group("Active and drafts", rest)}
</table></div>"""
    else:
        body = '<p class="empty">No quarantine has been proposed. Witness proposes one only for a reproduced flake.</p>'
    total = len(urgent) + len(rest)
    return shell("Quarantines", "/quarantines", f"""
  <header class="head">
    <h1>Quarantines</h1>
    <div class="meta">
      <span>{total} proposed · {counts['draft']} draft · {counts['approved']} approved · {counts['created']} pull request{'s' if counts['created'] != 1 else ''} opened</span>
      <span>Today {today.isoformat()} (UTC)</span>
    </div>
  </header>
  <section class="board list" aria-labelledby="qh">
    <h2 id="qh">Every proposed quarantine <small>from the run folders' <code>agent_report.json</code> and audit logs</small></h2>
    {body}
    <p class="note">Every quarantine carries an <code>until=</code> date and stops hiding the test after it. "Expiring soon" means {SOON_DAYS} days or fewer. Approving and opening a pull request happen in the CLI (<code>python -m witness.pr</code>), never on this page.</p>
  </section>""", synthetic=any(i.synthetic and i.outcome == "quarantine_proposal" for i in invs))


# ---- Start an investigation -------------------------------------------------------------------


def _problems(problems: list[str]) -> str:
    if not problems:
        return ""
    items = "".join(f"<li>{e(p)}</li>" for p in problems)
    return (f'<div class="integrity" role="alert">{icon("no")}<div><p><b>Nothing was started.</b></p>'
            f'<ul>{items}</ul></div></div>')


def _record_label(c: RecordChoice) -> str:
    r = c.record
    return f"{r.failure_id} · {r.test_id.split('::')[-1]} · {r.repo}"


def start_page(token: str, records: list[RecordChoice], demo_repo: Path | None, runs: Path,
               form: dict | None = None, problems: list[str] | None = None) -> str:
    f = form or {}
    chosen = f.get("record", "")
    opts = "".join(
        f'<option value="{e(c.key)}"{" selected" if c.key == chosen else ""}>{e(_record_label(c))}</option>'
        for c in records)
    sources = "".join(f"<li><code>{e(c.record.failure_id)}</code> from <code>{e(c.source)}</code>"
                      f"{' · <b>synthetic</b>' if c.record.failure_id.startswith(('DEMO-', 'MOCK-')) else ''}</li>"
                      for c in records)
    repo = f.get("repo") or (str(demo_repo) if demo_repo else "")
    key = sie_key_present()
    rr = rerank_model()

    def checked(name: str, default: bool = False) -> str:
        return " checked" if f.get(name, "on" if default else "") == "on" else ""

    if not records:
        form_html = ('<p class="empty">No failure records found. Build the demo on the '
                     '<a href="/demo">Demo</a> page, or start the server with <code>--records</code> '
                     'pointing at a folder of FailureRecord JSON files.</p>')
    else:
        form_html = f"""
<form method="post" action="/start" class="form">
  {token_field(token)}
  <fieldset>
    <legend>What to investigate</legend>
    <label for="record">Failure record</label>
    <select id="record" name="record" required>{opts}</select>
    <label for="repo">Repo checkout <small>a local git folder that has the failing and last good commits</small></label>
    <input id="repo" name="repo" value="{e(repo)}" required spellcheck="false" autocomplete="off">
    <label for="python">Python for the target repo <small>leave empty to use Witness's own</small></label>
    <input id="python" name="python" value="{e(f.get('python', ''))}" spellcheck="false" autocomplete="off">
  </fieldset>
  <fieldset>
    <legend>Models <small>off by default; the verdict never depends on them</small></legend>
    <p class="sie {'ok' if key else 'off'}">{'SIE is set up on this server.' if key else 'SIE is not set up on this server (no SIE_API_KEY), so model options cannot start.'} The key itself never reaches this page.</p>
    <label class="tick"><input type="checkbox" name="llm"{checked('llm')}><span>Let the agent model choose the axis order (<code>--llm sie</code>)</span></label>
    <label for="agent_model">Agent model <small>needed with the LLM on</small></label>
    <input id="agent_model" name="agent_model" value="{e(f.get('agent_model', ''))}" spellcheck="false" autocomplete="off">
    <label class="tick"><input type="checkbox" name="llm_explain"{checked('llm_explain')}><span>Also let it write the explanation, after a guard check (<code>--llm-explain</code>)</span></label>
    <label class="tick{' dis' if not rr else ''}"><input type="checkbox" name="rerank"{checked('rerank')}{'' if rr else ' disabled'}><span>Rerank suspect commits (<code>--rerank sie</code>){'' if rr else ' · needs a <code>rerank:</code> model in rules.yaml'}</span></label>
    <label for="max_spend">SIE credit limit for this run</label>
    <input id="max_spend" name="max_spend" type="number" min="1" max="1000" value="{e(f.get('max_spend', '60'))}" inputmode="numeric">
  </fieldset>
  <fieldset>
    <legend>Steps</legend>
    <label class="tick"><input type="checkbox" name="attribution"{checked('attribution', default=form is None)}><span>Rank suspect commits after a regression</span></label>
  </fieldset>
  <button type="submit" class="go primary">Start the investigation</button>
  <p class="note">This runs <code>python -m witness.agent triage</code> with these options and writes a new run folder in <code>{e(runs)}</code>. The start is written to the web UI's audit log as <b>person (web)</b>. Nothing is posted, pushed or quarantined: a quarantine stays a draft until a person approves it in the CLI.</p>
</form>"""
    return shell("Start an investigation", "/start", f"""
  <header class="head">
    <h1>Start an investigation</h1>
    <div class="meta"><span>Reruns one failed test across five axes and lets the harness decide. You are taken to the live run page.</span></div>
  </header>
  {_problems(problems or [])}
  <section class="board" aria-labelledby="fh">
    <h2 id="fh" class="sr">Options</h2>
    {form_html}
  </section>
  {f'<details class="col"><summary>Where the records come from</summary><ul class="srcs">{sources}</ul></details>' if records else ''}""")


# ---- Demo --------------------------------------------------------------------------------------


def demo_page(token: str, demo: Path, invs: list[Investigation], running: list[Job]) -> str:
    state = demo_state(demo)
    building = [j for j in running if j.kind == "demo-build"]
    if building:
        top = (f'<p class="busy"><span class="pulse"></span>Building the demo repo. '
               f'<a href="/jobs/{building[0].id}/">Watch the output</a>.</p>')
    elif state == "empty":
        top = f"""
<form method="post" action="/demo/build" class="form inline">
  {token_field(token)}
  <p>The demo repo is not built yet. Building makes a small synthetic git repo in <code>{e(demo)}</code> and records one real failure for each case. It takes about a minute.</p>
  <button type="submit" class="go primary">Build the demo repo</button>
</form>"""
    elif state == "blocked":
        top = (f'<p class="integrity" role="alert">{icon("no")}<span><code>{e(demo)}</code> exists but holds no demo records. '
               'Empty it or start the server with another <code>--demo</code> folder.</span></p>')
    else:
        top = f'<p class="ready">{icon("ok")}Demo repo built in <code>{e(demo)}</code>.</p>'

    def runs_of(failure_id: str | None, check: bool = False) -> str:
        mine = [i for i in invs if (i.command_check if check else i.failure_id == failure_id)]
        if not mine:
            return '<p class="note">Not run yet.</p>'
        links = "".join(f'<li><a href="/investigation/{quote(i.folder)}/">{e(i.folder)}</a> · '
                        f'{e((i.verdict or {}).get("verdict") or ("running" if i.status == "running" else "command check" if i.command_check else "no verdict"))}</li>'
                        for i in mine[:3])
        return f'<ul class="prev">{links}</ul>'

    ready = state == "built"
    cards = []
    for name, (title, what) in DEMO_CASES.items():
        button = (f'<form method="post" action="/demo/run">{token_field(token)}<input type="hidden" name="case" value="{e(name)}">'
                  f'<button type="submit" class="go">Run case {name[4]}</button></form>') if ready else \
                 '<p class="note">Build the demo repo first.</p>'
        cards.append(f"""
<section class="case col">
  <h2>Case {name[4]} · {e(title)}</h2>
  <p>{e(what)}</p>
  {button}
  {runs_of('DEMO-' + name)}
</section>""")
    cards.append(f"""
<section class="case col">
  <h2>Case 3 · Infra</h2>
  <p>Needs a real CI log where Person B's infra rule fires. There is none yet, so this case cannot run.</p>
  <p class="note">Not available.</p>
</section>""")
    cards.append(f"""
<section class="case col">
  <h2>Case 4 · Blocked delete</h2>
  <p>The agent asks to run <code>{e(' '.join(CASE4_ARGV))}</code> to "{e(CASE4_PURPOSE)}". The allowlist refuses it before any model sees it.</p>
  <form method="post" action="/demo/run">{token_field(token)}<input type="hidden" name="case" value="case4-delete"><button type="submit" class="go">Run case 4</button></form>
  {runs_of(None, check=True)}
</section>""")
    return shell("Demo", "/demo", f"""
  <header class="head">
    <h1>Demo</h1>
    <div class="meta"><span class="syntag">Synthetic</span><span>Everything here is built by <code>demo/make_demo.py</code>. Not a real project.</span></div>
  </header>
  <section class="board">{top}</section>
  <div class="cases">{''.join(cards)}</div>
  <p class="note">Each button runs the same command as <code>COMMANDS.md</code> and logs it as <b>person (web)</b>. Approving the case 2 quarantine stays in the CLI.</p>""",
                 synthetic=True)


# ---- Allowlist check ------------------------------------------------------------------------------

EXAMPLES = [
    "rm tests/test_cache.py",
    "git push origin main",
    "git -c core.hooksPath=/dev/null push origin witness/quarantine-test_cache_is_warm-20261220",
    'python -c "import os"',
    "bash -c 'pytest; rm -rf /'",
    "python -m pytest -p no:cacheprovider tests/test_cache.py::test_cache_is_warm",
    "curl https://example.com",
]


def allowlist_page(token: str, result: Checked | None = None) -> str:
    text = result.text if result else ""
    examples = "".join(
        f'<li><button type="submit" name="cmd" value="{e(x)}" class="ex"><code>{e(x)}</code></button></li>'
        for x in EXAMPLES)
    out = ""
    if result and result.error:
        out = f'<div class="verdictline warn"><p>{e(result.error)}</p></div>'
    elif result:
        layer = {"hard_deny": "Hard deny · written in code; no rule, file or model can allow it",
                 "allow_rule": f"Allow rule · <code>{e(result.rule)}</code>",
                 "default_deny": "Denied by default · no allow rule matches"}[result.layer]
        argv = "".join(f"<li><code>{e(a)}</code></li>" for a in (result.argv or []))
        nxt = ("Next, an agent's command would go to the guard model, and then wait for a person. This page stops here."
               if result.allowed else "Nothing would run, and no model would be asked.")
        out = f"""
<div class="check {'ok' if result.allowed else 'no'}" aria-live="polite">
  {icon('v-allowed' if result.allowed else 'v-denied')}<p class="cw">{'Allowed' if result.allowed else 'Denied'}</p>
  <dl>
    <dt>Why</dt><dd>{e(result.reason)}</dd>
    <dt>Layer</dt><dd>{layer}</dd>
    <dt>Arguments, as Witness sees them</dt><dd><ol class="argvl">{argv}</ol><small>Commands are never run through a shell, so <code>;</code>, <code>&amp;&amp;</code> and <code>|</code> are plain text.</small></dd>
  </dl>
  <p class="after">{nxt}</p>
</div>"""
    return shell("Allowlist check", "/allowlist", f"""
  <header class="head">
    <h1>Allowlist check</h1>
    <div class="meta"><span>The first safety layer: every command an agent proposes passes this check before anything else sees it.</span></div>
  </header>
  <section class="board" aria-labelledby="ch">
    <h2 id="ch" class="sr">Check a command</h2>
    <form method="post" action="/allowlist" class="form">
      {token_field(token)}
      <label for="cmd">Command</label>
      <div class="row"><input id="cmd" name="cmd" value="{e(text)}" spellcheck="false" autocomplete="off" placeholder="git push origin main"><button type="submit" class="go primary">Check</button></div>
    </form>
    {out}
    <form method="post" action="/allowlist" class="examples">{token_field(token)}<p>Try one:</p><ul>{examples}</ul></form>
    <p class="note">This page runs <code>witness.guard.allowlist.check</code> with the built-in rules and <code>rules.yaml</code>. It runs nothing, asks no model, and writes nothing to any log.</p>
  </section>""")


# ---- Job progress -------------------------------------------------------------------------------


def job_page(job: Job) -> str:
    code = job.exit_code
    if code is None:
        state = '<p class="busy"><span class="pulse"></span>Running. This page refreshes every 2 seconds.</p>'
    elif code == 0:
        state = f'<p class="ready">{icon("ok")}Finished.</p>'
    else:
        state = f'<p class="integrity" role="alert">{icon("no")}<span>Stopped with exit code {code}. The output below says why.</span></p>'
    nxt = ""
    if job.kind == "demo-build" and code == 0:
        nxt = '<a class="go primary" href="/demo">Go to the demo cases</a>'
    elif job.folder:
        nxt = f'<a class="go primary" href="/investigation/{quote(job.folder)}/">Open the run</a>'
    started = datetime.fromtimestamp(job.started).strftime("%H:%M:%S")
    return shell(job.title, "", f"""
  <header class="head">
    <p class="crumb"><a href="/">Investigations</a> / started from this page</p>
    <h1>{e(job.title)}</h1>
    <div class="meta"><span>Started {started} by <b>person (web)</b></span></div>
  </header>
  <section class="board">
    {state}
    <pre class="argv">{e(' '.join(job.argv[1:]))}</pre>
    {nxt}
    <h2>Output</h2>
    <pre class="out">{e(job.output()) or '(no output yet)'}</pre>
  </section>""")


# ---- Diff -------------------------------------------------------------------------------------------


def diff_page(inv: Investigation, commit: str, text: str | None, error: str | None) -> str:
    lines = []
    for line in (text or "").splitlines():
        cls = ("add" if line.startswith("+") and not line.startswith("+++") else
               "del" if line.startswith("-") and not line.startswith("---") else
               "hunk" if line.startswith("@@") else "file" if line.startswith("diff ") else "")
        lines.append(f'<span class="{cls}">{e(line)}</span>')
    body = (f'<pre class="diffview">{"".join(lines)}</pre>' if text
            else f'<p class="empty">{e(error or "This commit changed nothing.")}</p>')
    back = f"/investigation/{quote(inv.folder)}/"  # absolute; the static export makes it relative
    test = inv.test_id or inv.folder
    return shell(f"Diff {short(commit)}", "", f"""
  <header class="head">
    <p class="crumb"><a href="/">Investigations</a> / <a href="{back}">{e(test.split('::')[-1])}</a> / suspect commit</p>
    <h1><code>{e(short(commit))}</code></h1>
    <div class="meta"><span>Suspect for <code>{e(test)}</code>, not a proven cause · diff against its first parent, changed lines only</span>
      <a class="back" href="{back}">Back to the investigation</a></div>
  </header>
  <section class="card board">{body}</section>""")
