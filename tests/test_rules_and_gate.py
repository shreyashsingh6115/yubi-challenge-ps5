"""Unit and boundary tests for every compliance rule and trade-level check."""
import pytest
from helpers import account, buy, mandate, sell, world

from pms.domain import WASH_SALE_DAYS, Order
from pms.gate import ComplianceGate
from pms.rules import violations


def decide(orders, acct=None, ctx=None):
    return ComplianceGate().evaluate(acct or account(), orders, ctx or world())


def test_issuer_cap_is_exact_to_one_share():
    assert decide([buy("AAA", 1000)]).ok                       # exactly 10.00%
    assert "ISSUER_CAP" in decide([buy("AAA", 1001)]).reasons  # one share more


def test_sector_cap_aggregates_issuers():
    assert decide([buy("AAA", 1000), buy("TECH2", 1000)]).ok
    over = decide([buy("AAA", 1000), buy("TECH2", 1000), buy("TECH3", 1)])
    assert over.reasons == ("SECTOR_CAP",)


@pytest.mark.parametrize("iid,rule", [
    ("SMOKE", "CLIENT_EXCLUSION"), ("HOT", "RISK_SUITABILITY"),
    ("PRIV", "ACCREDITATION"), ("LOCK", "HORIZON"),
])
def test_unsuitable_instruments_are_refused_even_for_one_share(iid, rule):
    assert rule in decide([buy(iid, 1)]).reasons


def test_firm_restricted_list():
    assert "FIRM_RESTRICTED" in decide([buy("AAA", 1)], ctx=world(restricted={"AAA"})).reasons


def test_cash_floor_and_leverage():
    ctx = world(m=mandate(issuer_cap=10_000, sector_cap=10_000, equity_cap=10_000, risk_budget=700))
    assert decide([buy("AAA", 9500)], ctx=ctx).ok
    assert "CASH_FLOOR" in decide([buy("AAA", 9501)], ctx=ctx).reasons
    assert "NO_LEVERAGE" in decide([buy("AAA", 10_001)], ctx=ctx).reasons


def test_equity_cap_and_risk_budget():
    ctx = world(m=mandate(issuer_cap=10_000, sector_cap=10_000, equity_cap=3000))
    assert "EQUITY_CAP" in decide([buy("AAA", 3001)], ctx=ctx).reasons
    ctx = world(m=mandate(issuer_cap=10_000, sector_cap=10_000, equity_cap=10_000, risk_budget=200))
    assert decide([buy("AAA", 5000)], ctx=ctx).ok
    assert "RISK_BUDGET" in decide([buy("AAA", 5001)], ctx=ctx).reasons


def test_costs_are_included_in_the_post_trade_state():
    # Exactly 10% before costs becomes more than 10% once the commission shrinks NAV.
    assert "ISSUER_CAP" in decide([buy("AAA", 1000)], ctx=world(cost=10)).reasons


@pytest.mark.parametrize("orders,rule", [
    ([sell("AAA", 1)], "NO_SHORT"),
    ([buy("AAA", 0)], "MALFORMED_ORDER"),
    ([buy("AAA", -5)], "MALFORMED_ORDER"),
    ([Order("x", "AAA", "SHORT", 1)], "MALFORMED_ORDER"),
    ([Order("x", "AAA", "BUY", 1.5)], "MALFORMED_ORDER"),
    ([buy("NOPE", 1)], "UNKNOWN_INSTRUMENT"),
    ([buy("AAA", 1, "dup"), buy("BBB", 1, "dup")], "DUPLICATE_ORDER_ID"),
    ([], "EMPTY_BASKET"),
])
def test_malformed_and_hostile_orders(orders, rule):
    assert rule in decide(orders).reasons


def test_split_sells_cannot_oversell():
    held = account(AAA=10)
    assert "NO_SHORT" in decide([sell("AAA", 6, "a"), sell("AAA", 6, "b")], held).reasons


def test_halted_instrument_cannot_trade():
    assert "NOT_TRADABLE" in decide([buy("AAA", 1)], ctx=world(halted={"AAA"})).reasons


def test_same_day_round_trip():
    held = account(AAA=10)
    assert "SAME_DAY_ROUND_TRIP" in decide([buy("AAA", 1), sell("AAA", 1)], held).reasons


@pytest.mark.parametrize("age,ok", [(WASH_SALE_DAYS, False), (WASH_SALE_DAYS + 1, True)])
def test_wash_sale_window_boundary(age, ok):
    acct = account()
    acct.loss_sale_day["AAA"] = 100 - age
    assert decide([buy("AAA", 1)], acct, world(day=100)).ok is ok


def test_one_bad_order_rejects_the_whole_basket():
    d = decide([buy("AAA", 10), buy("SMOKE", 1)])
    assert not d.ok and d.approval is None


def test_partial_cure_is_allowed_but_adding_risk_is_not():
    acct = account(cash=500_000, AAA=5000)                      # 50% in a 10% name
    assert violations(acct, world())
    assert decide([sell("AAA", 100)], acct).ok                  # liquidity-limited partial cure
    assert not decide([sell("AAA", 100), buy("BBB", 10)], acct).ok


def test_frozen_breach_blocks_buys_but_permits_other_sells():
    ctx = world(halted={"AAA"})
    acct = account(cash=400_000, AAA=5000, BBB=1000)
    assert decide([sell("BBB", 500)], acct, ctx).ok
    assert "ISSUER_CAP" in decide([buy("CCC", 1)], acct, ctx).reasons


def test_gate_never_mutates_the_account():
    acct = account(AAA=10)
    before = acct.clone()
    decide([sell("AAA", 10)], acct)
    assert acct == before
