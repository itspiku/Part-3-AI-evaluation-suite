"""The stand-in store's tools. A crash inside one looks like a model mistake, so check them here."""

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
