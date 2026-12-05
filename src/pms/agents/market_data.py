"""Validates the raw feed. Bad ticks never reach valuation or trading."""
from __future__ import annotations

MAX_MOVE = 0.35        # a one-day move beyond this must be confirmed before it is accepted


class MarketDataAgent:
    def __init__(self) -> None:
        self.marks: dict[str, int] = {}
        self._suspect: dict[str, int] = {}
        self.quarantined = 0

    def ingest(self, raw: dict[str, int | None], halted: set[str]) -> frozenset[str]:
        """Update accepted marks and return the instruments that may be traded today."""
        tradable = set()
        for iid, price in raw.items():
            last = self.marks.get(iid)
            if price is None or price <= 0:
                self._suspect.pop(iid, None)   # confirmation must come from consecutive prints
                self.quarantined += 1
                continue
            if last is not None and abs(price / last - 1) > MAX_MOVE:
                prior = self._suspect.get(iid)
                if prior is None or abs(price / prior - 1) > MAX_MOVE:
                    self._suspect[iid] = price
                    self.quarantined += 1
                    continue
            self._suspect.pop(iid, None)
            self.marks[iid] = price
            if iid not in halted:
                tradable.add(iid)
        return frozenset(tradable)
