"""Core value types. Money is integer cents, limits are integer basis points."""
from __future__ import annotations

from dataclasses import dataclass, field

BPS = 10_000
BUY, SELL = "BUY", "SELL"
EQUITY, GOVT, CREDIT, ALT = "EQUITY", "GOVT", "CREDIT", "ALT"
WASH_SALE_DAYS = 21          # trading days (about 30 calendar days)
ADV_PARTICIPATION_BPS = 1000  # all accounts together may use 10% of daily volume per side


def ceil_div(a: int, b: int) -> int:
    return -(-a // b)


@dataclass(frozen=True)
class Instrument:
    iid: str
    issuer: str
    sector: str
    asset_class: str
    risk_rating: int       # 1 (safest) .. 7
    diversified: bool      # funds and sovereigns: wider issuer cap, no sector cap
    accredited_only: bool
    min_horizon: int       # years
    adv: int               # average daily volume, shares
    cost_bps: int


@dataclass(frozen=True)
class Mandate:
    cid: str
    profile: str
    initial_cash: int      # cents
    max_risk_rating: int
    accredited: bool
    horizon: int
    excluded_sectors: frozenset[str]
    issuer_cap: int        # bps, single-name instruments
    diversified_cap: int   # bps, diversified instruments
    sector_cap: int        # bps
    equity_cap: int        # bps
    risk_budget: int       # NAV-weighted risk rating x 100
    cash_floor: int        # bps


@dataclass(frozen=True)
class Order:
    order_id: str
    iid: str
    side: str
    qty: int


@dataclass(frozen=True)
class Fill:
    order_id: str
    iid: str
    side: str
    qty: int
    price: int
    cost: int


@dataclass(frozen=True)
class Violation:
    rule: str
    key: str                 # instrument, issuer, sector or "*"
    excess: int              # cents by which the limit is exceeded
    members: tuple[str, ...]  # held instruments contributing to the violation


@dataclass
class Account:
    cid: str
    cash: int
    positions: dict[str, int] = field(default_factory=dict)
    avg_cost: dict[str, int] = field(default_factory=dict)
    loss_sale_day: dict[str, int] = field(default_factory=dict)
    traded_today: dict[str, str] = field(default_factory=dict)
    version: int = 0

    def clone(self) -> "Account":
        return Account(self.cid, self.cash, dict(self.positions), dict(self.avg_cost),
                       dict(self.loss_sale_day), dict(self.traded_today), self.version)

    def nav(self, marks: dict[str, int]) -> int:
        return self.cash + sum(q * marks[i] for i, q in self.positions.items())


@dataclass
class DayContext:
    """Everything known at execution time on one trading day."""
    day: int
    marks: dict[str, int]                 # accepted price per instrument, cents
    tradable: frozenset[str]              # not halted and not quarantined
    restricted: frozenset[str]            # firm-wide restricted list
    instruments: dict[str, Instrument]    # with today's risk ratings
    mandates: dict[str, Mandate]          # with today's client amendments
