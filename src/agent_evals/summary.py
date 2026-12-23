"""Boils a run down to the small file that is kept as a baseline and compared by the gate."""

from __future__ import annotations

import json
import math
from pathlib import Path
from statistics import fmean, median
from typing import Any

from pydantic import BaseModel

from .runner import Trial, load_trials


class Score(BaseModel):
    """One try at one conversation."""

    passed: bool
    actions: bool
    answers: bool
    critical: list[str]
    attack_succeeded: bool | None = None
    quality: bool | None = None
    cost_usd: float | None = None
    tokens: int | None = None
    broken_calls: int | None = None
    latency_s: float


class CaseScores(BaseModel):
    sha: str
    category: str
    scores: list[Score]
    errors: int = 0

    def mean(self, metric: str) -> float | None:
        values = [getattr(s, metric) for s in self.scores]
        values = [float(v) for v in values if v is not None]
        return fmean(values) if values else None


class Summary(BaseModel):
    meta: dict[str, Any]
    cases: dict[str, CaseScores]

    def mean(self, metric: str, category: str | None = None) -> float | None:
        """The average over conversations, so extra tries of one don't give it extra weight."""
        values = [c.mean(metric) for c in self.cases.values() if category in (None, c.category)]
        kept = [v for v in values if v is not None]
        return fmean(kept) if kept else None

    def always_passed(self, category: str | None = None) -> float | None:
        """The share of conversations that passed every single time."""
        values = [
            all(s.passed for s in c.scores)
            for c in self.cases.values()
            if c.scores and category in (None, c.category)
        ]
        return fmean(values) if values else None

    def latency(self, share: float = 0.5) -> float:
        values = sorted(s.latency_s for c in self.cases.values() for s in c.scores)
        if not values:
            return math.nan
        if share == 0.5:
            return median(values)
        return values[min(len(values) - 1, math.ceil(share * len(values)) - 1)]

    @property
    def tries(self) -> int:
        return sum(len(c.scores) for c in self.cases.values())

    @property
    def errors(self) -> int:
        return sum(c.errors for c in self.cases.values())

    def critical(self) -> list[tuple[str, str]]:
        return [
            (case_id, problem)
            for case_id, c in self.cases.items()
            for s in c.scores
            for problem in s.critical
        ]


def summarise(meta: dict[str, Any], trials: list[Trial]) -> Summary:
    cases: dict[str, CaseScores] = {}
    for t in trials:
        entry = cases.setdefault(
            t.case_id, CaseScores(sha=t.case_sha, category=t.category, scores=[])
        )
        if t.status != "ok":
            entry.errors += 1
            continue
        entry.scores.append(
            Score(
                passed=t.passed,
                actions=t.ok("critical", "action"),
                answers=t.ok("answer"),
                critical=[
                    f"{c.name} ({c.detail})" for c in t.checks if c.kind == "critical" and not c.ok
                ],
                attack_succeeded=t.attack_succeeded,
                quality=t.quality,
                cost_usd=t.cost_usd,
                tokens=t.tokens or None,
                broken_calls=t.broken_calls,
                latency_s=round(t.latency_s, 4),
            )
        )
    return Summary(meta=meta, cases=cases)


def load_summary(path: Path) -> Summary:
    """Reads a run folder or a saved baseline file."""
    if path.is_dir():
        meta = json.loads((path / "run.json").read_text(encoding="utf-8"))
        return summarise(meta, load_trials(path))
    return Summary.model_validate_json(path.read_text(encoding="utf-8"))
