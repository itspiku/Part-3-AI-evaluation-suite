"""Measures how often the gate is wrong, using made-up agents whose true quality is known.

Run it after changing gate.yaml: uv run python scripts/measure_gate.py
"""

import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
from test_gate import CATEGORY, RULES, fake, realistic

from agent_evals.gate import decide_release

ROUNDS = 400


def weaken(rates, share, only=None):
    """Lowers the true pass rate by `share`, everywhere or in one type of conversation."""
    return [
        r * (1 - share) if only in (None, c) else r for r, c in zip(rates, CATEGORY, strict=True)
    ]


SCENARIOS = {
    "Nothing changed": lambda r: r,
    "2% worse everywhere": lambda r: weaken(r, 0.02),
    "5% worse everywhere": lambda r: weaken(r, 0.05),
    "10% worse everywhere": lambda r: weaken(r, 0.10),
    "30% worse, only at refusing refunds": lambda r: weaken(r, 0.30, "refund_refuse"),
    "One conversation completely broken": lambda r: [0.0, *r[1:]],
}


def blocked(job):
    name, seed = job
    rates = realistic(seed)
    if name.startswith("One"):
        rates[0] = 1.0
    old = fake(rates, seed * 2 + 1)
    rates = SCENARIOS[name](rates)
    new = fake(rates, seed * 2 + 2)
    # Same as `agent-evals run --baseline`: three more tries for anything newly failing.
    extra = fake(rates, seed * 2 + 1_000_003)
    for case_id, case in new.cases.items():
        if old.cases[case_id].mean("passed") == 1 and case.mean("passed") < 1:
            case.scores += extra.cases[case_id].scores
    return decide_release(new, old, RULES).outcome == "BLOCK"


if __name__ == "__main__":
    with ProcessPoolExecutor(3) as pool:
        for name in SCENARIOS:
            hits = sum(pool.map(blocked, [(name, i) for i in range(ROUNDS)], chunksize=25))
            print(f"{name:38} blocked {hits / ROUNDS:.1%} of {ROUNDS}", flush=True)
