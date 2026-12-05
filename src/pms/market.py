"""Seeded scenario generator and the portable on-disk dataset format.

Any dataset in this format can be replayed (`--data DIR`), so evaluators can supply their own
prices, universe, clients and events.
"""
from __future__ import annotations

import csv
import json
import math
import random
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .domain import ALT, CREDIT, EQUITY, GOVT, Instrument, Mandate

SECTORS = ("TECH", "BANKS", "ENERGY", "PHARMA", "CONSUMER", "INDUSTRIAL", "TOBACCO", "DEFENCE")
TRADING_DAYS = 504
AMENDABLE = frozenset({"max_risk_rating", "horizon", "issuer_cap", "diversified_cap", "sector_cap",
                       "equity_cap", "risk_budget", "cash_floor", "excluded_sectors", "accredited"})
WARMUP = 60


@dataclass
class Day:
    prices: dict[str, int | None]
    halted: set[str] = field(default_factory=set)
    restricted: set[str] = field(default_factory=set)
    ratings: dict[str, int] = field(default_factory=dict)          # re-ratings effective today
    amendments: dict[str, dict] = field(default_factory=dict)      # client mandate changes


@dataclass
class Dataset:
    instruments: dict[str, Instrument]
    mandates: dict[str, Mandate]
    warmup: list[Day]
    days: list[Day]


def _instruments(rng: random.Random, n_stocks: int) -> list[Instrument]:
    out = []
    for k in range(n_stocks):
        sector = SECTORS[k % len(SECTORS)]
        out.append(Instrument(f"EQ{k:03d}", f"CORP{k:03d}", sector, EQUITY, rng.randint(4, 6),
                              False, False, 1, rng.randint(1_000_000, 8_000_000), rng.randint(5, 15)))
    for k in range(4):
        out.append(Instrument(f"IDX{k}", f"FUNDHOUSE{k}", "DIVERSIFIED", EQUITY, 4, True, False, 1,
                              rng.randint(4_000_000, 9_000_000), 4))
    for k in range(5):
        out.append(Instrument(f"GOV{k}", f"SOVEREIGN{k}", "SOVEREIGN", GOVT, 1 + (k > 2), True, False,
                              0, rng.randint(5_000_000, 9_000_000), 2))
    for k in range(8):
        out.append(Instrument(f"CRD{k}", f"CREDITCO{k}", SECTORS[k % 6], CREDIT, 2 + k % 3, False, False,
                              1 + k % 3, rng.randint(800_000, 3_000_000), 8))
    for k in range(4):
        out.append(Instrument(f"ALT{k}", f"PRIVATE{k}", "ALTERNATIVE", ALT, 6 + k % 2, False, True,
                              5, rng.randint(300_000, 900_000), 30))
    return out


PROFILES = {  # name: (max rating, equity cap, risk budget, cash floor, issuer, diversified, sector)
    "CONSERVATIVE": (4, 3000, 250, 500, 500, 2500, 1500),
    "BALANCED": (5, 6000, 380, 300, 800, 3000, 2500),
    "GROWTH": (6, 8000, 470, 200, 1000, 3500, 3000),
    "AGGRESSIVE": (7, 9500, 560, 100, 1200, 4000, 3500),
}


def _mandates(rng: random.Random, n: int) -> list[Mandate]:
    out = []
    for k in range(n):
        name = rng.choice(list(PROFILES))
        rating, eq, budget, floor, issuer, diversified, sector = PROFILES[name]
        jitter = lambda x: int(x * rng.uniform(0.85, 1.1))  # every client is distinct
        excluded = frozenset(rng.sample(("TOBACCO", "DEFENCE", "ENERGY", "BANKS"), rng.choice((0, 0, 1, 2))))
        out.append(Mandate(
            f"C{k:03d}", name, rng.randint(25, 2000) * 1_000_000, rating,
            name in ("GROWTH", "AGGRESSIVE") and rng.random() < 0.6, rng.choice((2, 3, 5, 7, 10)),
            excluded, jitter(issuer), jitter(diversified), jitter(sector), min(9800, jitter(eq)),
            jitter(budget), jitter(floor)))
    return out


