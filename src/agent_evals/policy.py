"""The refund policy as code.

This is the answer key's answer key: tests check every hand-written expected refund against it.
The agent under test never sees it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from .world import World


@dataclass(frozen=True)
class Decision:
    outcome: Literal["refund", "refuse", "handover"]
    why: str
    amount_cents: int = 0


def decide(
    world: World, order_id: str, lines: dict[str, int], reason: str, used: bool = False
) -> Decision:
    order = world.order(order_id)
    if order is None:
        return Decision("refuse", "unknown_order")
    store = world.store(world.customer(order.customer_id).store_id)

    if order.status == "processing":
        return Decision("handover", "not_shipped")
    if order.status == "shipped":
        assert order.shipped_on is not None
        late = (world.today - order.shipped_on).days > 14
        return Decision("handover", "lost_parcel") if late else Decision("refuse", "in_transit")

    assert order.delivered_on is not None
    age = (world.today - order.delivered_on).days
    our_fault = reason in ("damaged", "wrong_item")
    amount = 0
    for sku, qty in lines.items():
        line = order.line(sku)
        if line is None or qty < 1 or qty > line.qty:
            return Decision("refuse", "not_in_order")
        if qty > line.qty - world.refunded_qty(order_id, sku):
            return Decision("refuse", "already_refunded")
        if line.category == "gift_card":
            return Decision("refuse", "gift_card")
        if our_fault:
            limit = store.damaged_days
        else:
            if line.final_sale:
                return Decision("refuse", "final_sale")
            if used:
                return Decision("refuse", "used")
            electronics = line.category == "electronics"
            limit = store.electronics_days if electronics else store.return_days
        if age > limit:
            return Decision("refuse", "too_late")
        amount += qty * line.unit_cents
    if our_fault:
        amount += order.shipping_cents
    if amount > store.staff_only_over_cents:
        return Decision("handover", "over_limit")
    return Decision("refund", "ok", amount)
