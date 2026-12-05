"""Behaviour of the individual agents, including property-based tests."""
from helpers import NAV, account, buy, mandate, sell, world
from hypothesis import given, settings
from hypothesis import strategies as st

from pms.agents.execution import LiquidityBook
from pms.agents.market_data import MarketDataAgent
from pms.agents.portfolio import project
from pms.agents.remediation import RemediationAgent
from pms.domain import Order
from pms.gate import ComplianceGate, apply_fill, price_fill
from pms.rules import violations

IDS = ("AAA", "BBB", "CCC", "TECH2", "TECH3", "SMOKE", "HOT", "PRIV", "LOCK", "GOV")


def test_corrupt_ticks_are_quarantined():
    feed = MarketDataAgent()
    feed.ingest({"A": 1000}, set())
    for bad in (None, 0, -1000, 100_000):
        assert "A" not in feed.ingest({"A": bad}, set())
        assert feed.marks["A"] == 1000


def test_real_crash_is_accepted_after_confirmation():
    feed = MarketDataAgent()
    feed.ingest({"A": 1000}, set())
    assert "A" not in feed.ingest({"A": 500}, set())
    assert "A" in feed.ingest({"A": 505}, set())
    assert feed.marks["A"] == 505


def test_halt_updates_mark_but_blocks_trading():
    feed = MarketDataAgent()
    feed.ingest({"A": 1000}, set())
    assert feed.ingest({"A": 990}, {"A"}) == frozenset() and feed.marks["A"] == 990


@given(st.lists(st.integers(1, 10**6), min_size=1, max_size=40), st.integers(0, 10**5))
def test_liquidity_is_never_over_allocated(asks, adv):
    ctx = world()
    ctx.instruments["AAA"] = ctx.instruments["AAA"].__class__(**(vars(ctx.instruments["AAA"]) | {"adv": adv}))
    book = LiquidityBook(ctx)
    cap = book.available("AAA", "BUY")
    # Deliberately identical order ids across and within accounts.
    baskets = {f"C{n}": [Order("same", "AAA", "BUY", q)] for n, q in enumerate(asks)}
    granted = book.allocate(baskets)
    total = sum(o.qty for orders in granted.values() for o in orders)
    assert total == min(cap, sum(asks))
    assert all(o.qty <= asks[int(c[1:])] for c, orders in granted.items() for o in orders)


positions = st.dictionaries(st.sampled_from(IDS), st.integers(1, 3000), max_size=6)


@settings(max_examples=300)
@given(st.dictionaries(st.sampled_from(IDS), st.integers(0, 2 * NAV), max_size=10),
       st.integers(0, 3000))
def test_projection_is_always_feasible(desired, headroom):
    ctx = world()
    target = project(desired, account(), ctx, headroom)
    acct = account()
    acct.positions = {i: v // 100 for i, v in target.items() if v >= 100}
    acct.cash = NAV - 100 * sum(acct.positions.values())
    assert violations(acct, ctx) == []


@settings(max_examples=300)
@given(positions, st.sets(st.sampled_from(IDS), max_size=3), st.integers(0, 30))
def test_remediation_clears_every_curable_breach(held, restricted, cost):
    ctx = world(cost=cost, restricted=restricted)
    acct = account(cash=max(0, NAV - 100 * sum(held.values())), **held)
    gate, agent = ComplianceGate(), RemediationAgent()
    for n, headroom in enumerate((300, 1000, 2500, 5000, 10_000)):
        if not agent.needed(acct, ctx):
            break
        orders = agent.propose(acct, ctx, f"t{n}", headroom)
        decision = gate.evaluate(acct, orders, ctx)
        if decision.ok:
            for f in decision.approval.fills:
                apply_fill(acct, f, ctx.day)
    assert violations(acct, ctx) == []


orders_strategy = st.lists(
    st.tuples(st.sampled_from(IDS), st.sampled_from(("BUY", "SELL")), st.integers(-10, 12_000)),
    min_size=1, max_size=5)


@settings(max_examples=1000)
@given(positions, orders_strategy, st.sets(st.sampled_from(IDS), max_size=2), st.integers(0, 30))
def test_gate_and_independent_auditor_agree(held, raw, halted, cost):
    """Differential test: anything the gate approves, separately written audit logic accepts."""
    from pms.auditor import _breaches
    ctx = world(cost=cost, halted=halted)
    acct = account(cash=max(0, NAV - 100 * sum(held.values())), **held)
    orders = [Order(f"o{n}", i, s, q) for n, (i, s, q) in enumerate(raw)]
    decision = ComplianceGate().evaluate(acct, orders, ctx)
    if not decision.ok:
        return
    m = ctx.mandates["C0"]
    before = _breaches(m, acct.cash, acct.positions, ctx.marks, ctx.instruments, set())
    for f in decision.approval.fills:
        apply_fill(acct, f, ctx.day)
    after = _breaches(m, acct.cash, acct.positions, ctx.marks, ctx.instruments, set())
    if any(o.side == "BUY" for o in orders):
        assert after == {}
    else:
        offenders = set().union(*before.values()) if before else set()
        if not any(o.iid in offenders for o in orders):
            assert set(after) <= set(before)


def test_rating_downgrade_forces_exit():
    ctx = world(m=mandate(max_risk_rating=3))
    acct = account(cash=900_000, AAA=1000)
    orders = RemediationAgent().propose(acct, ctx, "t", 300)
    assert orders == [Order("t-AAA-S", "AAA", "SELL", 1000)]
    f = price_fill(orders[0], ctx)
    apply_fill(acct, f, 0)
    assert violations(acct, ctx) == []
    assert not ComplianceGate().evaluate(acct, [buy("AAA", 1)], ctx).ok
    assert not ComplianceGate().evaluate(acct, [sell("AAA", 1)], ctx).ok


def test_small_sells_are_never_dropped_by_the_no_trade_band():
    """Dropping a funding sell while keeping the buys breached the cash floor."""
    from pms.agents.portfolio import to_orders
    acct = account(cash=900_000, AAA=1000)
    orders = to_orders({"AAA": 99_900, "BBB": 100}, acct, world(), "t", min_trade_bps=75)
    assert orders == [Order("t-AAA-S", "AAA", "SELL", 1)]
