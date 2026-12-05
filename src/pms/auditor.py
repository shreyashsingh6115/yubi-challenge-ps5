"""Independent post-trade auditor.

Deliberately imports nothing from rules.py or gate.py: it rebuilds every account from the ledger
log and re-derives each limit with its own code (unbounded integer cross-multiplication), so a bug
in the gate cannot hide itself.
"""
from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace

from .domain import ADV_PARTICIPATION_BPS, WASH_SALE_DAYS, Mandate
from .market import Dataset

MAX_UNCONFIRMED_MOVE = 0.35  # published market-data rule, restated here on purpose


@dataclass
class AuditReport:
    baskets: int = 0
    fills: int = 0
    account_days: int = 0
    active_breaches: list[str] = field(default_factory=list)    # caused or permitted by a trade
    eod_breaches: list[str] = field(default_factory=list)       # curable but left open at close
    integrity_errors: list[str] = field(default_factory=list)   # tamper, double fill, cash drift
    unremediable: int = 0          # account-day limit excesses with no sellable contributor
    cost_side_effects: int = 0     # new excesses caused purely by the commission on a cure
    passive_detected: Counter = field(default_factory=Counter)  # market/mandate drift seen at open

    @property
    def clean(self) -> bool:
        return not (self.active_breaches or self.eod_breaches or self.integrity_errors)


def _breaches(m: Mandate, cash: int, pos: dict, marks: dict, ins: dict, banned: set) -> dict:
    """Map (rule, key) -> contributing instruments."""
    nav = cash + sum(q * marks[i] for i, q in pos.items())
    found: dict = {}
    held = {i: q * marks[i] for i, q in pos.items() if q}
    if cash < 0:
        found["NO_LEVERAGE", "*"] = set(held)
    for i, q in pos.items():
        if q < 0:
            found["NO_SHORT", i] = {i}
    if nav <= 0:
        return found
    for i in held:
        x = ins[i]
        checks = {
            "FIRM_RESTRICTED": i in banned,
            "CLIENT_EXCLUSION": x.sector in m.excluded_sectors,
            "RISK_SUITABILITY": x.risk_rating > m.max_risk_rating,
            "ACCREDITATION": x.accredited_only and not m.accredited,
            "HORIZON": x.min_horizon > m.horizon,
        }
        # Report the first failing eligibility rule, matching the published precedence.
        first = next((name for name, bad in checks.items() if bad), None)
        if first:
            found[first, i] = {i}

    def over(amount: int, limit: int, scale: int) -> bool:
        """True when amount / nav exceeds limit / scale."""
        return amount * scale > limit * nav

    by_issuer: dict = defaultdict(set)
    by_sector: dict = defaultdict(set)
    for i in held:
        by_issuer[ins[i].issuer].add(i)
        if not ins[i].diversified:
            by_sector[ins[i].sector].add(i)
    for issuer, ids in by_issuer.items():
        single = {i for i in ids if not ins[i].diversified}
        if single and over(sum(held[i] for i in single), m.issuer_cap, 10_000):
            found["ISSUER_CAP", issuer] = single
        if single != ids and over(sum(held[i] for i in ids), m.diversified_cap, 10_000):
            found["ISSUER_TOTAL_CAP", issuer] = ids
    for sector, ids in by_sector.items():
        if over(sum(held[i] for i in ids), m.sector_cap, 10_000):
            found["SECTOR_CAP", sector] = ids
    eq = {i for i in held if ins[i].asset_class == "EQUITY"}
    if over(sum(held[i] for i in eq), m.equity_cap, 10_000):
        found["EQUITY_CAP", "*"] = eq
    if over(sum(v * ins[i].risk_rating for i, v in held.items()), m.risk_budget, 100):
        found["RISK_BUDGET", "*"] = set(held)
    if cash * 10_000 < m.cash_floor * nav:
        found["CASH_FLOOR", "*"] = set(held)
    return found


def _check_day(rep: AuditReport, body: dict, source, previous: dict) -> None:
    """The ledger's view of the day must match the source data it claims to describe."""
    day, marks, tradable = body["day"], body["marks"], set(body["tradable"])

    def bad(what: str) -> None:
        rep.integrity_errors.append(f"day {day}: {what}")

    if set(body["restricted"]) != source.restricted:
        bad("restricted list differs from source events")
    if body["ratings"] != source.ratings or body["amendments"] != source.amendments:
        bad("re-ratings or mandate amendments differ from source events")
    for iid, raw in source.prices.items():
        mark, last = marks.get(iid), previous.get(iid)
        valid = raw is not None and raw > 0
        if mark is None or (mark != last and mark != raw):
            bad(f"mark for {iid} is not traceable to the price feed")
        ordinary = valid and last is not None and abs(raw / last - 1) <= MAX_UNCONFIRMED_MOVE
        if ordinary and mark != raw:
            bad(f"valid price for {iid} was not used")
        if iid in tradable and (not valid or mark != raw or iid in source.halted):
            bad(f"{iid} marked tradable while halted or unpriced")
        if ordinary and iid not in source.halted and iid not in tradable:
            bad(f"{iid} wrongly marked untradable")


