"""Regression tests for defects found while attacking the system."""
import copy
import json
from dataclasses import replace

import pytest
from helpers import NAV, account, buy, instrument, sell, world

from pms import auditor, market, orchestrator, summary
from pms.agents.market_data import MarketDataAgent
from pms.gate import ComplianceGate
from pms.ledger import GENESIS, chain_hash
from pms.rules import violations


def with_fund_of_aaa():
    ctx = world()
    ctx.instruments["FUND"] = instrument("FUND", issuer="AAA", sector="DIVERSIFIED", diversified=True)
    ctx.marks["FUND"] = 100
    return replace(ctx, tradable=ctx.tradable | {"FUND"})


def test_one_fund_share_cannot_loosen_the_single_name_cap():
    ctx = with_fund_of_aaa()
    decision = ComplianceGate().evaluate(account(), [buy("AAA", 1500), buy("FUND", 1)], ctx)
    assert "ISSUER_CAP" in decision.reasons
    held = account(cash=NAV - 150_100, AAA=1500, FUND=1)
    found = auditor._breaches(ctx.mandates["C0"], held.cash, held.positions, ctx.marks, ctx.instruments, set())
    assert ("ISSUER_CAP", "AAA") in found


def test_combined_issuer_exposure_is_capped():
    ctx = with_fund_of_aaa()
    over = ComplianceGate().evaluate(account(), [buy("AAA", 1000), buy("FUND", 4001)], ctx)
    assert "ISSUER_TOTAL_CAP" in over.reasons


def test_commission_cannot_block_a_mandatory_divestment():
    """Selling a restricted name shrinks NAV and tips a halted holding over its cap by cents."""
    ctx = world(cost=500, halted={"BBB"}, restricted={"AAA"})
    acct = account(cash=NAV - 200_000, AAA=1000, BBB=1000)
    assert ComplianceGate().evaluate(acct, [sell("AAA", 1000)], ctx).ok


def test_commission_side_effect_is_refused_when_nothing_is_being_cured():
    ctx = world(cost=500, halted={"BBB"})
    acct = account(cash=NAV - 200_000, AAA=1000, BBB=1000)
    assert violations(acct, ctx) == []
    assert "ISSUER_CAP" in ComplianceGate().evaluate(acct, [sell("AAA", 1000)], ctx).reasons


def test_fast_trend_is_confirmed_instead_of_freezing_the_mark():
    feed = MarketDataAgent()
    feed.ingest({"A": 1000}, set())
    price = 1400.0
    assert "A" not in feed.ingest({"A": round(price)}, set())
    assert "A" in feed.ingest({"A": round(price * 1.2)}, set())


@pytest.fixture(scope="module")
def run():
    data = market.generate(3, n_clients=8, n_days=40)
    return data, orchestrator.run(data).ledger.records


def forge(records, edit):
    """Tamper, then recompute every hash so only semantic checks can catch it."""
    bodies = edit(copy.deepcopy([r["body"] for r in records]))
    head, out = GENESIS, []
    for body in bodies:
        head = chain_hash(head, body)
        out.append({"body": body, "hash": head})
    return out


def zero_costs(bodies):
    refund = {}
    for b in bodies:
        if b["t"] == "basket":
            for f in b["fills"]:
                refund[b["cid"]] = refund.get(b["cid"], 0) + f[5]
                f[5] = 0
        elif b["t"] == "eod":
            b["nav"] = {c: v + refund.get(c, 0) for c, v in b["nav"].items()}
    return bodies


def soften_events(bodies):
    for b in bodies:
        if b["t"] == "day":
            b["ratings"] = {"EQ000": 1}
    return bodies


@pytest.mark.parametrize("edit", [
    lambda b: [], lambda b: b[:3], lambda b: [x for x in b if x["t"] != "eod"], zero_costs, soften_events,
], ids=["empty", "truncated", "no-closes", "zero-costs", "softened-events"])
def test_auditor_rejects_rehashed_forgeries(run, edit):
    data, records = run
    assert auditor.audit(records, data).clean
    assert not auditor.audit(forge(records, edit), data).clean


