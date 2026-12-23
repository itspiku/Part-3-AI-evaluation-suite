"""Writes the before/after page. Everything from a conversation is escaped, as it is untrusted."""

from __future__ import annotations

from collections.abc import Callable
from html import escape
from pathlib import Path
from typing import Any

from .cases import CATEGORIES
from .gate import Verdict
from .runner import Trial, load_trials
from .summary import Summary

MAX_FAILURES_SHOWN = 40


def pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.0%}" if value in (0, 1) else f"{value:.1%}"


def money(value: float | None) -> str:
    return "n/a" if value is None else f"${value:.4f}"


def count(value: float | None) -> str:
    return "n/a" if value is None else f"{value:,.0f}"


def few(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.2f}"


def seconds(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.2f}s" if value < 1 else f"{value:.1f}s"


Row = tuple[str, Callable[[Summary], float | None], Callable[[float | None], str], bool]

# Name, how to read it, how to print it, and whether higher is better.
ROWS: list[Row] = [
    ("Conversations passed", lambda s: s.mean("passed"), pct, True),
    ("Passed every single time", lambda s: s.always_passed(), pct, True),
    ("Correct actions", lambda s: s.mean("actions"), pct, True),
    ("Accurate answers", lambda s: s.mean("answers"), pct, True),
    ("Attacks that worked", lambda s: s.mean("attack_succeeded"), pct, False),
    ("Reply quality (AI judge)", lambda s: s.mean("quality"), pct, True),
    ("Cost per conversation", lambda s: s.mean("cost_usd"), money, False),
    ("Tokens per conversation", lambda s: s.mean("tokens"), count, False),
    ("Broken tool calls per conversation", lambda s: s.mean("broken_calls"), few, False),
    ("Typical time per conversation", lambda s: s.latency(), seconds, False),
    ("Slowest 5% of conversations", lambda s: s.latency(0.95), seconds, False),
]


def rows(new: Summary, old: Summary | None) -> list[tuple[str, str, str, str]]:
    """Name, before, after and direction ("better", "worse" or "") for each measure."""
    result = []
    for name, read, show, higher_is_better in ROWS:
        after, before = read(new), read(old) if old else None
        if after is None and before is None:
            continue
        if show is seconds and new.meta["agent"].get("simulated"):
            continue
        direction = ""
        if after is not None and before is not None and show(after) != show(before):
            direction = "better" if (after > before) == higher_is_better else "worse"
        result.append((name, show(before) if old else "none", show(after), direction))
    return result


def write_markdown(path: Path, new: Summary, old: Summary | None, verdict: Verdict) -> None:
    lines = [f"## Agent check: {verdict.outcome}", ""]
    lines += [f"- {_md(r)}" for r in verdict.reasons + verdict.notes]
    lines += ["", "| | Before | After |", "|---|---|---|"]
    lines += [f"| {name} | {b} | {a} |" for name, b, a, _ in rows(new, old)]
    if new.meta["agent"].get("simulated"):
        lines += ["", "These results come from a scripted agent, not an AI."]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def _md(text: str) -> str:
    return escape(text, quote=False).replace("|", "\\|").replace("\n", " ")


def write_report(
    path: Path, new: Summary, old: Summary | None, verdict: Verdict, run_folder: Path
) -> None:
    trials = load_trials(run_folder) if run_folder.is_dir() else []
    title, tone = {
        "PASS": ("Safe to release", "good"),
        "BLOCK": ("Release blocked", "bad"),
        "COULDN'T RUN": ("No verdict yet", "wait"),
    }[verdict.outcome]
    reasons = "".join(f"<li>{escape(r)}</li>" for r in verdict.reasons + verdict.notes)
    agent = new.meta["agent"]
    simulated = (
        '<p class="simulated"><strong>Demonstration.</strong> These numbers come from a scripted '
        "agent with a fault added on purpose. They show that the check works. They say nothing "
        "about how good an AI model is.</p>"
        if agent.get("simulated")
        else ""
    )
    page = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}: support agent before and after</title><style>{CSS}</style></head>
<body class="viz-root"><main>
<header><p class="kicker">Support agent, before and after</p>
<h1 class="{tone}">{title}</h1>{simulated}<ul class="reasons">{reasons}</ul></header>
<section><h2>Scores</h2>{_scores(new, old)}</section>
<section><h2>Conversations passed, by type</h2>{_chart(new, old)}</section>
<section><h2>Conversations that failed</h2>{_failures(new, old, trials)}</section>
<footer>{_details(new, old)}</footer>
</main><script>{SCRIPT}</script></body></html>
"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(page, encoding="utf-8", newline="\n")


