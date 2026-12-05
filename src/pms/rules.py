"""Compliance rules used by the pre-trade gate. Pure functions, integer arithmetic only."""
from __future__ import annotations

from .domain import BPS, EQUITY, Account, DayContext, Instrument, Mandate, Violation


def ineligibility(ins: Instrument, m: Mandate, restricted: frozenset[str]) -> str | None:
    """Reason the client may not hold this instrument at all, or None."""
    if ins.iid in restricted:
        return "FIRM_RESTRICTED"
    if ins.sector in m.excluded_sectors:
        return "CLIENT_EXCLUSION"
    if ins.risk_rating > m.max_risk_rating:
        return "RISK_SUITABILITY"
    if ins.accredited_only and not m.accredited:
        return "ACCREDITATION"
    if ins.min_horizon > m.horizon:
        return "HORIZON"
    return None


def violations(acct: Account, ctx: DayContext) -> list[Violation]:
    """All portfolio-level breaches of `acct` at today's marks. Empty list means compliant."""
    m = ctx.mandates[acct.cid]
    out: list[Violation] = []
    if acct.cash < 0:
        out.append(Violation("NO_LEVERAGE", "*", -acct.cash, tuple(acct.positions)))
    for iid, qty in acct.positions.items():
        if qty < 0:
            out.append(Violation("NO_SHORT", iid, -qty * ctx.marks[iid], (iid,)))
    nav = acct.nav(ctx.marks)
    if nav <= 0:
        if acct.positions:
            out.append(Violation("NON_POSITIVE_NAV", "*", 1 - nav, tuple(acct.positions)))
        return out

    issuer: dict[str, int] = {}
    sector: dict[str, int] = {}
    members: dict[tuple[str, str], list[str]] = {}
    single: dict[str, int] = {}
    pooled: set[str] = set()
    equity = risk = 0
    held = [(i, q) for i, q in acct.positions.items() if q > 0]
    for iid, qty in held:
        ins = ctx.instruments[iid]
        value = qty * ctx.marks[iid]
        why = ineligibility(ins, m, ctx.restricted)
        if why:
            out.append(Violation(why, iid, value, (iid,)))
        issuer[ins.issuer] = issuer.get(ins.issuer, 0) + value
        members.setdefault(("I", ins.issuer), []).append(iid)
        if ins.diversified:
            pooled.add(ins.issuer)
        else:
            single[ins.issuer] = single.get(ins.issuer, 0) + value
            members.setdefault(("N", ins.issuer), []).append(iid)
            sector[ins.sector] = sector.get(ins.sector, 0) + value
            members.setdefault(("S", ins.sector), []).append(iid)
        if ins.asset_class == EQUITY:
            equity += value
        risk += value * ins.risk_rating

    # Comparisons are cross-multiplied so no rounding can hide a one-cent breach.
    # Single-name lines obey the tight cap. Adding a fund or sovereign line of the same issuer
    # never loosens it; the combined exposure must additionally fit the diversified cap.
    for name, value in single.items():
        if value * BPS > m.issuer_cap * nav:
            out.append(Violation("ISSUER_CAP", name, value - m.issuer_cap * nav // BPS,
                                 tuple(members["N", name])))
    for name in pooled:
        value = issuer[name]
        if value * BPS > m.diversified_cap * nav:
            out.append(Violation("ISSUER_TOTAL_CAP", name, value - m.diversified_cap * nav // BPS,
                                 tuple(members["I", name])))
    for name, value in sector.items():
        if value * BPS > m.sector_cap * nav:
            out.append(Violation("SECTOR_CAP", name, value - m.sector_cap * nav // BPS,
                                 tuple(members["S", name])))
    if equity * BPS > m.equity_cap * nav:
        eq = tuple(i for i, _ in held if ctx.instruments[i].asset_class == EQUITY)
        out.append(Violation("EQUITY_CAP", "*", equity - m.equity_cap * nav // BPS, eq))
    everything = tuple(i for i, _ in held)
    if risk * 100 > m.risk_budget * nav:
        out.append(Violation("RISK_BUDGET", "*", (risk * 100 - m.risk_budget * nav) // 100 + 1, everything))
    if acct.cash * BPS < m.cash_floor * nav:
        out.append(Violation("CASH_FLOOR", "*", m.cash_floor * nav // BPS - acct.cash + 1, everything))
    return out
