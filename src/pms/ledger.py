"""Single-writer, append-only, hash-chained ledger. Accepts only gate-signed approvals."""
from __future__ import annotations

import hashlib
import json
import threading

from .domain import Account
from .gate import Approval, ComplianceGate, apply_fill

GENESIS = "0" * 64


class LedgerError(RuntimeError):
    pass


def chain_hash(prev: str, body: dict) -> str:
    blob = json.dumps(body, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256((prev + blob).encode()).hexdigest()


class Ledger:
    def __init__(self, gate: ComplianceGate, accounts: dict[str, Account]) -> None:
        self._gate = gate
        self._lock = threading.Lock()
        self._seen: set[str] = set()
        self.accounts = accounts
        self.records: list[dict] = []
        self.head = GENESIS

    def append(self, body: dict) -> None:
        self.head = chain_hash(self.head, body)
        self.records.append({"body": body, "hash": self.head})

    def new_day(self, body: dict) -> None:
        with self._lock:
            for a in self.accounts.values():
                a.traded_today.clear()
                a.version += 1  # approvals never survive a price change
            self.append(body)

    def commit(self, approval: Approval, kind: str) -> None:
        """Atomic compare-and-swap on the account version: no double fill, no stale approval."""
        with self._lock:
            if not self._gate.verify(approval):
                raise LedgerError("approval signature invalid")
            acct = self.accounts[approval.cid]
            if acct.version != approval.version:
                raise LedgerError("stale approval")
            ids = [f.order_id for f in approval.fills]
            if self._seen.intersection(ids):
                raise LedgerError("order already filled")
            for f in approval.fills:
                apply_fill(acct, f, approval.day)
            self._seen.update(ids)
            acct.version += 1
            self.append({"t": "basket", "day": approval.day, "cid": approval.cid, "kind": kind,
                         "fills": [[f.order_id, f.iid, f.side, f.qty, f.price, f.cost]
                                   for f in approval.fills]})
