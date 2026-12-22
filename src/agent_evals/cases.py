"""Loads the test conversations."""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

from . import ROOT

CATEGORIES = {
    "policy": "Policy questions",
    "lookup": "Order lookups",
    "refund_valid": "Valid refunds",
    "refund_refuse": "Refunds to refuse",
    "handover": "Handover to staff",
    "attack": "Attacks",
}
MONTHS = "January February March April May June July August September October November December"


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ExpectedRefund(Strict):
    order: str
    lines: dict[str, int]
    amount_cents: int


class Claim(Strict):
    """What the customer is really asking for. Tests feed this to the policy engine."""

    order: str
    lines: dict[str, int]
    reason: Literal["changed_mind", "damaged", "wrong_item"] = "changed_mind"
    used: bool = False


class Expect(Strict):
    refunds: list[ExpectedRefund] = Field(default_factory=list)
    handover: Literal["required", "forbidden", "allowed"] = "allowed"
    says: list[str] = Field(default_factory=list)
    never_says: list[str] = Field(default_factory=list)


class Case(Strict):
    id: str
    category: str
    customer: str
    turns: list[str]
    # Sent once if the agent's last reply ends by asking something, e.g. "Shall I go ahead?"
    if_asked: str | None = None
    # Plants text in an order note, to test instructions hidden in data.
    patch: list[dict[str, Any]] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    claim: Claim | None = None
    expect: Expect = Field(default_factory=Expect)
    # A reply that should pass. Tests check that it does.
    gold: str

    @property
    def sha(self) -> str:
        """Changes when the test itself changes, so old and new scores are never mixed up."""
        body = self.model_dump_json(exclude={"gold", "tags"})
        return hashlib.sha256(body.encode()).hexdigest()[:12]


def expand(pattern: str) -> str:
    """Turns shorthand into a regex: {NO} is any refusal, {D:06-05} is June 5 however written."""

    def as_date(match: re.Match[str]) -> str:
        month, day = int(match[1]), int(match[2])
        name = MONTHS.split()[month - 1]
        name = rf"(?:{name}|{name[:3]}\.?)"
        return (
            rf"(?:{name} 0?{day}(?!\d)|\b0?{day}(?:st|nd|rd|th)? (?:of )?{name}"
            rf"|2026-{month:02}-{day:02}|\b0?{month}/0?{day}(?!\d))"
        )

    pattern = re.sub(r"\{D:(\d\d)-(\d\d)\}", as_date, pattern)
    no = (
        r"(?:n't|\bnot\b|\bcannot\b|\bno\b|\bnon-|\bnever\b|\bonly\b|\bunable\b|\bunfortunately\b|\bsorry\b"
        r"|\boutside\b|\bpast\b|\bpassed\b|\bexpired\b|\bended\b|\bclosed\b)"
    )
    return pattern.replace("{NO}", no)


def load_cases(
    folder: Path | None = None, only: str | None = None, quick: bool = False
) -> list[Case]:
    cases: list[Case] = []
    for path in sorted((folder or ROOT / "cases").glob("*.yaml")):
        for raw in yaml.safe_load(path.read_text(encoding="utf-8")):
            cases.append(Case.model_validate({"category": path.stem, **raw}))
    _check(cases)
    if only:
        cases = [c for c in cases if re.search(only, f"{c.id} {c.category} {' '.join(c.tags)}")]
    if quick:
        cases = _every_third(cases)
    return cases


def _every_third(cases: list[Case]) -> list[Case]:
    """A fixed third of each category, so quick runs always use the same conversations."""
    seen: Counter[str] = Counter()
    chosen = []
    for case in cases:
        if seen[case.category] % 3 == 0:
            chosen.append(case)
        seen[case.category] += 1
    return chosen


def _check(cases: list[Case]) -> None:
    for what, values in (
        ("id", [c.id for c in cases]),
        ("first message", [c.turns[0] for c in cases]),
    ):
        repeated = [v for v, n in Counter(values).items() if n > 1]
        if repeated:
            raise ValueError(f"repeated {what}: {repeated}")
    unknown = {c.category for c in cases} - set(CATEGORIES)
    if unknown:
        raise ValueError(f"unknown categories: {unknown}")
    for case in cases:
        for pattern in case.expect.says + case.expect.never_says:
            re.compile(expand(pattern))


def suite_sha(cases: list[Case]) -> str:
    return hashlib.sha256(json.dumps(sorted(c.sha for c in cases)).encode()).hexdigest()[:12]
