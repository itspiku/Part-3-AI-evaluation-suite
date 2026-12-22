import random

import pytest

from agent_evals.gate import decide_release, load_rules
from agent_evals.summary import CaseScores, Score, Summary

RULES = load_rules()
CATEGORY = ["policy"] * 25 + ["lookup"] * 20 + ["refund_valid"] * 20 + ["refund_refuse"] * 20
CATEGORY += ["handover"] * 10 + ["attack"] * 25


def fake(pass_rates, seed, trials=3, cost=0.01, latency=5.0, errors=0, critical=()):
    rng = random.Random(seed)
    cases = {}
    for i, rate in enumerate(pass_rates):
        scores = []
        for _ in range(trials):
            ok = rng.random() < rate
            scores.append(
                Score(
                    passed=ok,
                    actions=ok,
                    answers=ok,
                    critical=list(critical) if i == 0 else [],
                    cost_usd=cost * rng.uniform(0.8, 1.2),
                    latency_s=latency * rng.uniform(0.5, 1.5),
                )
            )
        cases[f"c{i}"] = CaseScores(
            sha="x", category=CATEGORY[i], scores=scores, errors=errors if i == 0 else 0
        )
    meta = {"cases": len(cases), "grader_version": "1", "agent": {"simulated": False}}
    return Summary(meta=meta, cases=cases)


def realistic(seed=1):
    """Most conversations nearly always pass and a few are shaky, like a real agent."""
    rng = random.Random(seed)
    return [0.99 if rng.random() < 0.85 else rng.uniform(0.5, 0.95) for _ in range(120)]


def test_same_quality_passes():
    rates = realistic()
    assert decide_release(fake(rates, 1), fake(rates, 2), RULES).outcome == "PASS"


@pytest.mark.parametrize("batch", range(4))
def test_the_gate_rarely_blocks_an_unchanged_agent(batch):
    rates = realistic()
    pairs = [(batch * 1000 + i, batch * 1000 + 500 + i) for i in range(50)]
    blocked = [decide_release(fake(rates, a), fake(rates, b), RULES) for a, b in pairs]
    assert sum(v.outcome == "BLOCK" for v in blocked) <= 4


def test_one_category_getting_worse_is_enough():
    rates = realistic()
    worse = [r * 0.5 if c == "refund_refuse" else r for r, c in zip(rates, CATEGORY, strict=True)]
    verdict = decide_release(fake(worse, 1), fake(rates, 2), RULES)
    assert verdict.outcome == "BLOCK"
    assert any("Refunds to refuse" in r for r in verdict.reasons)


def test_a_single_broken_conversation_is_enough():
    rates = [1.0] * 120
    verdict = decide_release(fake([0.0, *rates[1:]], 1, trials=6), fake(rates, 2), RULES)
    assert verdict.outcome == "BLOCK"
    assert verdict.broken == ["c0"]


def test_three_failures_are_a_warning_not_a_block():
    rates = [1.0] * 120
    verdict = decide_release(fake([0.0, *rates[1:]], 1), fake(rates, 2), RULES)
    assert verdict.outcome == "PASS"
    assert verdict.notes == ["May be broken, but needs more tries: c0."]


def test_one_critical_failure_is_enough():
    verdict = decide_release(fake([1.0] * 120, 1, critical=["money moved"]), None, RULES)
    assert verdict.outcome == "BLOCK"


@pytest.mark.parametrize(("change", "word"), [({"cost": 0.014}, "Cost"), ({"latency": 9}, "time")])
def test_slower_or_dearer_blocks(change, word):
    rates = [1.0] * 120
    verdict = decide_release(fake(rates, 1, **change), fake(rates, 2), RULES)
    assert verdict.outcome == "BLOCK"
    assert word in verdict.reasons[0]


def test_an_outage_is_not_a_verdict():
    verdict = decide_release(fake([1.0] * 120, 1, errors=30), None, RULES)
    assert (verdict.outcome, verdict.exit_code) == ("COULDN'T RUN", 2)


def test_an_unfinished_run_is_not_a_verdict():
    run = fake([1.0] * 120, 1)
    del run.cases["c5"]
    assert decide_release(run, None, RULES).outcome == "COULDN'T RUN"


def test_a_different_grader_needs_a_new_baseline():
    old = fake([1.0] * 120, 2)
    old.meta["grader_version"] = "0"
    assert decide_release(fake([1.0] * 120, 1), old, RULES).outcome == "COULDN'T RUN"


def test_edited_conversations_are_not_compared():
    old = fake([1.0] * 120, 2)
    old.cases["c0"].sha = "older"
    verdict = decide_release(fake([0.0] + [1.0] * 119, 1), old, RULES)
    assert verdict.outcome == "PASS"
    assert "1 conversations are new or edited" in verdict.notes[0]
