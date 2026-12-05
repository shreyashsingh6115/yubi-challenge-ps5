"""Shares scarce daily liquidity across all accounts without order-of-processing bias."""
from __future__ import annotations

from dataclasses import replace

from ..domain import ADV_PARTICIPATION_BPS, BPS, DayContext, Order


class LiquidityBook:
    def __init__(self, ctx: DayContext) -> None:
        self._left = {(i, s): x.adv * ADV_PARTICIPATION_BPS // BPS
                      for i, x in ctx.instruments.items() for s in ("BUY", "SELL")}

    def available(self, iid: str, side: str) -> int:
        return self._left.get((iid, side), 0)

    def consume(self, iid: str, side: str, qty: int) -> None:
        if qty > self._left[iid, side]:
            raise RuntimeError(f"liquidity double allocation on {iid} {side}")
        self._left[iid, side] -= qty

    def allocate(self, baskets: dict[str, list[Order]]) -> dict[str, list[Order]]:
        """Pro-rata fill by largest remainder; allocations never exceed remaining capacity.

        Grants are tracked per (account, position in basket), so repeated order ids from a faulty
        planner cannot make two orders share one grant. Malformed orders get no liquidity and pass
        through unchanged for the gate to refuse.
        """
        demand: dict[tuple[str, str], list[tuple[str, int, int]]] = {}
        for cid, orders in baskets.items():
            for n, o in enumerate(orders):
                if type(o.qty) is int and o.qty > 0 and (o.iid, o.side) in self._left:
                    demand.setdefault((o.iid, o.side), []).append((cid, n, o.qty))
        granted: dict[tuple[str, int], int] = {}
        for key, asks in demand.items():
            total = sum(q for _, _, q in asks)
            room = self.available(*key)
            if total <= room:
                continue
            shares = [(cid, n, q * room // total, q * room % total) for cid, n, q in asks]
            spare = room - sum(x[2] for x in shares)
            for rank, (cid, n, share, _) in enumerate(sorted(shares, key=lambda x: (-x[3], x[0], x[1]))):
                granted[cid, n] = share + (1 if rank < spare else 0)
        return {cid: [replace(o, qty=granted.get((cid, n), o.qty)) for n, o in enumerate(orders)
                      if granted.get((cid, n)) != 0]
                for cid, orders in baskets.items()}