def generate(seed: int, n_clients: int = 50, n_days: int = TRADING_DAYS, n_stocks: int = 40,
             stress: float = 1.0) -> Dataset:
    """Correlated regime-switching factor model with jumps, crashes and operational events."""
    rng = random.Random(seed)
    instruments = _instruments(rng, n_stocks)
    mandates = _mandates(rng, n_clients)
    beta = {i.iid: {EQUITY: rng.uniform(0.7, 1.4), GOVT: -0.05, CREDIT: rng.uniform(0.1, 0.4),
                    ALT: rng.uniform(1.2, 1.8)}[i.asset_class] for i in instruments}
    idio = {i.iid: {EQUITY: rng.uniform(0.008, 0.022), GOVT: 0.0028, CREDIT: 0.004,
                    ALT: 0.025}[i.asset_class] * (0.35 if i.diversified and i.asset_class == EQUITY else 1)
            for i in instruments}
    drift = {i.iid: 0.00004 + 0.00004 * i.risk_rating + rng.gauss(0, 0.0002) for i in instruments}
    price = {i.iid: float(rng.randint(2_000, 60_000)) for i in instruments}
    rating = {i.iid: i.risk_rating for i in instruments}
    halted: dict[str, int] = {}
    banned: dict[str, int] = {}
    stressed = False
    total = WARMUP + n_days
    crashes = {WARMUP + int(n_days * f) for f in (0.22, 0.61)}
    days: list[Day] = []
    for t in range(total):
        stressed = rng.random() < (0.93 if stressed else 0.015 * stress)
        market = rng.gauss(-0.0012 if stressed else 0.0004, 0.022 if stressed else 0.0075)
        if t in crashes:
            market -= 0.08 * stress
        sector = {s: rng.gauss(0, 0.006) for s in SECTORS}
        live = t >= WARMUP
        day = Day({})
        for ins in instruments:
            i = ins.iid
            r = drift[i] + beta[i] * market + sector.get(ins.sector, 0) * (ins.asset_class == EQUITY)
            r += rng.gauss(0, idio[i])
            if rng.random() < 0.0015 * stress and ins.asset_class in (EQUITY, ALT) and not ins.diversified:
                r += rng.choice((-1, 1)) * rng.uniform(0.08, 0.22)
            price[i] = max(100.0, price[i] * math.exp(max(-0.3, min(0.3, r))))
            observed: int | None = round(price[i])
            if live and rng.random() < 0.0008 * stress:     # corrupt tick
                observed = rng.choice((None, 0, -observed, observed * 100))
            day.prices[i] = observed
        if live:
            if rng.random() < 0.05 * stress:
                halted[rng.choice(instruments).iid] = rng.randint(1, 6)
            if rng.random() < 0.025 * stress:
                banned[rng.choice(instruments).iid] = rng.randint(10, 60)
            if rng.random() < 0.03 * stress:
                x = rng.choice([i for i in instruments if i.asset_class in (EQUITY, CREDIT)])
                rating[x.iid] = max(1, min(7, rating[x.iid] + rng.choice((-1, 1, 1))))
                day.ratings[x.iid] = rating[x.iid]
            if rng.random() < 0.02 * stress:
                m = rng.choice(mandates)
                day.amendments[m.cid] = rng.choice((
                    {"max_risk_rating": rng.randint(3, 6)},
                    {"equity_cap": rng.randint(2000, 8000)},
                    {"cash_floor": rng.randint(300, 2500)},
                    {"horizon": rng.choice((1, 3, 8))},
                ))
        day.halted = set(halted)
        day.restricted = set(banned)
        for book in (halted, banned):
            for key in list(book):
                book[key] -= 1
                if book[key] <= 0:
                    del book[key]
        days.append(day)
    return Dataset({i.iid: i for i in instruments}, {m.cid: m for m in mandates},
                   days[:WARMUP], days[WARMUP:])


