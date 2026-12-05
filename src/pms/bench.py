"""Reproducible evaluation: out-of-sample seeds, stress, liquidity starvation, ablation, scaling."""
from __future__ import annotations

import json
import os
import platform
import statistics
import time
from dataclasses import replace
from pathlib import Path

from . import ablation, auditor, market, orchestrator
from .metrics import bootstrap_ci, percentile, performance


def one(data, rogue=False, seed=0) -> dict:
    run = orchestrator.run(data, rogue=rogue, seed=seed)
    t0 = time.perf_counter()
    rep = auditor.audit(run.ledger.records, data)
    audit_s = time.perf_counter() - t0
    perf = [performance(run.nav[c], data.mandates[c].initial_cash) for c in run.nav]
    lat = [n / 1000 for n in run.gate.latency_ns]
    return {
        "active": len(rep.active_breaches), "eod": len(rep.eod_breaches),
        "integrity": len(rep.integrity_errors), "unremediable": rep.unremediable,
        "fills": rep.fills, "checks": run.gate.checks, "seconds": run.seconds, "audit_seconds": audit_s,
        "account_days_per_s": rep.account_days / run.seconds,
        "p50": percentile(lat, 0.5), "p99": percentile(lat, 0.99),
        **{k: statistics.fmean(p[k] for p in perf) for k in ("annual_return", "sharpe", "max_drawdown")},
    }


def starve(data, divisor: int):
    data.instruments = {k: replace(v, adv=max(10, v.adv // divisor)) for k, v in data.instruments.items()}
    return data


def main(seeds: int, out: Path) -> int:
    result: dict = {"environment": {"python": platform.python_version(), "machine": platform.machine(),
                                    "cpus": os.cpu_count(), "system": platform.system()}}
    unseen = range(1000, 1000 + seeds)
    print(f"environment {result['environment']}")
    for name, build, rogue in (
        ("out_of_sample", lambda s: market.generate(s), False),
        ("stress_x4", lambda s: market.generate(s, stress=4.0), False),
        ("rogue", lambda s: market.generate(s, stress=2.0), True),
        ("liquidity_div100", lambda s: starve(market.generate(s), 100), False),
    ):
        rows = [one(build(s), rogue, s) for s in unseen]
        agg = {k: sum(r[k] for r in rows) for k in ("active", "eod", "integrity", "unremediable", "fills", "checks")}
        for k in ("seconds", "audit_seconds", "account_days_per_s", "p50", "p99",
                  "annual_return", "sharpe", "max_drawdown"):
            values = [r[k] for r in rows]
            agg[k] = statistics.fmean(values)
            agg[k + "_ci95"] = bootstrap_ci(values)
        result[name] = agg
        print(f"{name:>17}: active {agg['active']} close {agg['eod']} integrity {agg['integrity']} "
              f"unremediable {agg['unremediable']} fills {agg['fills']} checks {agg['checks']}\n"
              f"{'':>19}sharpe {agg['sharpe']:.2f} {tuple(round(x, 2) for x in agg['sharpe_ci95'])} "
              f"return {agg['annual_return']:.2%} maxDD {agg['max_drawdown']:.2%} run {agg['seconds']:.2f}s "
              f"audit {agg['audit_seconds']:.2f}s gate p50 {agg['p50']:.0f}us p99 {agg['p99']:.0f}us "
              f"{agg['account_days_per_s']:.0f} account-days/s")
    result["ablation"] = {
        "no_cure": ablation.breaches(market.generate(1000), cure=False),
        "rogue_without_gate": ablation.breaches(market.generate(1000), rogue=True, cure=False,
                                                gate=ablation.PermissiveGate()),
    }
    print("ablation", result["ablation"])
    result["scaling"] = {}
    for name, kwargs in (("base", {}), ("clients_x10", {"n_clients": 500}), ("instruments_x10", {"n_stocks": 400})):
        r = one(market.generate(1000, **kwargs))
        result["scaling"][name] = r
        print(f"scaling {name:>15}: run {r['seconds']:.1f}s audit {r['audit_seconds']:.1f}s "
              f"p99 {r['p99']:.0f}us active {r['active']} close {r['eod']}")
    out.mkdir(parents=True, exist_ok=True)
    (out / "benchmarks.json").write_text(json.dumps(result, indent=1))
    bad = sum(result[n][k] for n in ("out_of_sample", "stress_x4", "rogue", "liquidity_div100")
              for k in ("active", "eod", "integrity"))
    return 1 if bad else 0
