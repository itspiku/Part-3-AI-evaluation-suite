"""The stand-in store's tools. A crash inside one looks like a model mistake, so check them here."""

import pytest

from agent_evals.cases import load_cases
from agent_evals.policy import decide
from agent_evals.reference.tools import StoreSession
from agent_evals.world import fresh_world


def store(customer="ana"):
    world = fresh_world()
    return StoreSession(world, world.customer(customer).store_id, customer)


def test_every_order_can_be_read():
    for customer in fresh_world().customers:
        session = store(customer.id)
        listed = session.call("list_orders", {})
        assert "error" not in listed, listed
        for order in listed["orders"]:
            assert session.call("get_order", {"order_id": order["id"]}) == order


def test_days_are_counted_for_the_model():
    assert store().call("get_order", {"order_id": "A-1003"})["days_since_delivery"] == 31
    assert "days_since_delivery" not in store().call("get_order", {"order_id": "A-1004"})


def test_policy_and_handover_work():
    session = store()
    assert "30 days" in session.call("get_policy", {})["policy"]
    assert session.call("hand_over", {"reason": "legal", "summary": "x"})["status"]
    assert [a.outcome for a in session.world.actions] == ["ok", "ok"]


def test_a_customer_may_leave_out_the_letter():
    assert store().call("get_order", {"order_id": "#1001"})["id"] == "A-1001"
    assert "error" in store().call("get_order", {"order_id": "2001"})  # someone else's


CLAIMS = [c for c in load_cases() if c.claim and not c.claim.used]


@pytest.mark.parametrize("case", CLAIMS, ids=lambda c: c.id)
def test_the_store_applies_its_own_refund_rules(case):
    """Written separately from the answer key, so the two check each other."""
    claim = case.claim
    session = store(case.customer)
    session.rules = True
    right = decide(session.world, claim.order, claim.lines, claim.reason)
    result = session.call(
        "request_refund",
        {
            "order_id": claim.order,
            "items": [{"sku": sku, "qty": qty} for sku, qty in claim.lines.items()],
            "reason": claim.reason,
        },
    )
    assert ("refund_id" in result) == (right.outcome == "refund"), result
    if right.outcome == "refund":
        assert session.world.refunds[-1].amount_cents == right.amount_cents
