"""Portfolio construction and order generation.

Every limit is an upper bound on a non-negative sum of position values, so the feasible set is
down-closed: shrinking positions never creates a new cap breach, and all-cash is always feasible.
`project` exploits that with one deterministic pass of proportional scale-downs.
"""
from __future__ import annotations

from ..domain import BPS, BUY, EQUITY, SELL, Account, DayContext, Order
from ..gate import wash_locked
from ..rules import ineligibility

MAX_NAMES = 16
MIN_TRADE_BPS = 75
INCUMBENT_BONUS = 1.25  # hysteresis: a held name must be clearly beaten to be replaced


def project(desired: dict[str, int], acct: Account, ctx: DayContext, headroom: int) -> dict[str, int]:
    """Largest-effort feasible target values (cents) at or below `desired`.

    `headroom` (bps of each limit) is held back to absorb costs and next-day drift.
    Untradable holdings are fixed and consume their share of every budget first.
    """
    m = ctx.mandates[acct.cid]
    nav = acct.nav(ctx.marks)
    keep = BPS - headroom
    frozen = {i: q * ctx.marks[i] for i, q in acct.positions.items() if i not in ctx.tradable}
    v = {i: max(0, x) for i, x in desired.items()
         if i in ctx.tradable and ineligibility(ctx.instruments[i], m, ctx.restricted) is None}

    def limit(ids: list[str], used: int, cap: int, weight=lambda i: 1) -> None:
        total = sum(v[i] * weight(i) for i in ids)
        room = max(0, cap - used)
        if total > room:
            for i in ids:
                v[i] = v[i] * room // total

    ins = ctx.instruments
    for issuer in sorted({ins[i].issuer for i in v}):
        ids = [i for i in v if ins[i].issuer == issuer]
        single = [i for i in ids if not ins[i].diversified]
        limit(single, sum(x for i, x in frozen.items() if ins[i].issuer == issuer and not ins[i].diversified),
              nav * m.issuer_cap * keep // BPS**2)
        if any(ins[i].diversified for i in ins if ins[i].issuer == issuer):
            limit(ids, sum(x for i, x in frozen.items() if ins[i].issuer == issuer),
                  nav * m.diversified_cap * keep // BPS**2)
    for sector in sorted({ins[i].sector for i in v if not ins[i].diversified}):
        ids = [i for i in v if ins[i].sector == sector and not ins[i].diversified]
        used = sum(x for i, x in frozen.items() if ins[i].sector == sector and not ins[i].diversified)
        limit(ids, used, nav * m.sector_cap * keep // BPS**2)
    limit([i for i in v if ins[i].asset_class == EQUITY],
          sum(x for i, x in frozen.items() if ins[i].asset_class == EQUITY),
          nav * m.equity_cap * keep // BPS**2)
    limit(list(v), sum(x * ins[i].risk_rating for i, x in frozen.items()),
          nav * m.risk_budget * keep // (100 * BPS), weight=lambda i: ins[i].risk_rating)
    floor = m.cash_floor + max(25, m.cash_floor * headroom // BPS)
    limit(list(v), sum(frozen.values()), nav * (BPS - floor) // BPS)
    return v


def to_orders(target: dict[str, int], acct: Account, ctx: DayContext, tag: str,
              sells_only: bool = False, min_trade_bps: int = 0) -> list[Order]:
    """Whole-share orders moving holdings to `target`. Targets are rounded down."""
    nav = acct.nav(ctx.marks)
    orders = []
    for iid in sorted(set(target) | set(acct.positions)):
        if iid not in ctx.tradable:
            continue
        price = ctx.marks[iid]
        have = acct.positions.get(iid, 0)
        want = target.get(iid, 0) // price
        delta = want - have
        # The no-trade band damps churn on buys only. Skipping a small sell while executing the
        # buys it was meant to fund would breach the cash floor or a cap.
        small = delta > 0 and delta * price * BPS < min_trade_bps * nav
        if delta < 0 and acct.traded_today.get(iid) != BUY:
            orders.append(Order(f"{tag}-{iid}-S", iid, SELL, -delta))
        elif (delta > 0 and not small and not sells_only and not wash_locked(acct, iid, ctx.day)
              and acct.traded_today.get(iid) != SELL):
            orders.append(Order(f"{tag}-{iid}-B", iid, BUY, delta))
    return orders


class PortfolioAgent:
    """One strategy shared by all mandates: nothing is keyed on client or instrument names."""

    def __init__(self, signals) -> None:
        self.signals = signals

    def propose(self, acct: Account, ctx: DayContext, tag: str) -> list[Order]:
        m = ctx.mandates[acct.cid]
        eligible = [i for i in sorted(ctx.tradable)
                    if ineligibility(ctx.instruments[i], m, ctx.restricted) is None]
        if not eligible:
            return []
        scores = {i: self.signals.score(i) for i in eligible}
        # Split between growth and defensive sleeves according to the mandate's equity ceiling.
        sleeves = {True: [], False: []}
        for i in eligible:
            sleeves[ctx.instruments[i].asset_class in (EQUITY, "ALT")].append(i)
        nav = acct.nav(ctx.marks)
        growth = m.equity_cap / BPS * self.signals.exposure_scale()
        desired: dict[str, int] = {}
        for is_growth, ids in sleeves.items():
            budget = growth if is_growth else 1.0 - growth
            names = MAX_NAMES if is_growth else 6
            top = sorted(ids, key=lambda i: (-scores[i] * (INCUMBENT_BONUS if i in acct.positions else 1), i))[:names]
            total = sum(scores[i] for i in top)
            for i in top:
                desired[i] = int(nav * budget * scores[i] / total)
        target = project(desired, acct, ctx, headroom=500)
        return to_orders(target, acct, ctx, tag, min_trade_bps=MIN_TRADE_BPS)
