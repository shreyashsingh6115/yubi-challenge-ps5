# Autonomous Multi-Agent Portfolio Management (Problem Statement 5)

Manages 50 distinct client accounts over a simulated two-year (504 trading day) horizon. Every state
change passes through an exact-arithmetic compliance gate, and an independently written auditor
re-verifies the whole history from a hash-chained ledger.

## Run it (one command)

```bash
make run
```

Needs only Python 3.11+ (no packages to install). Takes under 15 seconds on 2 vCPUs, prints the
audit verdict, exits non-zero on any breach, and writes `output/report.html` (open in a browser).

Container alternative:

```bash
docker build -t yubi-pms . && docker run --rm yubi-pms
docker build --target test .        # run the test suite in the container
```

| Command | Purpose |
|---|---|
| `make test` | 75 tests (hash-locked pytest and Hypothesis in `.venv`) |
| `make fresh SEED=123` | Run on a freshly generated, unseen market |
| `make verify` | Re-audit the saved ledger from disk |
| `make bench` | 20-seed statistics, stress, ablation, 10x scaling (about 7 minutes) |
| `python3 -m pms run --data DIR` | Run your own dataset (with `PYTHONPATH=src`) |

## Execution flow

```mermaid
flowchart LR
  F[Price and event feed] --> MD[Market data agent<br/>quarantine, halts]
  MD --> RM[Remediation agent<br/>cure drift first]
  MD --> PA[Signal + portfolio agents<br/>plan per mandate]
  RM --> LQ[Execution agent<br/>pro-rata liquidity]
  PA --> LQ
  LQ --> G{Compliance gate<br/>atomic basket check}
  G -- signed approval --> L[(Hash-chained ledger)]
  G -- refused --> LQ
  L --> A[Independent auditor]
  A --> R[Verdict + dashboard]
```

Each day: ingest and validate prices, cure breaches (they get first claim on liquidity), plan
rebalances (each account every 21 days, staggered), share liquidity, gate and commit, cure again,
then update signals and close the books.

Agents are deterministic Python components with narrow responsibilities. They only *propose*; none
can alter an account. No LLM sits in the decision path.

## Compliance rules

| Rule | Meaning |
|---|---|
| `RISK_SUITABILITY` | Instrument risk rating within the client's maximum (re-ratings apply immediately) |
| `CLIENT_EXCLUSION`, `FIRM_RESTRICTED` | Client sector exclusions; time-varying firm restricted list |
| `ACCREDITATION`, `HORIZON` | Accredited-only products; minimum investment horizon |
| `ISSUER_CAP`, `ISSUER_TOTAL_CAP` | Single-name lines of one issuer; that issuer including its funds or sovereign lines |
| `SECTOR_CAP`, `EQUITY_CAP` | Concentration limits |
| `RISK_BUDGET`, `CASH_FLOOR` | NAV-weighted risk rating ceiling; minimum cash |
| `NO_SHORT`, `NO_LEVERAGE` | Long only, never negative cash |
| `WASH_SALE`, `SAME_DAY_ROUND_TRIP`, `NOT_TRADABLE` | Trade conduct |
| Liquidity | All accounts together use at most 10% of daily volume per instrument and side |

A basket with any buy must leave the account fully compliant. A sell-only basket may be a partial
cure. Selling at zero cost cannot worsen a limit, so anything new after a sale is a commission
effect: tolerated only when the sale is curing an existing breach (then handled by the next cure
pass), refused otherwise.

## What "zero breaches" means here

- **Trade-caused breach:** a trade creates or permits a violation. Must be zero.
- **Curable breach at close:** a violation left open although a contributing holding could still be
  sold. Must be zero.
- **Drift excursion:** prices, re-ratings or mandate changes push a portfolio out of limits overnight.
  No system can prevent this; it is detected at the next close and cured.
- **Unremediable excess:** every contributing holding is halted or out of liquidity. It is counted
  and reported, never hidden, and the account may not buy until it clears.

## Layout

```
src/pms/
  domain.py       value types (integer cents, basis points)
  rules.py        portfolio limits
  gate.py         pre-trade gate, HMAC-signed approvals
  ledger.py       single-writer, version-checked, hash-chained
  auditor.py      independent re-verification (imports neither rules nor gate)
  agents/         market data, signal, portfolio, remediation, execution, chaos
  orchestrator.py daily control loop
  market.py       scenario generator and dataset load/save
  metrics.py summary.py report.py bench.py ablation.py cli.py
tests/            unit, boundary, property-based, concurrency, end-to-end
data/sample/      50 clients, 61 instruments, 60 warm-up + 504 days
```

## Bringing your own data

A dataset folder holds `instruments.json`, `clients.json`, `prices.csv` (integer cents; negative
`day` rows are warm-up) and `events.json` (halts, restrictions, re-ratings, mandate amendments).
`python3 -m pms generate --seed 5 --out mydata --clients 80 --stress 3` writes an example.
Blank or corrupt prices are quarantined. Structurally unsafe input (unknown ids in events,
duplicate clients, wrong types, unordered days) is rejected with an `input error` and exit code 2,
because guessing could silently drop a restriction. A one-day move above 35% is traded only after
the next print confirms it.

## Reproducibility

The runtime uses the standard library only. Test dependencies are pinned with hashes in
`requirements-dev.lock`. The Docker base image is pinned by version and digest. The same dataset
produces the same ledger head hash across processes (tested).
