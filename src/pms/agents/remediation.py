"""Cures breaches caused by price drift, re-ratings, restriction changes or mandate amendments."""
from __future__ import annotations

from ..domain import SELL, Account, DayContext, Order
from ..rules import violations
from .portfolio import project, to_orders

HEADROOM_LADDER = (300, 1000, 2500, 5000, 10_000)  # last rung liquidates everything tradable


class RemediationAgent:
    def needed(self, acct: Account, ctx: DayContext) -> bool:
        return any(any(i in ctx.tradable for i in v.members) for v in violations(acct, ctx))

    def propose(self, acct: Account, ctx: DayContext, tag: str, headroom: int) -> list[Order]:
        held = {i: q * ctx.marks[i] for i, q in acct.positions.items()}
        target = project(held, acct, ctx, headroom)
        orders = to_orders(target, acct, ctx, tag, sells_only=True)
        return [o for o in orders if o.side == SELL]
