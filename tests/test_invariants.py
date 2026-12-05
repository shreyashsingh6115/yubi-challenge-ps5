"""End-to-end invariants on unseen random markets, stress workloads and hostile planners."""
import os
import subprocess
import sys
import time

import pytest
from conftest import ROOT
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from pms import auditor, market, orchestrator
from pms.bench import starve


def check(data, **kwargs):
    run = orchestrator.run(data, **kwargs)
    rep = auditor.audit(run.ledger.records, data)
    assert rep.active_breaches == []
    assert rep.eod_breaches == []
    assert rep.integrity_errors == []
    assert rep.account_days == len(data.mandates) * len(data.days)
    assert all(a.cash >= 0 and all(q > 0 for q in a.positions.values())
               for a in run.ledger.accounts.values())
    return run, rep


def test_full_challenge_scale_zero_breaches():
    """50 accounts, 504 days."""
    data = market.load(ROOT / "data" / "sample")
    assert (len(data.mandates), len(data.days)) == (50, 504)
    run, rep = check(data)
    assert rep.fills > 1000
    assert sum(rep.passive_detected.values()) > 0  # events really did put pressure on limits


@settings(max_examples=8, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(seed=st.integers(0, 10**9), stress=st.floats(0.5, 8.0), rogue=st.booleans())
def test_random_markets(seed, stress, rogue):
    check(market.generate(seed, n_clients=10, n_days=80, stress=stress), rogue=rogue, seed=seed)


@pytest.mark.parametrize("divisor", [20, 500, 100_000])
def test_liquidity_starvation(divisor):
    check(starve(market.generate(11, n_clients=20, n_days=80), divisor))


@pytest.mark.parametrize("clients,stocks", [(1, 8), (3, 120)])
def test_unusual_shapes(clients, stocks):
    check(market.generate(5, n_clients=clients, n_days=40, n_stocks=stocks))


def test_dataset_round_trip_preserves_the_run(tmp_path):
    data = market.generate(21, n_clients=5, n_days=60, stress=3)
    market.save(data, tmp_path)
    assert orchestrator.run(market.load(tmp_path)).ledger.head == orchestrator.run(data).ledger.head


def test_runs_are_bit_for_bit_deterministic_across_processes():
    code = ("from pms import market, orchestrator;"
            "print(orchestrator.run(market.generate(9, n_clients=6, n_days=60)).ledger.head)")
    heads = {subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True,
                            env=os.environ | {"PYTHONPATH": str(ROOT / "src"), "PYTHONHASHSEED": h}).stdout
             for h in ("1", "2", "3")}
    assert len(heads) == 1


def test_cli_end_to_end_within_budget(tmp_path):
    env = os.environ | {"PYTHONPATH": str(ROOT / "src")}
    start = time.time()
    run = lambda *a: subprocess.run([sys.executable, "-m", "pms", *a], cwd=ROOT, env=env,
                                    capture_output=True, text=True)
    first = run("run", "--out", str(tmp_path))
    assert first.returncode == 0, first.stdout + first.stderr
    assert time.time() - start < 180
    assert (tmp_path / "report.html").exists()
    assert run("verify", "--ledger", str(tmp_path / "ledger.jsonl")).returncode == 0
