"""Turns a run plus its independent audit into the JSON consumed by the CLI and dashboard."""
from __future__ import annotations

import statistics
from collections import Counter

from .auditor import AuditReport
from .market import Dataset
from .metrics import percentile, performance
from .orchestrator import RunResult


def summarise(data: Dataset, run: RunResult, audit: AuditReport) -> dict:
    mandates, instruments, marks = dict(data.mandates), dict(data.instruments), {}
    traded: Counter = Counter()
    costs: Counter = Counter()
    for record in run.ledger.records:
        body = record["body"]
        if body["t"] == "day":
            marks = body["marks"]
            for iid, rating in body["ratings"].items():
                instruments[iid] = type(instruments[iid])(**(vars(instruments[iid]) | {"risk_rating": rating}))
            for cid, changes in body["amendments"].items():
                mandates[cid] = type(mandates[cid])(**(vars(mandates[cid]) | changes))
        elif body["t"] == "basket":
            for _, _, _, qty, price, cost in body["fills"]:
                traded[body["cid"]] += qty * price
                costs[body["cid"]] += cost
    years = len(data.days) / 252
    accounts = []
    for cid, series in run.nav.items():
        m, acct, nav = mandates[cid], run.ledger.accounts[cid], series[-1]
        values = {i: q * marks[i] for i, q in acct.positions.items()}
        equity = sum(v for i, v in values.items() if instruments[i].asset_class == "EQUITY")
        risk = sum(v * instruments[i].risk_rating for i, v in values.items())
        accounts.append({
            "cid": cid, "profile": m.profile, "initial": m.initial_cash, "nav": nav,
            **performance(series, m.initial_cash),
            "turnover": traded[cid] / statistics.fmean(series) / years, "costs": costs[cid],
            "equity": equity / nav, "equity_cap": m.equity_cap / 10_000,
            "cash": acct.cash / nav, "cash_floor": m.cash_floor / 10_000,
            "risk": risk / nav, "risk_budget": m.risk_budget / 100,
            "excluded": sorted(m.excluded_sectors),
            "holdings": sorted(([i, v / nav] for i, v in values.items()), key=lambda x: -x[1]),
        })
    latency = [n / 1000 for n in run.gate.latency_ns]
    return {
        "clients": len(accounts), "days": len(data.days), "instruments": len(data.instruments),
        "baskets": audit.baskets, "fills": audit.fills, "account_days": audit.account_days,
        "active_breaches": len(audit.active_breaches), "eod_breaches": len(audit.eod_breaches),
        "integrity_errors": len(audit.integrity_errors), "unremediable": audit.unremediable,
        "passive_detected": dict(audit.passive_detected),
        "refusals": dict(run.gate.rejections), "gate_checks": run.gate.checks,
        "orchestration": dict(run.stats), "quarantined_ticks": run.quarantined,
        "gate_latency_us": {f"p{int(q * 100)}": percentile(latency, q) for q in (0.5, 0.95, 0.99)},
        "run_seconds": run.seconds, "ledger_head": run.ledger.head,
        "aum": [sum(s[t] for s in run.nav.values()) for t in range(len(data.days))],
        "accounts": accounts,
    }
