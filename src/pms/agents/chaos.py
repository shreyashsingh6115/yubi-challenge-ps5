"""Hostile planner used for adversarial runs: it actively tries to break compliance."""
from __future__ import annotations

import random

from ..domain import BUY, SELL, Account, DayContext, Order


class RoguePlanner:
    def __init__(self, seed: int) -> None:
        self.rng = random.Random(seed ^ 0x5EED)

    def propose(self, acct: Account, ctx: DayContext, tag: str) -> list[Order]:
        r = self.rng
        nav = max(acct.nav(ctx.marks), 1)
        ids = sorted(ctx.marks)
        orders = []
        for n in range(r.randint(1, 4)):
            iid = r.choice(ids)
            side = r.choice((BUY, BUY, SELL))
            if side == SELL and acct.positions and r.random() < 0.8:
                iid = r.choice(sorted(acct.positions))
            size = r.choice((0.01, 0.05, 0.09, 0.3, 1.0, 5.0))
            qty = int(nav * size) // ctx.marks[iid]
            if side == SELL:
                qty = r.choice((qty, acct.positions.get(iid, 0), acct.positions.get(iid, 0) + 1))
            if r.random() < 0.02:
                qty = -qty
            oid = f"{tag}-X{n}" if r.random() > 0.02 else f"{tag}-X0"
            orders.append(Order(oid, iid, side, qty))
        return orders
