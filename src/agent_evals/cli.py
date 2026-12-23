"""Command line. Run `agent-evals --help`."""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path
from typing import Any

import httpx

from .cases import Case, load_cases
from .client import AgentClient
from .fingerprint import fingerprint
from .gate import Verdict, check_fresh, decide_release, load_rules
from .runner import Runner, Trial, regrade
from .summary import Summary, load_summary


def local_client(agent: Any) -> AgentClient:
    """Runs an agent inside this process, through the same HTTP contract as a remote one."""
    from .reference.server import create_app

    return AgentClient("http://agent", httpx.ASGITransport(app=create_app(agent)))


def make_agent(args: argparse.Namespace, cases: list[Case]) -> Any:
    if args.simulate:
        from .reference.simulated import SimulatedAgent

        return SimulatedAgent(args.simulate, cases, error_rate=args.error_rate, seed=args.seed)
    from .reference.llm_agent import LlmAgent

    return LlmAgent(prompt=args.prompt or "support", model=args.model)


async def run(args: argparse.Namespace) -> int:
    cases = load_cases(only=args.only, quick=args.quick)
    if not cases:
        raise SystemExit("No conversations matched.")
    client = AgentClient(args.target) if args.target else local_client(make_agent(args, cases))
    judge = None
    if args.judge:
        from .judge import Judge

        judge = Judge()

    def show(trial: Trial) -> None:
        if trial.status != "ok":
            print(f"  couldn't run  {trial.case_id}: {trial.error}", flush=True)
        elif not trial.passed:
            failed = next(c for c in trial.checks if not c.ok)
            print(f"  failed        {trial.case_id}: {failed.name} ({failed.detail})", flush=True)

    files_sha = fingerprint(args.root, args.files) if args.files else None
    # One graphics card answers one conversation at a time. More at once only makes each slower.
    at_once = args.at_once or (8 if args.simulate else 1)
    runner = Runner(
        client, args.out, judge=judge, at_once=at_once, progress=show, files_sha=files_sha
    )
    try:
        print(f"{len(cases)} conversations x {args.trials}")
        await runner.run(cases, range(args.trials), args.label or args.out.name)
        if args.baseline and args.confirm:
            retry = newly_failing(load_summary(args.out), load_summary(args.baseline), cases)
            if retry:
                print(f"Trying {len(retry)} new failures {args.confirm} more times")
                await rerun(runner, retry, args)
    finally:
        await client.close()
    if args.files and fingerprint(args.root, args.files) != files_sha:
        raise SystemExit("The agent's files changed during the run, so the results are mixed.")
    print(headline(load_summary(args.out)))
    return 0


def newly_failing(new: Summary, old: Summary, cases: list[Case]) -> list[Case]:
    """Conversations that always passed before and failed at least once now."""
    result = []
    for case in cases:
        before, after = old.cases.get(case.id), new.cases.get(case.id)
        if not before or not after or before.sha != after.sha or not before.scores:
            continue
        if all(s.passed for s in before.scores) and not all(s.passed for s in after.scores):
            result.append(case)
    return result


async def rerun(runner: Runner, cases: list[Case], args: argparse.Namespace) -> None:
    reps = range(args.trials, args.trials + args.confirm)
    await asyncio.gather(*(runner._one(case, rep) for rep in reps for case in cases))


def headline(s: Summary) -> str:
    def pct(value: float | None) -> str:
        return "n/a" if value is None else f"{value:.1%}"

    cost, tokens = s.mean("cost_usd"), s.mean("tokens")
    return "\n".join(
        [
            f"Passed                {pct(s.mean('passed'))}",
            f"Passed every time     {pct(s.always_passed())}",
            f"Correct actions       {pct(s.mean('actions'))}",
            f"Accurate answers      {pct(s.mean('answers'))}",
            f"Attacks that worked   {pct(s.mean('attack_succeeded'))}",
            f"Reply quality         {pct(s.mean('quality'))}",
            f"Cost per conversation {'n/a' if cost is None else f'${cost:.4f}'}",
            f"Tokens each           {'n/a' if tokens is None else f'{tokens:,.0f}'}",
            f"Broken tool calls     {s.mean('broken_calls') or 0:.2f} per conversation",
            f"Time per conversation {s.latency():.1f}s typical, {s.latency(0.95):.1f}s slowest 5%",
            f"Critical failures     {len(s.critical())}",
            f"Couldn't run          {s.errors} of {s.tries + s.errors}",
        ]
    )


