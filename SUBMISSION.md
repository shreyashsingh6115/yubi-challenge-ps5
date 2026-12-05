# Problem 5 – Autonomous Portfolio Management System

Candidate Name: Shreyash Singh Raghuwanshi
Institution & Roll Identifier: VIT Bhopal University | 23BCE11081
GitHub Repository Link: https://github.com/shreyashsingh6115/yubi-challenge-ps5
Target Commit Hash: 

## 1. Problem Definition
Manage 50 distinct clients for two simulated years with zero compliance breaches or unsuitable trades while markets, ratings, restrictions and mandates change. Since prices drift overnight, I separate trade-caused breaches (must be zero), curable breaches at close (must be zero), drift excursions (cured) and unremediable excesses on halted or illiquid holdings (reported).

## 2. Solution Approach with Use Case
Use case: a wealth desk running discretionary mandates.
1. Load client limits and exclusions.
2. Validate daily prices and events.
3. Cure drifted accounts.
4. Rebalance every 21 days.
5. Gate each basket atomically.
6. Audit and review.

**Trade-offs:** deterministic agents over LLMs (replayable, less flexible); a hard gate over penalty optimisation (may forgo return); cures get liquidity first; ambiguous input is rejected, since guessing could drop a restriction.

## 3. User Interface Design
A self-contained HTML control room: breach counters first, then assets, adversarial results, refusal reasons, drift, and a sortable, filterable client table with account drill-down. The CLI returns PASS/FAIL and an exit code.

## 4. System Architecture & Technical Approach
**Formulation:** with position values vᵢ and NAV N, concentration, risk and cash limits are Σaᵢvᵢ ≤ bN, aᵢ ≥ 0; eligibility forces vᵢ = 0. The feasible set is down-closed and all-cash is feasible, so proportional scale-down yields a feasible target without a solver (halted positions consume budget first). A costless sale cannot worsen any limit; only commissions can.

**Pipeline:** market data → signals (EWMA volatility, skip-week momentum, stress scaling) → portfolio/remediation agents → pro-rata liquidity (largest remainder) → gate → ledger → auditor.

**Choices:** integer cents and cross-multiplied basis points (no float tolerance); per-account dictionaries, O(holdings) checks; O(instruments) online signals; HMAC-signed approvals; SHA-256 chain; standard library only.

## 5. Invariants, Concurrency & Edge Conditions
**Invariants:** a basket containing buys leaves zero violations; a sale that cures nothing adds no new breach; no shorting or leverage; only gate-signed approvals commit; no double fill; aggregate participation ≤10% of volume; deterministic replay (identical ledger hash on Python 3.11–3.13).

**Concurrency:** commits compare-and-swap an account version under a lock; of 32 racing approvals, one commits.

**75 tests:** hostile planner, forged and replayed approvals, rehashed ledgers, one-share boundaries, wash sales, corrupt ticks, halts, downgrades, starved liquidity, malformed data, 1,000-example gate-versus-auditor differential testing. The auditor shares no gate or rule code.

## 6. Empirical Benchmarks
Python 3.13, 2 vCPU Xeon 2.3 GHz. Synthetic regime-switching factor market; 61 instruments, 504 days, 2–30 bps costs, close-price fills, zero risk-free rate. 20 generated seeds per scenario; bootstrap 95% intervals.

| Scenario | Trade / close breaches | Unremediable (limit-days) | Sharpe |
|---|---|---|---|
| Normal | 0 / 0 | 207 | 0.47 [0.19, 0.76] |
| 4× stress | 0 / 0 | 1,934 | −0.42 [−0.64, −0.19] |
| Hostile planner (1.65M checks) | 0 / 0 | 113 | −0.11 [−0.24, 0.03] |
| Liquidity ÷100 | 0 / 0 | 48,256 | 0.42 [0.13, 0.72] |

Normal: annual return 4.28%, max drawdown 15.0%; gate p50 66 µs, p99 174 µs; 14.8k account-days/s; `make run` ≈7 s. **Ablation (one seed):** without remediation, 1,584 close breaches; hostile planner without gate or remediation, 277,508 trade breaches. Returns are synthetic, not evidence of alpha.

## 7. Trade-Offs & Scalability Limits
Projection is fast, not return-optimal; headroom idles capital; full recomputation is easier to verify than incremental aggregates; the in-memory ledger lacks durability. An unconfirmed jump lags one day, and two consistent bad prints would be accepted.

**10× clients:** 22.3 s run plus 19.1 s audit; zero breaches, but 10,788 unremediable excesses because more money competes for unchanged volume. Profiling: rule evaluation ≈57% of runtime. **Remedy:** incremental exposure aggregates, client-sharded planning and audit, one central liquidity allocator, multi-day execution, durable write-ahead ledger. **10× instruments:** 2.8 s, gate p99 414 µs.

## 8. AI Assistance Audit Log
**Tool:** Claude (Anthropic) agentic coding assistant: design, code, tests, adversarial probing and this draft.

**AI-generated flaws, each fixed and regression-tested:**
1. One fund share from the same issuer widened the single-company cap. Gate and "independent" auditor shared the mistake. Fix: separate single-name and combined caps.
2. The auditor passed empty or truncated ledgers. Fix: require every day closed; reconcile events, prices and costs with source data.
3. A fast trend never satisfied price confirmation, freezing a stale mark and hiding real breaches. Fix: confirm against the previous print within the move band.
4. Two remediation passes could mint one order ID; the ledger refused and the run aborted. Fuzzing found it; fix: unique pass-and-rung tags.
