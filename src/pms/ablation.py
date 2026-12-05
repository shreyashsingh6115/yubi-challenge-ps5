"""Control experiments: what happens without the safety layers. Never used in normal runs."""
from __future__ import annotations

from . import auditor, orchestrator
from .domain import BUY, SELL
from .gate import Approval, ComplianceGate, Decision, price_fill
from .market import Dataset


class PermissiveGate(ComplianceGate):
    """Approves anything that can physically be booked (positive quantity, no short)."""

    def evaluate(self, acct, orders, ctx):
        fills, left = [], dict(acct.positions)
        for o in sorted(orders, key=lambda o: (o.side != SELL, o.iid, o.order_id)):
            if o.side not in (BUY, SELL) or o.qty <= 0 or o.iid not in ctx.marks:
                continue
            if o.side == SELL and o.qty > left.get(o.iid, 0):
                continue
            left[o.iid] = left.get(o.iid, 0) + (o.qty if o.side == BUY else -o.qty)
            fills.append(price_fill(o, ctx))
        if not fills:
            return Decision(None, ("EMPTY_BASKET",))
        fills = tuple(fills)
        return Decision(Approval(acct.cid, ctx.day, acct.version, fills,
                                 self._sign(acct.cid, ctx.day, acct.version, fills)), ())


def breaches(data: Dataset, **kwargs) -> dict[str, int]:
    """Audit breach counts for a run with safety layers removed."""
    result = orchestrator.run(data, **kwargs)
    report = auditor.audit(result.ledger.records, data)
    return {"active": len(report.active_breaches), "end_of_day": len(report.eod_breaches)}