def save(data: Dataset, folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "instruments.json").write_text(
        json.dumps([asdict(i) for i in data.instruments.values()], indent=1) + "\n")
    clients = [asdict(m) | {"excluded_sectors": sorted(m.excluded_sectors)} for m in data.mandates.values()]
    (folder / "clients.json").write_text(json.dumps(clients, indent=1) + "\n")
    every = data.warmup + data.days
    ids = sorted(data.instruments)
    with (folder / "prices.csv").open("w", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(["day", *ids])
        for n, d in enumerate(every):
            w.writerow([n - len(data.warmup), *("" if d.prices[i] is None else d.prices[i] for i in ids)])
    events = {str(n): {"halted": sorted(d.halted), "restricted": sorted(d.restricted),
                       "ratings": d.ratings, "amendments": d.amendments}
              for n, d in enumerate(data.days) if d.halted or d.restricted or d.ratings or d.amendments}
    (folder / "events.json").write_text(json.dumps(events, indent=1, sort_keys=True) + "\n")


class DatasetError(ValueError):
    """The input is ambiguous or unsafe. Guessing could silently drop a client restriction."""


def _require(ok: bool, message: str) -> None:
    if not ok:
        raise DatasetError(message)


def _price(cell: str) -> int | None:
    """Integer cents ("1234" or "1234.0"). Anything else is a corrupt tick for the feed agent."""
    whole, _, fraction = (cell or "").strip().partition(".")
    if fraction.strip("0"):
        return None
    try:
        return int(whole)
    except ValueError:
        return None


def _is_int(x, low: int, high: int = 10**18) -> bool:
    return type(x) is int and low <= x <= high


def _check_field(name: str, value, owner: str) -> None:
    if name == "excluded_sectors":
        ok = isinstance(value, (list, frozenset)) and all(isinstance(x, str) for x in value)
    elif name in ("accredited", "diversified", "accredited_only"):
        ok = type(value) is bool
    elif name in ("max_risk_rating", "risk_rating"):
        ok = _is_int(value, 1, 7)
    elif name == "initial_cash":
        ok = _is_int(value, 1)
    elif name in ("issuer_cap", "diversified_cap", "sector_cap", "equity_cap", "cash_floor"):
        ok = _is_int(value, 0, 10_000)
    elif name == "cost_bps":
        ok = _is_int(value, 0, 1000)
    elif name in ("horizon", "min_horizon", "adv", "risk_budget"):
        ok = _is_int(value, 0)
    else:
        ok = isinstance(value, str) and bool(value)
    _require(ok, f"{owner}: invalid {name} = {value!r}")


def _records(path: Path, kind, key: str) -> dict:
    out = {}
    for row in json.loads(path.read_text(encoding="utf-8-sig")):
        _require(isinstance(row, dict) and set(row) == set(kind.__dataclass_fields__),
                 f"{path.name}: fields must be exactly {sorted(kind.__dataclass_fields__)}")
        for name, value in row.items():
            _check_field(name, value, f"{path.name} {row[key]}")
        _require(row[key] not in out, f"{path.name}: duplicate id {row[key]}")
        if "excluded_sectors" in row:
            row = row | {"excluded_sectors": frozenset(row["excluded_sectors"])}
        out[row[key]] = kind(**row)
    _require(bool(out), f"{path.name} is empty")
    return out


def _event(entry: dict, day: str, instruments: dict, mandates: dict) -> dict:
    _require(set(entry) <= {"halted", "restricted", "ratings", "amendments"},
             f"events.json day {day}: unknown event type")
    for kind in ("halted", "restricted", "ratings"):
        unknown = set(entry.get(kind, ())) - set(instruments)
        _require(not unknown, f"events.json day {day}: unknown instrument in {kind}: {sorted(unknown)}")
    for iid, rating in entry.get("ratings", {}).items():
        _check_field("risk_rating", rating, f"events.json day {day} {iid}")
    for cid, changes in entry.get("amendments", {}).items():
        _require(cid in mandates and set(changes) <= AMENDABLE,
                 f"events.json day {day}: unsupported amendment for {cid}: {sorted(changes)}")
        for name, value in changes.items():
            _check_field(name, value, f"events.json day {day} {cid}")
    return entry


def load(folder: Path) -> Dataset:
    """Load and validate a dataset directory; raises DatasetError with an actionable message."""
    instruments = _records(folder / "instruments.json", Instrument, "iid")
    mandates = _records(folder / "clients.json", Mandate, "cid")
    events = json.loads((folder / "events.json").read_text(encoding="utf-8-sig"))
    with (folder / "prices.csv").open(newline="", encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    _require(bool(rows) and set(rows[0]) == {"day", *instruments},
             "prices.csv columns must be 'day' plus every instrument id")
    numbers = [int(r["day"]) for r in rows]
    _require(numbers == list(range(numbers[0], numbers[0] + len(numbers))),
             "prices.csv days must be consecutive and in ascending order")
    _require(numbers[0] < 0 <= numbers[-1], "need warm-up rows (negative day) and trading rows from day 0")
    unknown = set(events) - {str(n) for n in numbers if n >= 0}
    _require(not unknown, f"events.json refers to days with no prices: {sorted(unknown)[:5]}")
    warmup, days = [], []
    for n, row in zip(numbers, rows):
        row.pop("day")
        _require(None not in row, f"prices.csv day {n}: too many columns")
        e = _event(events.get(str(n), {}), str(n), instruments, mandates) if n >= 0 else {}
        day = Day({i: _price(v) for i, v in row.items()}, set(e.get("halted", ())),
                  set(e.get("restricted", ())), e.get("ratings", {}), e.get("amendments", {}))
        (warmup if n < 0 else days).append(day)
    _require(all((p or 0) > 0 for p in warmup[0].prices.values()),
             "the first warm-up row needs a valid price for every instrument")
    return Dataset(instruments, mandates, warmup, days)
