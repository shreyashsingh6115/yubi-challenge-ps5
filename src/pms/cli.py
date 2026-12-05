"""Command line entry point: run, verify, generate, bench."""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from . import auditor, market, orchestrator, report, summary


def _simulate(data, rogue: bool, seed: int):
    result = orchestrator.run(data, rogue=rogue, seed=seed)
    audit = auditor.audit(result.ledger.records, data)
    return result, audit, summary.summarise(data, result, audit)


def cmd_run(args) -> int:
    started = time.perf_counter()
    data = market.load(args.data) if args.seed is None else market.generate(args.seed)
    args.out.mkdir(parents=True, exist_ok=True)
    print(f"{len(data.mandates)} clients, {len(data.instruments)} instruments, {len(data.days)} trading days")
    summaries, clean = {}, True
    for name, rogue in (("main", False), ("rogue", True)):
        result, audit, s = _simulate(data, rogue, args.seed or 0)
        summaries[name] = s
        clean &= audit.clean
        label = "Strategy run" if not rogue else "Adversarial run (hostile planner)"
        print(f"\n{label}")
        print(f"  gate checks {s['gate_checks']:>7}   committed baskets {s['baskets']:>6}   fills {s['fills']:>6}")
        print(f"  trade-caused breaches {s['active_breaches']}   curable breaches at close {s['eod_breaches']}"
              f"   integrity errors {s['integrity_errors']}   unremediable {s['unremediable']}")
        print(f"  drift excursions detected and handled: {sum(s['passive_detected'].values())}")
        if not rogue:
            mean = lambda k: sum(a[k] for a in s["accounts"]) / len(s["accounts"])
            print(f"  mean annual return {mean('annual_return'):.2%}   Sharpe {mean('sharpe'):.2f}"
                  f"   max drawdown {mean('max_drawdown'):.2%}   (synthetic data)")
        for line in (audit.active_breaches + audit.eod_breaches + audit.integrity_errors)[:10]:
            print("  !", line)
        stem = "ledger" if not rogue else "ledger_rogue"
        with (args.out / f"{stem}.jsonl").open("w") as fh:
            fh.writelines(json.dumps(r, separators=(",", ":")) + "\n" for r in result.ledger.records)
    (args.out / "summary.json").write_text(json.dumps(summaries, indent=1))
    (args.out / "report.html").write_text(report.render(summaries["main"], summaries["rogue"]))
    print(f"\nDashboard: {args.out / 'report.html'}   elapsed {time.perf_counter() - started:.1f}s")
    print("VERDICT:", "PASS - independent audit found no breaches" if clean else "FAIL")
    return 0 if clean else 1


def cmd_verify(args) -> int:
    data = market.load(args.data)
    records = [json.loads(line) for line in args.ledger.read_text().splitlines()]
    rep = auditor.audit(records, data)
    print(f"records {len(records)}  fills {rep.fills}  active {len(rep.active_breaches)}  "
          f"close {len(rep.eod_breaches)}  integrity {len(rep.integrity_errors)}")
    for line in (rep.active_breaches + rep.eod_breaches + rep.integrity_errors)[:20]:
        print("  !", line)
    print("VERDICT:", "PASS" if rep.clean else "FAIL")
    return 0 if rep.clean else 1


def cmd_generate(args) -> int:
    market.save(market.generate(args.seed, args.clients, args.days, args.stocks, args.stress), args.out)
    print(f"wrote dataset to {args.out}")
    return 0


def cmd_bench(args) -> int:
    from . import bench
    return bench.main(args.seeds, args.out)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="pms", description=__doc__)
    sub = p.add_subparsers(required=True)
    r = sub.add_parser("run", help="simulate, audit and render the dashboard")
    r.add_argument("--data", type=Path, default=Path("data/sample"))
    r.add_argument("--seed", type=int, help="ignore --data and generate a fresh unseen market")
    r.add_argument("--out", type=Path, default=Path("output"))
    r.set_defaults(fn=cmd_run)
    v = sub.add_parser("verify", help="re-audit a saved ledger")
    v.add_argument("--data", type=Path, default=Path("data/sample"))
    v.add_argument("--ledger", type=Path, default=Path("output/ledger.jsonl"))
    v.set_defaults(fn=cmd_verify)
    g = sub.add_parser("generate", help="write a new dataset")
    g.add_argument("--seed", type=int, required=True)
    g.add_argument("--out", type=Path, required=True)
    g.add_argument("--clients", type=int, default=50)
    g.add_argument("--days", type=int, default=market.TRADING_DAYS)
    g.add_argument("--stocks", type=int, default=40)
    g.add_argument("--stress", type=float, default=1.0)
    g.set_defaults(fn=cmd_generate)
    b = sub.add_parser("bench", help="multi-seed statistics, ablations and scaling")
    b.add_argument("--seeds", type=int, default=20)
    b.add_argument("--out", type=Path, default=Path("output"))
    b.set_defaults(fn=cmd_bench)
    args = p.parse_args(argv)
    try:
        return args.fn(args)
    except (market.DatasetError, FileNotFoundError, json.JSONDecodeError) as error:
        print(f"input error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
