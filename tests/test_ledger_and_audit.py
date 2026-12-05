"""Atomicity, idempotency, concurrency and tamper evidence."""
import copy
import threading
from dataclasses import replace

import pytest
from helpers import account, buy, world

from pms import ablation, auditor, market, orchestrator
from pms.gate import ComplianceGate
from pms.ledger import Ledger, LedgerError


def setup():
    gate = ComplianceGate()
    acct = account()
    return gate, acct, Ledger(gate, {"C0": acct}), world()


def test_double_fill_is_impossible():
    gate, acct, ledger, ctx = setup()
    approval = gate.evaluate(acct, [buy("AAA", 10)], ctx).approval
    ledger.commit(approval, "t")
    with pytest.raises(LedgerError):
        ledger.commit(approval, "t")
    assert acct.positions["AAA"] == 10


def test_forged_or_edited_approval_is_refused():
    gate, acct, ledger, ctx = setup()
    approval = gate.evaluate(acct, [buy("AAA", 10)], ctx).approval
    bigger = replace(approval, fills=(replace(approval.fills[0], qty=9000),))
    with pytest.raises(LedgerError, match="signature"):
        ledger.commit(bigger, "t")
    foreign = ComplianceGate().evaluate(acct, [buy("AAA", 10)], ctx).approval
    with pytest.raises(LedgerError, match="signature"):
        ledger.commit(foreign, "t")


def test_approval_expires_when_prices_roll():
    gate, acct, ledger, ctx = setup()
    approval = gate.evaluate(acct, [buy("AAA", 10)], ctx).approval
    ledger.new_day({"t": "noop"})
    with pytest.raises(LedgerError, match="stale"):
        ledger.commit(approval, "t")


def test_racing_commits_only_one_wins():
    """32 individually legal 10% baskets approved against one snapshot; together they would be 320%."""
    gate, acct, ledger, ctx = setup()
    approvals = [gate.evaluate(acct, [buy("AAA", 1000, f"o{n}")], ctx).approval for n in range(32)]
    barrier, wins = threading.Barrier(32), []

    def go(a):
        barrier.wait()
        try:
            ledger.commit(a, "t")
            wins.append(a)
        except LedgerError:
            pass

    threads = [threading.Thread(target=go, args=(a,)) for a in approvals]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(wins) == 1 and acct.positions["AAA"] == 1000


@pytest.fixture(scope="module")
def small_run():
    data = market.generate(7, n_clients=8, n_days=60)
    return data, orchestrator.run(data)


def test_auditor_detects_tampering(small_run):
    data, run = small_run
    records = copy.deepcopy(run.ledger.records)
    basket = next(r for r in records if r["body"]["t"] == "basket")
    basket["body"]["fills"][0][3] += 1
    report = auditor.audit(records, data)
    assert any("hash chain" in e for e in report.integrity_errors)


def test_auditor_detects_duplicated_fill(small_run):
    data, run = small_run
    records = list(run.ledger.records)
    at = next(i for i, r in enumerate(records) if r["body"]["t"] == "basket")
    records.insert(at + 1, records[at])
    report = auditor.audit(records, data)
    assert any("double fill" in e for e in report.integrity_errors)


def test_auditor_is_not_vacuous():
    """Remove the safety layers and the same auditor must find breaches."""
    data = market.generate(3, n_clients=8, n_days=60)
    naive = ablation.breaches(data, rogue=True, cure=False, gate=ablation.PermissiveGate())
    assert naive["active"] > 0 and naive["end_of_day"] > 0
    assert ablation.breaches(data, cure=False)["end_of_day"] > 0  # drift alone causes breaches


def test_auditor_shares_no_code_with_the_gate():
    source = open(auditor.__file__).read()
    assert "from .rules" not in source and "from .gate" not in source
