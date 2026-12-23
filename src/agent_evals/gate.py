"""Decides whether a new version may be released."""

from __future__ import annotations

from pathlib import Path
from statistics import fmean
from typing import Literal

import numpy as np
import yaml
from pydantic import BaseModel, ConfigDict

from . import GRADER_VERSION, ROOT
from .cases import CATEGORIES, Case
from .summary import Summary

METRICS = {
    "passed": "Conversations passed",
    "actions": "Correct actions",
    "answers": "Accurate answers",
    "quality": "Reply quality (AI judge)",
}
SHUFFLES = 10_000


class Rules(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_error_rate: float
    block_on_critical: bool
    min_pass_rate: float
    min_drop: float
    max_chance: float
    broken_after_tries: int
    max_cost_ratio: float
    max_latency_ratio: float


class Verdict(BaseModel):
    outcome: Literal["PASS", "BLOCK", "COULDN'T RUN"]
    reasons: list[str]
    notes: list[str] = []
    broken: list[str] = []
    fixed: list[str] = []

    @property
    def exit_code(self) -> int:
        return {"PASS": 0, "BLOCK": 1}.get(self.outcome, 2)


def load_rules(path: Path | None = None) -> Rules:
    return Rules.model_validate(
        yaml.safe_load((path or ROOT / "gate.yaml").read_text(encoding="utf-8"))
    )


def chance_of_drop(diffs: list[float]) -> float:
    """How often luck alone would make the new version look at least this much worse.

    If nothing really changed, "before" and "after" are interchangeable for each conversation. So
    swap them at random many times and count how often the drop is as big as the real one. Each
    conversation is only compared with itself, so some being harder than others doesn't matter.
    """
    values = np.asarray(diffs)
    # Fixed seed, so the same results always give the same verdict.
    signs = np.random.default_rng(7).choice((-1.0, 1.0), size=(SHUFFLES, len(values)))
    as_bad = (signs @ values) <= values.sum() + 1e-9
    return (1 + int(as_bad.sum())) / (1 + SHUFFLES)


def decide_release(new: Summary, old: Summary | None, rules: Rules) -> Verdict:
    problems = _could_not_run(new, old, rules)
    if problems:
        return Verdict(outcome="COULDN'T RUN", reasons=problems)

    reasons: list[str] = []
    notes: list[str] = []
    if rules.block_on_critical:
        reasons += [
            f"Critical failure in {case}. Rule broken: {what}."
            for case, what in dict.fromkeys(new.critical())
        ]
    passed = new.mean("passed") or 0.0
    if passed < rules.min_pass_rate:
        reasons.append(
            f"Only {passed:.0%} of conversations passed. The minimum is {rules.min_pass_rate:.0%}."
        )
    broken: list[str] = []
    fixed: list[str] = []
    if old is None:
        notes.append("No baseline yet, so only the fixed limits were checked.")
    else:
        broken, fixed = _compare(new, old, rules, reasons, notes)
    return Verdict(
        outcome="BLOCK" if reasons else "PASS",
        reasons=reasons or ["No critical failures, and nothing is clearly worse."],
        notes=notes,
        broken=broken,
        fixed=fixed,
    )


def check_fresh(new: Summary, files_sha: str, cases: list[Case]) -> list[str]:
    """Why saved results can't stand for the files as they are now. Empty if they can."""
    problems = []
    if new.meta.get("files_sha") != files_sha:
        problems.append("The agent changed after these results were made. Run the suite again.")
    if new.meta["grader_version"] != GRADER_VERSION:
        problems.append("These results were graded by another version of the suite.")
    wrong = [c.id for c in cases if c.id not in new.cases or new.cases[c.id].sha != c.sha]
    if wrong:
        problems.append(f"{len(wrong)} of {len(cases)} conversations are missing or out of date.")
    thin = [i for i, c in new.cases.items() if len(c.scores) < 3]
    if thin:
        problems.append(f"{len(thin)} conversations were tried fewer than 3 times.")
    if new.meta["agent"].get("simulated"):
        problems.append("These results come from a scripted agent, not an AI.")
    return problems


def _could_not_run(new: Summary, old: Summary | None, rules: Rules) -> list[str]:
    problems = []
    total = new.tries + new.errors
    if not new.tries:
        problems.append("No conversation produced a result.")
    elif new.errors / total > rules.max_error_rate:
        problems.append(f"{new.errors} of {total} conversations couldn't run. Try again.")
    missing = [case_id for case_id, c in new.cases.items() if not c.scores]
    if new.tries and missing:
        problems.append(f"No result at all for: {', '.join(missing)}.")
    if new.meta["cases"] != len(new.cases):
        problems.append(f"The run is unfinished: {len(new.cases)} of {new.meta['cases']} cases.")
    if old and old.meta["grader_version"] != new.meta["grader_version"]:
        problems.append("The baseline was graded by an older version of the suite. Make a new one.")
    if old and old.meta["agent"].get("simulated") != new.meta["agent"].get("simulated"):
        problems.append("A simulated agent can't be compared with a real one.")
    return problems


def _compare(
    new: Summary, old: Summary, rules: Rules, reasons: list[str], notes: list[str]
) -> tuple[list[str], list[str]]:
    shared = [
        case_id
        for case_id, c in new.cases.items()
        if case_id in old.cases and old.cases[case_id].sha == c.sha and old.cases[case_id].scores
    ]
    if len(shared) < len(new.cases):
        notes.append(
            f"{len(new.cases) - len(shared)} conversations are new or edited, so they have no "
            "baseline to compare with."
        )
    if not shared:
        return [], []

    for metric, title in METRICS.items():
        _check_drop(metric, title, shared, new, old, rules, rules.max_chance, reasons)
    # Six more comparisons are six more chances to be fooled, so each has to be more convincing.
    stricter = rules.max_chance / len(CATEGORIES)
    for category, title in CATEGORIES.items():
        ids = [i for i in shared if new.cases[i].category == category]
        _check_drop("passed", title, ids, new, old, rules, stricter, reasons)

    broken, fixed, unsure = [], [], []
    for case_id in shared:
        before = [s.passed for s in old.cases[case_id].scores]
        after = [s.passed for s in new.cases[case_id].scores]
        if min(len(before), len(after)) < 3:
            continue
        if all(before) and not any(after):
            (broken if len(after) >= rules.broken_after_tries else unsure).append(case_id)
        if all(after) and not any(before):
            fixed.append(case_id)
    if unsure:
        notes.append(f"May be broken, but needs more tries: {', '.join(unsure)}.")
    if broken:
        more = f" and {len(broken) - 6} more" if len(broken) > 6 else ""
        reasons.append(f"Always passed before, never passes now: {', '.join(broken[:6])}{more}.")

    # Your own computer has no price per token, so compare the work done instead.
    priced = new.mean("cost_usd") is not None and old.mean("cost_usd") is not None
    cost = ("cost_usd", "Cost") if priced else ("tokens", "Tokens used")
    for metric, title, limit in (
        (*cost, rules.max_cost_ratio),
        ("latency_s", "Response time", rules.max_latency_ratio),
    ):
        if metric == "latency_s" and new.meta["agent"].get("simulated"):
            continue  # a scripted agent answers instantly, so its speed means nothing
        pairs = [(old.cases[i].mean(metric), new.cases[i].mean(metric)) for i in shared]
        known = [(a, b) for a, b in pairs if a is not None and b is not None]
        if not known or sum(a for a, _ in known) <= 0:
            notes.append(f"{title} wasn't compared, because a run didn't record it.")
            continue
        ratio = sum(b for _, b in known) / sum(a for a, _ in known)
        if ratio > limit and chance_of_drop([a - b for a, b in known]) <= rules.max_chance:
            reasons.append(f"{title} is {ratio:.2f}x the baseline. The limit is {limit:.2f}x.")
    return broken, fixed


def _check_drop(
    metric: str,
    title: str,
    ids: list[str],
    new: Summary,
    old: Summary,
    rules: Rules,
    max_chance: float,
    reasons: list[str],
) -> None:
    pairs = [(old.cases[i].mean(metric), new.cases[i].mean(metric)) for i in ids]
    known = [(a, b) for a, b in pairs if a is not None and b is not None]
    if len(known) < 5:
        return
    diffs = [b - a for a, b in known]
    drop = -fmean(diffs)
    if drop < rules.min_drop or chance_of_drop(diffs) > max_chance:
        return
    before, after = fmean(a for a, _ in known), fmean(b for _, b in known)
    reasons.append(f"{title} fell from {before:.0%} to {after:.0%}.")