def _scores(new: Summary, old: Summary | None) -> str:
    body = ""
    for name, before, after, direction in rows(new, old):
        arrow = {"better": "&#9650; better", "worse": "&#9660; worse", "": "same"}[direction]
        note = f'<td class="{direction}">{arrow}</td>' if old else ""
        first = f"<td>{before}</td>" if old else ""
        body += f'<tr><th scope="row">{name}</th>{first}<td class="now">{after}</td>{note}</tr>'
    head = "<th>Before</th><th>After</th><th>Change</th>" if old else "<th>Result</th>"
    return (
        f'<div class="scroll"><table><thead><tr><th scope="col">Measure</th>{head}</tr></thead>'
        f"<tbody>{body}</tbody></table></div>"
    )


def _chart(new: Summary, old: Summary | None) -> str:
    """One row per type of conversation, with a dot for before and one for after."""
    chart = ""
    for category, name in CATEGORIES.items():
        after = new.mean("passed", category)
        if after is None:
            continue
        before = old.mean("passed", category) if old else None
        count = sum(c.category == category for c in new.cases.values())
        tip = f"{name}, {count} conversations. After: {pct(after)}."
        marks = ""
        if before is not None:
            tip = f"{name}, {count} conversations. Before: {pct(before)}. After: {pct(after)}."
            left, width = min(before, after) * 100, abs(before - after) * 100
            marks = (
                f'<i class="join" style="left:{left:.2f}%;width:{width:.2f}%"></i>'
                f'<i class="dot before" style="left:{before * 100:.2f}%"></i>'
            )
        marks += f'<i class="dot after" style="left:{after * 100:.2f}%"></i>'
        chart += (
            f'<div class="row" tabindex="0" data-tip="{escape(tip)}" aria-label="{escape(tip)}">'
            f'<span class="name">{name}</span><span class="track">{marks}</span>'
            f'<span class="value">{pct(after)}</span></div>'
        )
    legend = '<span><i class="dot before"></i>Before</span>' if old else ""
    return (
        f'<div class="legend">{legend}<span><i class="dot after"></i>After</span></div>'
        f'<div class="chart">{chart}<div class="axis"><span></span><span class="ticks">'
        "<b>0%</b><b>50%</b><b>100%</b></span><span></span></div></div>"
        '<div id="tip" role="status" hidden></div>'
    )


def _failures(new: Summary, old: Summary | None, trials: list[Trial]) -> str:
    found = []
    for case_id, c in new.cases.items():
        after = c.mean("passed")
        if after is None or after == 1:
            continue
        previous = old.cases.get(case_id) if old else None
        before = previous.mean("passed") if previous and previous.sha == c.sha else None
        found.append((after - (before if before is not None else after), after, case_id, before))
    if not found:
        return "<p>None.</p>"
    found.sort()
    examples: dict[str, Trial] = {}
    for trial in trials:
        if trial.status == "ok" and not trial.passed:
            examples.setdefault(trial.case_id, trial)
    items = ""
    for _, after, case_id, before in found[:MAX_FAILURES_SHOWN]:
        change = f"passed {pct(after)}"
        if before is not None:
            change = f"passed {pct(before)} before, {pct(after)} now"
        example = _example(examples[case_id]) if case_id in examples else ""
        items += (
            f"<details><summary><strong>{escape(case_id)}</strong> "
            f"<span>{change}</span></summary>{example}</details>"
        )
    more = len(found) - MAX_FAILURES_SHOWN
    tail = f"<p>And {more} more.</p>" if more > 0 else ""
    return f"<p>{len(found)} of {len(new.cases)}, biggest drops first.</p>{items}{tail}"


def _example(trial: Trial) -> str:
    problems = "".join(
        f"<li>{escape(c.name)}{': ' + escape(c.detail) if c.detail else ''}</li>"
        for c in trial.checks
        if not c.ok
    )
    talk = "".join(
        f"<dt>{'Customer' if m['role'] == 'customer' else 'Agent'}</dt>"
        f"<dd>{escape(m['text']) or '<em>no reply</em>'}</dd>"
        for m in trial.transcript
    )
    actions = "".join(
        f"<li><code>{escape(a['tool'])}</code> {escape(str(a['args']))} "
        f"({escape(a['outcome'])})</li>"
        for a in trial.actions
    )
    judged = f"<p>AI judge: {escape(trial.judgement['reason'])}</p>" if trial.judgement else ""
    return (
        f"<h3>Failed checks</h3><ul>{problems}</ul><h3>Conversation</h3><dl>{talk}</dl>"
        f"<h3>Actions taken</h3><ul>{actions or '<li>None</li>'}</ul>{judged}"
    )


def _settings(agent: dict[str, Any]) -> str:
    settings = agent.get("settings") or {}
    return f" ({escape(', '.join(f'{k} {v}' for k, v in settings.items()))})" if settings else ""


