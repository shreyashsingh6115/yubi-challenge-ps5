"""Online momentum and volatility estimates, plus a market stress regime detector."""
from __future__ import annotations

import math
from collections import deque

LOOKBACK = 60
SKIP = 5


class SignalAgent:
    def __init__(self) -> None:
        self._history: dict[str, deque[int]] = {}
        self.var: dict[str, float] = {}
        self._fast = self._slow = 1e-4

    def observe(self, marks: dict[str, int]) -> None:
        """O(instruments) per day: exponentially weighted updates, no window recomputation."""
        moves = []
        for iid, price in sorted(marks.items()):
            h = self._history.setdefault(iid, deque(maxlen=LOOKBACK))
            if h:
                r = price / h[-1] - 1
                self.var[iid] = 0.94 * self.var.get(iid, r * r) + 0.06 * r * r
                moves.append(r)
            h.append(price)
        if moves:
            sq = (sum(moves) / len(moves)) ** 2
            self._fast = 0.85 * self._fast + 0.15 * sq
            self._slow = 0.99 * self._slow + 0.01 * sq

    def exposure_scale(self) -> float:
        """Risk agent view: shrink gross exposure when short-term variance outruns long-term."""
        ratio = math.sqrt(self._fast / max(self._slow, 1e-12))
        return min(1.0, max(0.4, 1.0 / max(ratio, 1e-9)))

    def score(self, iid: str) -> float:
        """Inverse-volatility weight tilted by skip-week momentum. Strictly positive."""
        h = self._history.get(iid)
        vol = math.sqrt(self.var.get(iid, 4e-4)) + 0.002
        tilt = 0.0
        if h and len(h) > SKIP + 1:
            mom = h[-1 - SKIP] / h[0] - 1
            tilt = math.tanh(mom / (vol * math.sqrt(len(h))))
        return (1.0 + 0.8 * tilt) / vol