def audit(records: list[dict], data: Dataset) -> AuditReport:
    """Re-verify a ledger against the source dataset. An incomplete ledger never passes."""
    rep = AuditReport()
    ins, mans = dict(data.instruments), dict(data.mandates)
    cash = {c: m.initial_cash for c, m in mans.items()}
    pos: dict = {c: {} for c in mans}
    basis: dict = {c: {} for c in mans}
    loss_day: dict = {c: {} for c in mans}
    seen: set = set()
    prev = "0" * 64
    day, marks, tradable, banned = -1, {}, set(), set()
    volume: dict = defaultdict(int)
    sides: dict = {}
    is_open, closed = False, 0
    previous: dict = {}
    for row in data.warmup:
        previous.update({i: p for i, p in row.prices.items() if p is not None and p > 0})

    for rec in records:
        body = rec["body"]
        blob = json.dumps(body, sort_keys=True, separators=(",", ":"))
        prev = hashlib.sha256((prev + blob).encode()).hexdigest()
        if prev != rec["hash"]:
            rep.integrity_errors.append(f"hash chain broken on day {body.get('day')}")
            prev = rec["hash"]
        if body["t"] == "day":
            if is_open or body["day"] != closed or closed >= len(data.days):
                rep.integrity_errors.append(f"day {body['day']} is out of sequence")
                break
            is_open = True
            _check_day(rep, body, data.days[closed], previous)
            day, marks = body["day"], body["marks"]
            previous = marks
            tradable, banned = set(body["tradable"]), set(body["restricted"])
            for iid, rating in body["ratings"].items():
                ins[iid] = replace(ins[iid], risk_rating=rating)
            for cid, changes in body["amendments"].items():
                mans[cid] = replace(mans[cid], **changes)
            volume.clear()
            sides.clear()
            for c in mans:
                for rule, _ in _breaches(mans[c], cash[c], pos[c], marks, ins, banned):
                    rep.passive_detected[rule] += 1
        elif not is_open or body["day"] != day:
            rep.integrity_errors.append(f"{body['t']} record outside its trading day")
            break
        elif body["t"] == "basket":
            c = body["cid"]
            rep.baskets += 1
            before = _breaches(mans[c], cash[c], pos[c], marks, ins, banned)
            bought = False
            for oid, iid, side, qty, price, cost in body["fills"]:
                rep.fills += 1
                tag = f"day {day} {c} {side} {qty} {iid}"
                if oid in seen:
                    rep.integrity_errors.append(f"double fill {oid}")
                seen.add(oid)
                if iid not in tradable:
                    rep.active_breaches.append(f"{tag}: not tradable")
                fee = -(-qty * price * ins[iid].cost_bps // 10_000)
                if price != marks[iid] or qty <= 0 or cost != fee:
                    rep.integrity_errors.append(f"{tag}: bad price, quantity or cost")
                if sides.setdefault((c, iid), side) != side:
                    rep.active_breaches.append(f"{tag}: same-day round trip")
                volume[iid, side] += qty
                if volume[iid, side] * 10_000 > ins[iid].adv * ADV_PARTICIPATION_BPS:
                    rep.active_breaches.append(f"{tag}: liquidity participation exceeded")
                held = pos[c].get(iid, 0)
                if side == "BUY":
                    bought = True
                    if iid in loss_day[c] and day - loss_day[c][iid] <= WASH_SALE_DAYS:
                        rep.active_breaches.append(f"{tag}: wash sale")
                    total = held * basis[c].get(iid, 0) + qty * price
                    basis[c][iid] = -(-total // (held + qty))
                    pos[c][iid] = held + qty
                    cash[c] -= qty * price + cost
                else:
                    if qty > held:
                        rep.active_breaches.append(f"{tag}: short sale")
                    if price < basis[c].get(iid, 0):
                        loss_day[c][iid] = day
                    pos[c][iid] = held - qty
                    cash[c] += qty * price - cost
                    if pos[c][iid] == 0:
                        del pos[c][iid]
            after = _breaches(mans[c], cash[c], pos[c], marks, ins, banned)
            offenders = set().union(*before.values()) if before else set()
            curing = not bought and any(f[1] in offenders for f in body["fills"])
            for key in after:
                hard = key[0] in ("NO_LEVERAGE", "NO_SHORT")
                if bought or hard or (key not in before and not curing):
                    rep.active_breaches.append(f"day {day} {c}: {key[0]} {key[1]} after basket")
                elif key not in before:
                    rep.cost_side_effects += 1
        elif body["t"] == "eod":
            is_open, closed = False, closed + 1
            if set(body["nav"]) != set(mans):
                rep.integrity_errors.append(f"day {day}: closing NAV missing accounts")
                continue
            for c in mans:
                rep.account_days += 1
                for key, ids in _breaches(mans[c], cash[c], pos[c], marks, ins, banned).items():
                    # Curable if some contributor could still be sold today within liquidity limits.
                    curable = any(
                        i in tradable and sides.get((c, i)) != "BUY"
                        and (volume[i, "SELL"] + 1) * 10_000 <= ins[i].adv * ADV_PARTICIPATION_BPS
                        for i in ids)
                    if curable:
                        rep.eod_breaches.append(f"day {day} {c}: {key[0]} {key[1]}")
                    else:
                        rep.unremediable += 1
                if body["nav"][c] != cash[c] + sum(q * marks[i] for i, q in pos[c].items()):
                    rep.integrity_errors.append(f"day {day} {c}: NAV does not reconcile")
    if is_open or closed != len(data.days):
        rep.integrity_errors.append(f"incomplete ledger: {closed} of {len(data.days)} days closed")
    return rep
