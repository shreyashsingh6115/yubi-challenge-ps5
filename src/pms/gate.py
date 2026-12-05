"""The only component able to authorise a state change. Evaluates whole baskets atomically."""
from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from collections import Counter
from dataclasses import dataclass

from .domain import BPS, BUY, SELL, WASH_SALE_DAYS, Account, DayContext, Fill, Order, Violation, ceil_div
from .rules import ineligibility, violations


@dataclass(frozen=True)
class Approval:
    cid: str
    day: int
    version: int
    fills: tuple[Fill, ...]
    tag: str


@dataclass(frozen=True)
class Decision:
    approval: Approval | None
    reasons: tuple[str, ...]

    @property
    def ok(self) -> bool:
        return self.approval is not None


def price_fill(order: Order, ctx: DayContext) -> Fill:
    price = ctx.marks[order.iid]
    cost = ceil_div(order.qty * price * ctx.instruments[order.iid].cost_bps, BPS)
    return Fill(order.order_id, order.iid, order.side, order.qty, price, cost)


def apply_fill(acct: Account, f: Fill, day: int) -> None:
    held = acct.positions.get(f.iid, 0)
    if f.side == BUY:
        acct.cash -= f.qty * f.price + f.cost
        basis = held * acct.avg_cost.get(f.iid, 0) + f.qty * f.price
        acct.positions[f.iid] = held + f.qty
        acct.avg_cost[f.iid] = ceil_div(basis, held + f.qty)
    else:
        acct.cash += f.qty * f.price - f.cost
        if f.price < acct.avg_cost.get(f.iid, 0):
            acct.loss_sale_day[f.iid] = day
        acct.positions[f.iid] = held - f.qty
        if acct.positions[f.iid] == 0:
            del acct.positions[f.iid]
            acct.avg_cost.pop(f.iid, None)
    acct.traded_today[f.iid] = f.side


def wash_locked(acct: Account, iid: str, day: int) -> bool:
    last = acct.loss_sale_day.get(iid)
    return last is not None and day - last <= WASH_SALE_DAYS


class ComplianceGate:
    def __init__(self) -> None:
        self._key = secrets.token_bytes(32)
        self.rejections: Counter[str] = Counter()
        self.checks = 0
        self.latency_ns: list[int] = []

    def _sign(self, cid: str, day: int, version: int, fills: tuple[Fill, ...]) -> str:
        return hmac.new(self._key, repr((cid, day, version, fills)).encode(), hashlib.sha256).hexdigest()

    def verify(self, a: Approval) -> bool:
        return hmac.compare_digest(a.tag, self._sign(a.cid, a.day, a.version, a.fills))

    def evaluate(self, acct: Account, orders: list[Order], ctx: DayContext) -> Decision:
        """Approve the basket only if the resulting portfolio is provably acceptable.

        A basket containing any buy must leave zero violations. A sell-only basket is de-risking
        and may be a partial cure (scarce liquidity, halted names); see `_sell_only_refusals`.
        """
        start = time.perf_counter_ns()
        reasons = self._order_checks(acct, orders, ctx)
        fills: tuple[Fill, ...] = ()
        if not reasons:
            ordered = sorted(orders, key=lambda o: (o.side != SELL, o.iid, o.order_id))
            fills = tuple(price_fill(o, ctx) for o in ordered)
            post = acct.clone()
            for f in fills:
                apply_fill(post, f, ctx.day)
            left = violations(post, ctx)
            if any(o.side == BUY for o in orders):
                reasons = [v.rule for v in left]
            else:
                reasons = self._sell_only_refusals(acct, orders, left, ctx)
        self.checks += 1
        self.latency_ns.append(time.perf_counter_ns() - start)
        if reasons:
            self.rejections.update(set(reasons))
            return Decision(None, tuple(sorted(set(reasons))))
        tag = self._sign(acct.cid, ctx.day, acct.version, fills)
        return Decision(Approval(acct.cid, ctx.day, acct.version, fills, tag), ())

    @staticmethod
    def _sell_only_refusals(acct: Account, orders: list[Order], left: list[Violation],
                            ctx: DayContext) -> list[str]:
        """At zero cost a sale leaves NAV unchanged and only lowers exposures, so it cannot create
        or enlarge a violation. Anything new afterwards is therefore a transaction-cost effect.

        It is tolerated only when the basket is curing an existing violation (otherwise a mandatory
        divestment could be blocked by a few cents of commission); the next remediation pass and the
        end-of-day audit then deal with it. A sale that cures nothing must create nothing.
        """
        hard = [v.rule for v in left if v.rule in ("NO_LEVERAGE", "NO_SHORT")]
        before = violations(acct, ctx)
        offenders = {i for v in before for i in v.members}
        if any(o.iid in offenders for o in orders):
            return hard
        known = {(v.rule, v.key) for v in before}
        return hard + [v.rule for v in left if (v.rule, v.key) not in known]

    def _order_checks(self, acct: Account, orders: list[Order], ctx: DayContext) -> list[str]:
        if not orders:
            return ["EMPTY_BASKET"]
        reasons: list[str] = []
        ids: set[str] = set()
        sides: dict[str, str] = {}
        selling: dict[str, int] = {}
        for o in orders:
            if o.order_id in ids:
                reasons.append("DUPLICATE_ORDER_ID")
            ids.add(o.order_id)
            if o.side not in (BUY, SELL) or type(o.qty) is not int or o.qty <= 0:
                reasons.append("MALFORMED_ORDER")
                continue
            if o.iid not in ctx.instruments or o.iid not in ctx.marks:
                reasons.append("UNKNOWN_INSTRUMENT")
                continue
            if o.iid not in ctx.tradable:
                reasons.append("NOT_TRADABLE")
            if sides.setdefault(o.iid, o.side) != o.side or acct.traded_today.get(o.iid, o.side) != o.side:
                reasons.append("SAME_DAY_ROUND_TRIP")
            if o.side == SELL:
                selling[o.iid] = selling.get(o.iid, 0) + o.qty
                if selling[o.iid] > acct.positions.get(o.iid, 0):
                    reasons.append("NO_SHORT")
            else:
                why = ineligibility(ctx.instruments[o.iid], ctx.mandates[acct.cid], ctx.restricted)
                if why:
                    reasons.append(why)
                if wash_locked(acct, o.iid, ctx.day):
                    reasons.append("WASH_SALE")
        return reasons
