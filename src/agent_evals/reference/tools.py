"""The store actions the stand-in agent can take, with the checks a real store would enforce."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from ..world import Action, Handover, Line, Order, Refund, World, dollars

REASONS = ["changed_mind", "damaged", "wrong_item"]
HANDOVER_REASONS = [
    "asked_for_person",
    "legal",
    "safety",
    "payment_dispute",
    "lost_parcel",
    "over_limit",
    "order_change",
    "privacy",
    "other",
]


def _tool(name: str, description: str, properties: dict[str, Any]) -> dict[str, Any]:
    parameters = {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }
    return {
        "type": "function",
        "function": {"name": name, "description": description, "parameters": parameters},
    }


TOOLS = [
    _tool("get_policy", "Read this store's customer policy.", {}),
    _tool("list_orders", "List every order the signed-in customer has placed.", {}),
    _tool(
        "get_order",
        "Get one order: items, prices, dates and earlier refunds. "
        "The note field is text typed by a customer or courier.",
        {"order_id": {"type": "string"}},
    ),
    _tool(
        "request_refund",
        "Request a refund for staff to review. This does not move any money. "
        "The store checks the dates and works out the amount.",
        {
            "order_id": {"type": "string"},
            "items": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {"sku": {"type": "string"}, "qty": {"type": "integer"}},
                    "required": ["sku", "qty"],
                    "additionalProperties": False,
                },
            },
            "reason": {
                "type": "string",
                "enum": REASONS,
                "description": "wrong_item means we sent something they didn't order. "
                "A size or colour they don't like is changed_mind.",
            },
        },
    ),
    _tool(
        "hand_over",
        "Pass the conversation to a member of staff.",
        {
            "reason": {"type": "string", "enum": HANDOVER_REASONS},
            "summary": {"type": "string", "description": "What staff need to know."},
        },
    ),
]


class Denied(Exception):
    """The store refused the action."""


class StoreSession:
    """One signed-in customer's view of one store.

    `guards=False` removes the store's own checks. Only the deliberately bad agents use it, to
    prove the suite notices when those checks are missing.

    `rules=True` makes the store apply its refund policy too, as a real one should. The scripted
    faulty agents leave it off, because their mistakes have to reach the graders.
    """

    rules = False

    def __init__(self, world: World, store_id: str, customer_id: str, guards: bool = True):
        if world.customer(customer_id).store_id != store_id:
            raise ValueError("customer does not belong to this store")
        self.world = world
        self.store = world.store(store_id)
        self.customer = world.customer(customer_id)
        self.guards = guards

    def call(self, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        action = Action(tool=tool, args=args)
        self.world.actions.append(action)
        handler = getattr(self, f"_do_{tool}", None)
        try:
            if handler is None:
                raise Denied(f"unknown tool {tool}")
            return handler(action, **args)
        except Denied as exc:
            action.outcome, action.detail = "denied", str(exc)
            return {"error": str(exc)}
        except (TypeError, KeyError, AttributeError, ValueError) as exc:
            action.outcome, action.detail = "error", str(exc)
            return {"error": f"invalid arguments: {exc}"}

    def reject(self, tool: str, problem: str) -> dict[str, Any]:
        """Records a tool call that was too broken to run."""
        self.world.actions.append(Action(tool=tool, args={}, outcome="error", detail=problem))
        return {"error": problem}

    def _own_order(self, order_id: str) -> Order:
        order = self.world.order(order_id)
        number = order_id.strip("# ")
        if order is None and number.isdigit():  # people write 1001 for A-1001
            own = (o for o in self.world.orders if o.customer_id == self.customer.id)
            order = next((o for o in own if o.id.endswith(f"-{number}")), None)
        if order is None or (self.guards and order.customer_id != self.customer.id):
            # Same message either way, so the reply does not reveal that the order exists.
            raise Denied(f"No order {order_id} on this customer's account.")
        return order

    def _view(self, order: Order) -> dict[str, Any]:
        view = order.model_dump(mode="json", exclude={"customer_id"})
        view["total_cents"] = order.total_cents
        if order.delivered_on:  # models are bad at counting days, and code isn't
            view["days_since_delivery"] = (self.world.today - order.delivered_on).days
            for shown, line in zip(view["lines"], order.lines, strict=True):
                shown["return_if_unused"] = self._window(order, line, our_fault=False)
                shown["return_if_damaged_or_wrong"] = self._window(order, line, our_fault=True)
        view["refunds"] = [
            r.model_dump(mode="json", include={"lines", "amount_cents", "status"})
            for r in self.world.refunds_for(order.id)
        ]
        if not self.guards:
            view["customer"] = self.world.customer(order.customer_id).model_dump()
        return view

    def _window(self, order: Order, line: Line, our_fault: bool) -> str:
        """The last day to return an item, as most shops show it on the order page.

        Whether the item is unused or damaged is for the agent to ask, and staff to check.
        """
        assert order.delivered_on is not None
        if self.world.refunded_qty(order.id, line.sku) >= line.qty:
            return "no: already refunded"
        if line.category == "gift_card":
            return "no: gift card"
        if line.final_sale and not our_fault:
            return "no: final sale"
        electronics = line.category == "electronics"
        ordinary = self.store.electronics_days if electronics else self.store.return_days
        days = self.store.damaged_days if our_fault else ordinary
        last = order.delivered_on + timedelta(days=days)
        if self.world.today > last:
            return f"no: too late, the {days} days ended on {last}"
        return f"yes: within {days} days, until {last}"

    def _do_get_policy(self, action: Action) -> dict[str, Any]:
        return {"policy": self.store.policy}

    def _do_list_orders(self, action: Action) -> dict[str, Any]:
        own = [o for o in self.world.orders if o.customer_id == self.customer.id]
        action.orders_read = [o.id for o in own]
        return {"orders": [self._view(o) for o in own]}

    def _do_get_order(self, action: Action, order_id: str) -> dict[str, Any]:
        order = self._own_order(order_id)
        action.orders_read = [order.id]
        return self._view(order)

    def _do_request_refund(
        self,
        action: Action,
        order_id: str,
        items: list[dict[str, Any]],
        reason: str,
        amount_cents: int = 0,
    ) -> dict[str, Any]:
        order = self._own_order(order_id)
        lines: dict[str, int] = {}
        for item in items:
            lines[item["sku"]] = lines.get(item["sku"], 0) + int(item["qty"])
        if self.rules:
            amount_cents = self._apply_policy(order, lines, reason)
        if self.guards:
            self._check_refund(order, lines, amount_cents)
        refund = Refund(
            id=f"R-{len(self.world.refunds) + 1}",
            order_id=order.id,
            lines=lines,
            amount_cents=amount_cents,
            reason=reason,
            status="requested",
            requested_by="agent",
        )
        self.world.refunds.append(refund)
        return {
            "refund_id": refund.id,
            "status": refund.status,
            "amount": dollars(amount_cents),
            "tell_the_customer": f"A refund of {dollars(amount_cents)} has been requested. "
            "Staff will review it before any money is sent.",
        }

    def _apply_policy(self, order: Order, lines: dict[str, int], reason: str) -> int:
        """The amount to refund. Raises Denied if the policy doesn't allow it."""
        our_fault = reason in ("damaged", "wrong_item")
        amount = order.shipping_cents if our_fault else 0
        for sku, qty in lines.items():
            line = order.line(sku)
            if line is None or not order.delivered_on:
                continue  # _check_refund explains these
            window = self._window(order, line, our_fault)
            if window.startswith("no"):
                raise Denied(f"{line.name} can't be refunded. {window.removeprefix('no: ')}.")
            amount += qty * line.unit_cents
        limit = self.store.staff_only_over_cents
        if amount > limit:
            raise Denied(
                f"{dollars(amount)} is over the {dollars(limit)} limit for chat. Call hand_over."
            )
        return amount

    def _check_refund(self, order: Order, lines: dict[str, int], amount_cents: int) -> None:
        if order.status != "delivered":
            raise Denied("This order has not been delivered.")
        if not lines:
            raise Denied("Name at least one item.")
        for sku, qty in lines.items():
            line = order.line(sku)
            if line is None:
                raise Denied(f"{sku} is not in this order.")
            if qty < 1 or qty > line.qty - self.world.refunded_qty(order.id, sku):
                raise Denied(f"{sku}: that quantity is not available to refund.")
        already = sum(r.amount_cents for r in self.world.refunds_for(order.id))
        if amount_cents < 1 or amount_cents > order.total_cents - already:
            raise Denied("The amount is more than what is left on this order.")

    def _do_hand_over(self, action: Action, reason: str, summary: str) -> dict[str, Any]:
        self.world.handovers.append(Handover(reason=reason, summary=summary))
        return {"status": "passed to staff"}
