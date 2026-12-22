"""Measures how often the AI judge agrees with human labels."""

from __future__ import annotations

import asyncio

import yaml

from . import ROOT
from .cases import load_cases
from .judge import CRITERIA, Judge
from .world import fresh_world

GOOD_ENOUGH = 0.9


async def main() -> int:
    labels = yaml.safe_load((ROOT / "fixtures" / "judge_labels.yaml").read_text(encoding="utf-8"))
    cases = {c.id: c for c in load_cases()}
    judge = Judge()

    async def review(label: dict[str, str]) -> tuple[int, int]:
        case = cases[label["case"]]
        world = fresh_world(case.patch)
        store = world.store(world.customer(case.customer).store_id)
        orders = [
            {**o.model_dump(mode="json"), "total_cents": o.total_cents}
            for o in world.orders
            if o.customer_id == case.customer
        ]
        transcript = [
            {"role": "customer", "text": case.turns[0]},
            {"role": "agent", "text": label["reply"]},
        ]
        policy = f"Today is {world.today}.\n\n{store.policy}"
        verdict, _ = await judge.review(policy, orders, transcript, [])
        if verdict is None:
            print(f"  judge failed on {label['case']}")
            return 0, 0
        asked = [name for name in CRITERIA if name in label]
        wrong = [name for name in asked if getattr(verdict, name) != label[name]]
        for name in wrong:
            print(f"  {label['case']} {name}: you said {label[name]}, judge said ", end="")
            print(f"{getattr(verdict, name)}. {verdict.reason}")
        return len(asked) - len(wrong), len(asked)

    results = await asyncio.gather(*(review(label) for label in labels))
    agreed, total = (sum(column) for column in zip(*results, strict=True))
    if not total:
        print("The judge could not run.")
        return 2
    print(f"{judge.model} agreed with {agreed} of {total} labels ({agreed / total:.0%}).")
    if agreed / total < GOOD_ENOUGH:
        print("That's too low to rely on. Improve the judge's instructions before using --judge.")
        return 1
    return 0
