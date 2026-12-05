"""Tiny hand-checkable world: one client, NAV 1,000,000 cents, every price 100 cents."""
from dataclasses import replace

from pms.domain import ALT, EQUITY, GOVT, Account, DayContext, Instrument, Mandate, Order

NAV = 1_000_000


def instrument(iid, issuer=None, sector="TECH", cls=EQUITY, rating=4, diversified=False,
               accredited=False, horizon=0, adv=10**9, cost=0):
    return Instrument(iid, issuer or iid, sector, cls, rating, diversified, accredited, horizon, adv, cost)


def mandate(**changes):
    base = Mandate("C0", "TEST", NAV, 5, False, 5, frozenset({"TOBACCO"}), 1000, 5000, 2000,
                   6000, 400, 500)
    return replace(base, **changes)


def world(cost=0, m=None, restricted=(), halted=(), day=0):
    items = [
        instrument("AAA", cost=cost), instrument("BBB", sector="BANKS", cost=cost),
        instrument("CCC", sector="PHARMA", cost=cost), instrument("TECH2", cost=cost),
        instrument("TECH3", cost=cost), instrument("SMOKE", sector="TOBACCO"),
        instrument("HOT", sector="ENERGY", rating=6), instrument("PRIV", sector="X", cls=ALT, accredited=True),
        instrument("LOCK", sector="Y", horizon=7),
        instrument("GOV", sector="SOVEREIGN", cls=GOVT, rating=1, diversified=True, cost=cost),
    ]
    ins = {i.iid: i for i in items}
    return DayContext(day, {i: 100 for i in ins}, frozenset(set(ins) - set(halted)),
                      frozenset(restricted), ins, {"C0": m or mandate()})


def account(cash=NAV, **positions):
    return Account("C0", cash, dict(positions), {i: 100 for i in positions})


def buy(iid, qty, oid=None):
    return Order(oid or f"{iid}-B-{qty}", iid, "BUY", qty)


def sell(iid, qty, oid=None):
    return Order(oid or f"{iid}-S-{qty}", iid, "SELL", qty)