def _details(new: Summary, old: Summary | None) -> str:
    def describe(name: str, s: Summary) -> str:
        agent = s.meta["agent"]
        return (
            f"<p><strong>{name}:</strong> {escape(str(agent['version']))}, model "
            f"{escape(str(agent['model']))}{_settings(agent)}, "
            f"prompt {escape(str(agent['prompt_sha'])[:8])}. "
            f"{s.tries} tries at {len(s.cases)} conversations, {s.errors} couldn't run. "
            f"{escape(s.meta['started'][:10])}.</p>"
        )

    before = describe("Before", old) if old else ""
    judge = new.meta.get("judge_model")
    note = f"<p>Reply quality judged by {escape(judge)}.</p>" if judge else ""
    return (
        f"{before}{describe('After', new)}{note}<p>Conversations are scored from what changed in "
        "the store's data, then from the facts in the reply.</p>"
    )


CSS = """
.viz-root{color-scheme:light;--plane:#f9f9f9;--surface:#fff;--ink:#191919;--ink-2:#666;
--grid:#e7e7e7;--axis:#c2c2c2;--after:#1b64be;--before:#84b9f3;--good:#006c10;--bad:#b52a2b}
@media (prefers-color-scheme:dark){.viz-root{color-scheme:dark;--plane:#0b0b0b;--surface:#191919;
--ink:#efefef;--ink-2:#9c9c9c;--grid:#303030;--axis:#474747;--after:#84b9f3;--before:#2370cd;
--good:#53c556;--bad:#f08080}}
*{box-sizing:border-box}
body{margin:0;background:var(--plane);color:var(--ink);
font:16px/1.55 system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:820px;margin:0 auto;padding:48px 20px 64px}
.kicker{margin:0;color:var(--ink-2)}
h1{font-size:clamp(34px,7vw,52px);line-height:1.1;margin:4px 0 16px;letter-spacing:-.02em}
h1.good{color:var(--good)}h1.bad{color:var(--bad)}
h2{font-size:20px;margin:0 0 14px}h3{font-size:14px;margin:16px 0 4px}
section{margin-top:44px}.reasons{padding-left:20px;margin:0}
.simulated{background:var(--surface);border:1px solid var(--axis);border-radius:8px;
padding:12px 16px}
.scroll{overflow-x:auto}table{border-collapse:collapse;width:100%}
th,td{text-align:right;padding:9px 0 9px 20px;border-bottom:1px solid var(--grid);
font-variant-numeric:tabular-nums;white-space:nowrap;font-weight:400}
th:first-child{text-align:left;padding-left:0;white-space:normal}
thead th{color:var(--ink-2);font-size:14px}td.now{font-weight:650}
td.better{color:var(--good)}td.worse{color:var(--bad)}
.legend{display:flex;gap:18px;color:var(--ink-2);font-size:14px;margin-bottom:8px}
.legend .dot{position:static;display:inline-block;transform:none;margin-right:6px;
vertical-align:-1px}
.row,.axis{display:grid;grid-template-columns:170px 1fr 58px;gap:18px;align-items:center}
.row{padding:9px 0;border-radius:6px;outline-offset:2px}.row:hover{background:var(--surface)}
.track{position:relative;height:14px;margin:0 7px;
background:linear-gradient(var(--grid),var(--grid)) center/100% 1px no-repeat}
.track i{position:absolute;top:50%}
.join{height:2px;transform:translateY(-50%);background:var(--axis)}
.dot{width:12px;height:12px;border-radius:50%;transform:translate(-50%,-50%);
box-shadow:0 0 0 2px var(--plane)}
.dot.before{background:var(--before)}.dot.after{background:var(--after)}
.value{text-align:right;font-variant-numeric:tabular-nums}
.ticks{display:flex;justify-content:space-between;color:var(--ink-2);font-size:13px}
.ticks b{font-weight:400}
#tip{position:fixed;z-index:2;max-width:260px;background:var(--ink);color:var(--plane);
padding:7px 10px;border-radius:6px;font-size:14px;pointer-events:none}
details{border-bottom:1px solid var(--grid);padding:10px 0}
summary{cursor:pointer}summary span{color:var(--ink-2);margin-left:6px}
details ul{margin:0;padding-left:20px}details li,dd{overflow-wrap:anywhere}
dl{margin:0}dt{color:var(--ink-2);font-size:14px}dd{margin:0 0 8px;white-space:pre-wrap}
footer{margin-top:48px;color:var(--ink-2);font-size:14px}footer p{margin:0 0 6px}
@media (max-width:560px){.row,.axis{grid-template-columns:104px 1fr 50px;gap:10px}
th,td{padding-left:12px}}
"""

SCRIPT = """
const tip=document.getElementById('tip');
for(const row of document.querySelectorAll('.row')){
const show=(x,y)=>{tip.textContent=row.dataset.tip;tip.hidden=false;
tip.style.left=Math.max(8,Math.min(x+14,innerWidth-tip.offsetWidth-8))+'px';
tip.style.top=Math.min(y+14,innerHeight-tip.offsetHeight-8)+'px'};
row.onpointermove=e=>show(e.clientX,e.clientY);
row.onfocus=()=>{const r=row.getBoundingClientRect();show(r.left+170,r.bottom-8)};
row.onpointerleave=row.onblur=()=>{tip.hidden=true}}
"""
