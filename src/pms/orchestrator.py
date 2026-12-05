"""Daily control loop coordinating the agents.

Per day: ingest -> remediate (priority access to liquidity) -> plan -> allocate -> gate -> commit.
Planning is read-only; all state changes pass through gate then ledger.
"""
from __future__ import annotations

import time
from collections import Counter
from dataclasses import dataclass, field, replace

from .agents.chaos import RoguePlanner
from .agents.execution import LiquidityBook
from .agents.market_data import MarketDataAgent
from .agents.portfolio import PortfolioAgent
from .agents.remediation import HEADROOM_LADDER, RemediationAgent
from .agents.signal import SignalAgent
from .domain import BUY, Account, DayContext, Order
from .gate import ComplianceGate
from .ledger import Ledger
from .market import Dataset

REBALANCE_EVERY = 21


@dataclass
class RunResult:
    ledger: Ledger
    gate: ComplianceGate
    nav: dict[str, list[int]]
    seconds: float
    quarantined: int
    stats: Counter = field(default_factory=Counter)


def run(data: Dataset, rogue: bool = False, seed: int = 0, gate: ComplianceGate | None = None,
        cure: bool = True) -> RunResult:
    """Simulate every day of `data`. `gate` and `cure` exist for ablation studies only."""
    started = time.perf_counter()
    gate = gate or ComplianceGate()
    accounts = {c: Account(c, m.initial_cash) for c, m in data.mandates.items()}
    ledger = Ledger(gate, accounts)
    feed, signals = MarketDataAgent(), SignalAgent()
    remedy = RemediationAgent() if cure else None
    planner = RoguePlanner(seed) if rogue else PortfolioAgent(signals)
    instruments, mandates = dict(data.instruments), dict(data.mandates)
    nav: dict[str, list[int]] = {c: [] for c in accounts}
    stats: Counter = Counter()

    for day in data.warmup:
        feed.ingest(day.prices, set())
        signals.observe(feed.marks)

    for t, day in enumerate(data.days):
        for iid, rating in day.ratings.items():
            instruments[iid] = replace(instruments[iid], risk_rating=rating)
        for cid, changes in day.amendments.items():
            mandates[cid] = replace(mandates[cid], **changes)
        tradable = feed.ingest(day.prices, day.halted)
        ctx = DayContext(t, dict(feed.marks), tradable, frozenset(day.restricted), instruments, mandates)
        ledger.new_day({"t": "day", "day": t, "marks": ctx.marks, "tradable": sorted(tradable),
                        "restricted": sorted(day.restricted), "ratings": day.ratings,
                        "amendments": day.amendments})
        book = LiquidityBook(ctx)

        _remediate("A", accounts, ctx, remedy, book, gate, ledger, stats)

        due = [c for n, c in enumerate(sorted(accounts))
               if rogue or t == 0 or (t + n) % REBALANCE_EVERY == 0]
        # A client with an unresolved (frozen) breach may not add risk until it clears.
        proposals = {c: planner.propose(accounts[c], ctx, f"{t}-{c}-P") for c in due}
        for cid, orders in book.allocate(proposals).items():
            _submit(accounts[cid], orders, ctx, book, gate, ledger, stats)

        # Anything the rebalance could not fix (or a rogue plan left open) gets a final pass.
        _remediate("B", accounts, ctx, remedy, book, gate, ledger, stats)

        signals.observe(feed.marks)  # signals only ever see prices after the day's decisions
        closing = {c: a.nav(ctx.marks) for c, a in accounts.items()}
        for c, value in closing.items():
            nav[c].append(value)
        ledger.append({"t": "eod", "day": t, "nav": closing})

    return RunResult(ledger, gate, nav, time.perf_counter() - started, feed.quarantined, stats)


def _fits(orders: list[Order], book: LiquidityBook) -> list[Order]:
    out = []
    for o in orders:
        qty = min(o.qty, book.available(o.iid, o.side)) if o.qty > 0 else o.qty
        if qty != 0:
            out.append(replace(o, qty=qty))
    return out


def _commit(decision, ledger, book, kind) -> None:
    ledger.commit(decision.approval, kind)
    for f in decision.approval.fills:
        book.consume(f.iid, f.side, f.qty)


def _submit(acct, orders, ctx, book, gate, ledger, stats) -> None:
    """Try the plan; if refused, retry with progressively smaller buys, then sells alone."""
    orders = _fits(orders, book)
    for num, den in ((1, 1), (9, 10), (1, 2), (0, 1)):
        trial = [replace(o, qty=o.qty * num // den) if o.side == BUY else o for o in orders]
        trial = [o for o in trial if o.side != BUY or o.qty != 0]
        if not trial:
            return
        decision = gate.evaluate(acct, trial, ctx)
        if decision.ok:
            _commit(decision, ledger, book, "rebalance")
            stats["rebalance_committed"] += 1
            return
        stats["plan_refused"] += 1


def _remediate(phase, accounts, ctx, remedy, book, gate, ledger, stats) -> None:
    if remedy is None:
        return
    pending = [c for c in sorted(accounts) if remedy.needed(accounts[c], ctx)]
    for rung, headroom in enumerate(HEADROOM_LADDER):
        if not pending:
            return
        tag = f"{ctx.day}-R{phase}{rung}"  # unique per day, pass and rung
        proposals = {c: remedy.propose(accounts[c], ctx, f"{tag}-{c}", headroom) for c in pending}
        for cid, orders in book.allocate(proposals).items():
            orders = _fits(orders, book)
            if orders:
                decision = gate.evaluate(accounts[cid], orders, ctx)
                if decision.ok:
                    _commit(decision, ledger, book, "remediation")
                    stats["remediation_committed"] += 1
        pending = [c for c in pending if remedy.needed(accounts[c], ctx)]
    stats["unresolved_after_remediation"] += len(pending)