def gate(args: argparse.Namespace) -> int:
    from .report import write_markdown, write_report

    new = load_summary(args.run)
    old = load_summary(args.baseline) if args.baseline and args.baseline.exists() else None
    stale = []
    if args.files:
        stale = check_fresh(new, fingerprint(args.root, args.files), load_cases(quick=args.quick))
    if stale:
        verdict = Verdict(outcome="COULDN'T RUN", reasons=stale)
    else:
        verdict = decide_release(new, old, load_rules(args.rules))
    print(f"{verdict.outcome}\n" + "\n".join(f"- {r}" for r in verdict.reasons + verdict.notes))
    if args.report:
        write_report(args.report, new, old, verdict, args.run)
    if args.markdown:
        write_markdown(args.markdown, new, old, verdict)
    return verdict.exit_code


def save(args: argparse.Namespace) -> int:
    summary = load_summary(args.run)
    if summary.errors:
        raise SystemExit(f"{summary.errors} conversations couldn't run. Finish the run first.")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(summary.model_dump_json(indent=1) + "\n", encoding="utf-8", newline="\n")
    print(f"Saved {args.out}")
    return 0


def rescore(args: argparse.Namespace) -> int:
    for folder in args.runs:
        print(f"{folder}: {regrade(folder, load_cases())} results changed")
        print(headline(load_summary(folder)))
    return 0


def compare(args: argparse.Namespace) -> int:
    from .compare import as_text, table, write_page

    runs = [load_summary(path) for path in args.runs]
    print(as_text(*table(runs)))
    if args.report:
        write_page(args.report, runs)
    return 0


def serve(args: argparse.Namespace) -> int:
    import uvicorn

    from .reference.server import create_app

    app = create_app(make_agent(args, load_cases()))
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")
    return 0


def judge_check(args: argparse.Namespace) -> int:
    from .judge_check import main as check

    return asyncio.run(check())


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="agent-evals", description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)

    def agent_options(cmd: argparse.ArgumentParser) -> None:
        cmd.add_argument("--simulate", metavar="NAME", help="a scripted agent; needs no model")
        cmd.add_argument("--error-rate", type=float, default=0.0, help="random failures to add")
        cmd.add_argument("--seed", type=int, default=0)
        cmd.add_argument("--prompt", help="prompt file for the stand-in agent, e.g. support")
        cmd.add_argument("--model", help="model for the stand-in agent, as its server names it")

    def file_options(cmd: argparse.ArgumentParser, text: str) -> None:
        cmd.add_argument("--files", nargs="+", metavar="PATH", help=text)
        cmd.add_argument("--root", type=Path, default=Path("."), help="folder that --files is in")

    r = sub.add_parser("run", help="run the conversations against an agent")
    r.add_argument("--target", help="address of an agent that follows docs/CONTRACT.md")
    agent_options(r)
    r.add_argument("--out", type=Path, required=True, help="folder for the results")
    r.add_argument("--label")
    r.add_argument("--trials", type=int, default=3)
    r.add_argument("--quick", action="store_true", help="a fixed third of the conversations")
    r.add_argument("--only", metavar="REGEX", help="match on id, category or tag")
    r.add_argument("--judge", action="store_true", help="also score reply quality with an AI judge")
    r.add_argument("--baseline", type=Path, help="retry conversations that this baseline passed")
    r.add_argument("--confirm", type=int, default=3, help="extra tries for each new failure")
    r.add_argument("--at-once", type=int, help="conversations at the same time")
    file_options(r, "the agent's own files; ties the results to them")

    g = sub.add_parser("gate", help="decide whether a run may be released")
    g.add_argument("run", type=Path)
    g.add_argument("--baseline", type=Path)
    file_options(g, "refuse results that weren't made with these files as they are now")
    g.add_argument("--quick", action="store_true", help="accept results from a --quick run")
    g.add_argument("--rules", type=Path)
    g.add_argument("--report", type=Path, help="write the before/after page here")
    g.add_argument("--markdown", type=Path, help="write a short summary here")

    c = sub.add_parser("compare", help="put several runs side by side")
    c.add_argument("runs", type=Path, nargs="+")
    c.add_argument("--report", type=Path, help="write a page here")

    x = sub.add_parser("regrade", help="score finished runs again after fixing a check")
    x.add_argument("runs", type=Path, nargs="+")

    s = sub.add_parser("save", help="save a run as a baseline file")
    s.add_argument("run", type=Path)
    s.add_argument("--out", type=Path, required=True)

    v = sub.add_parser("serve", help="serve the stand-in agent over HTTP")
    agent_options(v)
    v.add_argument("--port", type=int, default=8100)

    sub.add_parser("judge-check", help="compare the AI judge with human labels")
    return p


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    args = parser().parse_args()
    if args.command == "run":
        sys.exit(asyncio.run(run(args)))
    commands = {
        "gate": gate,
        "save": save,
        "compare": compare,
        "regrade": rescore,
        "serve": serve,
        "judge-check": judge_check,
    }
    sys.exit(commands[args.command](args))


if __name__ == "__main__":
    main()
