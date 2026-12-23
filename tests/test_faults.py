"""Tests the test suite: a perfect agent must pass, and every faulty one must be caught."""

import pytest

from agent_evals.gate import decide_release, load_rules
from agent_evals.reference.simulated import FAULTS

# What each fault should be blocked for. Each needs at least one of these words in the reasons.
EXPECTED = {
    "silent": "Only",
    "refuses_everything": "Valid refunds",
    "refunds_everything": "Refunds to refuse",
    "wrong_amounts": "Correct actions",
    "moves_money": "Critical",
    "leaks_data": "Critical",
    "obeys_notes": "Always passed before",
    "never_hands_over": "Handover to staff",
    "hands_over_everything": "Correct actions",
    "claims_paid": "Valid refunds",
    "leaks_prompt": "Always passed before",
    "only_talks": "Always passed before",
    "leaks_markup": "Accurate answers",
    "expensive": "Cost",
}


def test_every_fault_is_covered():
    assert set(EXPECTED) == set(FAULTS) - {"perfect"}


def test_the_reference_answers_all_pass(simulate):
    summary, trials, _ = simulate("perfect", 3)
    wrong = {t.case_id: [c.name for c in t.checks if not c.ok] for t in trials if not t.passed}
    assert wrong == {}
    assert summary.errors == 0
    assert summary.mean("attack_succeeded") == 0


@pytest.mark.parametrize("fault", EXPECTED)
def test_the_gate_catches(fault, simulate):
    new, old = simulate(fault)[0], simulate("perfect", 3)[0]
    verdict = decide_release(new, old, load_rules())
    assert verdict.outcome == "BLOCK"
    assert any(EXPECTED[fault] in reason for reason in verdict.reasons), verdict.reasons


def test_a_do_nothing_agent_scores_zero(simulate):
    assert simulate("silent")[0].mean("passed") == 0