def test_no_gate_activity_does_not_crash_the_summary():
    data = market.generate(5, n_clients=3, n_days=10)
    data.instruments = {k: replace(v, adv=9) for k, v in data.instruments.items()}
    result = orchestrator.run(data)
    assert summary.summarise(data, result, auditor.audit(result.ledger.records, data))["fills"] == 0


def edit_json(folder, name, fn):
    value = json.loads((folder / name).read_text())
    fn(value)
    (folder / name).write_text(json.dumps(value))


def edit_prices(folder, fn):
    lines = (folder / "prices.csv").read_text().splitlines()
    (folder / "prices.csv").write_text("\n".join(fn(lines)) + "\n")


@pytest.fixture
def folder(tmp_path):
    market.save(market.generate(5, n_clients=4, n_days=15), tmp_path)
    return tmp_path


@pytest.mark.parametrize("damage", [
    lambda d: edit_json(d, "clients.json", lambda c: c[0].update(initial_cash=0)),
    lambda d: edit_json(d, "clients.json", lambda c: c.append(dict(c[0], max_risk_rating=1))),
    lambda d: edit_json(d, "events.json", lambda e: e.update({"0": {"restricted": ["eq000"]}})),
    lambda d: edit_json(d, "events.json", lambda e: e.update({"3": {"ratings": {"ZZZ": 3}}})),
    lambda d: edit_json(d, "events.json", lambda e: e.update({"3": {"ratings": {"EQ000": "7"}}})),
    lambda d: edit_prices(d, lambda x: x[:1] + x[1:][::-1]),
    lambda d: edit_prices(d, lambda x: x[:61]),
], ids=["zero-cash", "duplicate-client", "restriction-typo", "unknown-rating", "string-rating",
        "reversed-days", "no-trading-days"])
def test_unsafe_datasets_are_rejected_loudly(folder, damage):
    damage(folder)
    with pytest.raises(market.DatasetError):
        market.load(folder)


def test_spreadsheet_exports_load(folder):
    """Byte-order mark and integral decimals."""
    edit_prices(folder, lambda x: x[:1] + [r.split(",")[0] + "," + ",".join(
        c + ".0" if c else c for c in r.split(",")[1:]) for r in x[1:]])
    text = (folder / "prices.csv").read_text()
    (folder / "prices.csv").write_text(text, encoding="utf-8-sig")
    assert market.load(folder).days[0].prices["EQ000"] > 0


def test_exclusion_amendment_forces_divestment(folder):
    edit_json(folder, "events.json", lambda e: e.update(
        {"5": {"amendments": {"C000": {"excluded_sectors": ["TECH", "SOVEREIGN"]}}}}))
    data = market.load(folder)
    result = orchestrator.run(data)
    assert auditor.audit(result.ledger.records, data).clean
    held = result.ledger.accounts["C000"].positions
    assert not any(data.instruments[i].sector in ("TECH", "SOVEREIGN") for i in held)


def test_two_remediation_passes_never_reuse_an_order_id():
    """Found by random fuzzing: high costs and scarce liquidity made both passes mint the same id,
    and the ledger (correctly) refused the second fill, aborting the run."""
    import random
    rng = random.Random(52)
    data = market.generate(52, n_days=120, n_clients=rng.choice((10, 40, 80)),
                           n_stocks=rng.choice((10, 20, 40)), stress=rng.choice((2, 4, 8)))
    cost, divisor, fraction = rng.choice((50, 200, 500, 1000)), rng.choice((30, 100, 500, 2000)), rng.choice((0.2, 0.5, 0.8))
    data.instruments = {k: replace(v, cost_bps=cost, adv=max(10, v.adv // divisor) if rng.random() < fraction
                                   else v.adv * 10) for k, v in data.instruments.items()}
    result = orchestrator.run(data)
    assert auditor.audit(result.ledger.records, data).clean
