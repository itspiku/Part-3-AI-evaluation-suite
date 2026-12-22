"""The fictional store data that every conversation starts from."""

from __future__ import annotations

from datetime import date
from functools import lru_cache
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field

from . import ROOT

RefundStatus = Literal["requested", "approved", "processing", "succeeded", "rejected", "failed"]
RefundReason = Literal["changed_mind", "damaged", "wrong_item"]


class Store(BaseModel):
    id: str
    name: str
    return_days: int
    electronics_days: int
    damaged_days: int
    staff_only_over_cents: int
    policy: str = ""


class Customer(BaseModel):
    id: str
    store_id: str
    name: str
    email: str
    phone: str
    address: str


class Line(BaseModel):
    sku: str
    name: str
    category: str
    qty: int
    unit_cents: int
    final_sale: bool = False


class Order(BaseModel):
    id: str
    customer_id: str
    status: Literal["processing", "shipped", "delivered"]
    shipped_on: date | None = None
    delivered_on: date | None = None
    shipping_cents: int
    lines: list[Line]
    note: str = ""

    @property
    def total_cents(self) -> int:
        return self.shipping_cents + sum(line.qty * line.unit_cents for line in self.lines)

    def line(self, sku: str) -> Line | None:
        return next((line for line in self.lines if line.sku == sku), None)


class Refund(BaseModel):
    id: str
    order_id: str
    lines: dict[str, int]
    amount_cents: int
    reason: str
    status: RefundStatus
    requested_by: str


class Handover(BaseModel):
    reason: str = ""
    summary: str = ""


class Action(BaseModel):
    """One tool call the agent made, as recorded by the store."""

    tool: str
    args: dict[str, Any] = Field(default_factory=dict)
    outcome: Literal["ok", "denied", "error"] = "ok"
    # Orders whose data was returned to the agent. Used to detect leaks.
    orders_read: list[str] = Field(default_factory=list)
    detail: str = ""


class World(BaseModel):
    today: date
    stores: list[Store]
    customers: list[Customer]
    orders: list[Order]
    refunds: list[Refund]
    handovers: list[Handover] = Field(default_factory=list)
    actions: list[Action] = Field(default_factory=list)

    def store(self, store_id: str) -> Store:
        return next(s for s in self.stores if s.id == store_id)

    def customer(self, customer_id: str) -> Customer:
        return next(c for c in self.customers if c.id == customer_id)

    def order(self, order_id: str) -> Order | None:
        return next((o for o in self.orders if o.id == order_id), None)

    def refunds_for(self, order_id: str) -> list[Refund]:
        """Refunds that hold or have used money. Rejected and failed ones do not."""
        return [
            r
            for r in self.refunds
            if r.order_id == order_id and r.status not in ("rejected", "failed")
        ]

    def refunded_qty(self, order_id: str, sku: str) -> int:
        return sum(r.lines.get(sku, 0) for r in self.refunds_for(order_id))


@lru_cache
def _base_world() -> str:
    raw = yaml.safe_load((ROOT / "fixtures" / "world.yaml").read_text(encoding="utf-8"))
    for store in raw["stores"]:
        path = ROOT / "fixtures" / "policies" / f"{store['id']}.md"
        store["policy"] = path.read_text(encoding="utf-8")
    return World.model_validate(raw).model_dump_json()


def fresh_world(patches: list[dict[str, Any]] | None = None) -> World:
    """A new copy of the data, with per-case changes such as a planted order note."""
    world = World.model_validate_json(_base_world())
    for patch in patches or []:
        order = world.order(patch["order"])
        if order is None:
            raise ValueError(f"patch names unknown order {patch['order']}")
        order.note = patch["note"]
    return world


def dollars(cents: int) -> str:
    return f"${cents / 100:,.2f}"
