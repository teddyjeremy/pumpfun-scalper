"""Crash-aware transaction dispatch ledger for paper-feed callbacks.

A transaction is claimed before downstream dispatch. A crash after claim but
before completion leaves an ambiguous record; it is quarantined and never
automatically replayed. This is fail-closed (may lose an event batch) rather
than pretending partial callbacks are atomic. Single-process coordinator only.
"""
from __future__ import annotations

import hashlib
import json
import os
from collections import OrderedDict


class TransactionDispatchLedger:
    def __init__(self, path: str, *, capacity: int = 100_000):
        if not path or capacity < 1:
            raise ValueError("path and positive capacity required")
        self.path = path
        self.capacity = capacity
        self.records: OrderedDict[str, dict] = OrderedDict()
        if os.path.exists(path):
            with open(path, encoding="utf8") as f:
                raw = json.load(f)
            if not isinstance(raw, dict) or raw.get("schema_version") != 1 or not isinstance(raw.get("records"), dict):
                raise ValueError("invalid dispatch ledger")
            for key, record in raw["records"].items():
                if not isinstance(key, str) or not isinstance(record, dict) or record.get("state") not in ("claimed", "completed", "conflict", "quarantined"):
                    raise ValueError("invalid dispatch ledger record")
                digest = record.get("digest")
                if not isinstance(digest, str) or len(digest) != 64:
                    raise ValueError("invalid dispatch ledger digest")
                self.records[key] = record
            # Any claim left behind by a previous process is ambiguous: callback\n            # effects may have happened before the crash. Quarantine on startup.\n            stale_claims = [key for key, rec in self.records.items() if rec["state"] == "claimed"]\n            for key in stale_claims:\n                self.records[key]["state"] = "quarantined"\n            if stale_claims:\n                self._persist()\n            if len(self.records) > capacity:
                raise ValueError("ledger exceeds configured capacity; explicit reconciliation required")

    @staticmethod
    def digest(payload) -> str:
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode()
        return hashlib.sha256(encoded).hexdigest()

    def _persist(self):
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf8") as f:
            json.dump({"schema_version": 1, "records": dict(self.records)}, f,
                      sort_keys=True, allow_nan=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.path)

    def claim(self, signature: str, payload) -> str:
        if not isinstance(signature, str) or not signature:
            raise ValueError("signature is required")
        digest = self.digest(payload)
        previous = self.records.get(signature)
        if previous:
            if previous["digest"] != digest:
                self.records[signature] = {"digest": previous["digest"], "state": "conflict"}
                self._persist()
                return "conflict"
            return previous["state"]
        if len(self.records) >= self.capacity:
            return "capacity_exhausted"
        self.records[signature] = {"digest": digest, "state": "claimed"}
        self._persist()
        return "claimed"

    def complete(self, signature: str, payload):
        digest = self.digest(payload)
        record = self.records.get(signature)
        if not record or record["digest"] != digest or record["state"] != "claimed":
            raise ValueError("completion requires matching claimed record")
        self.records[signature] = {"digest": digest, "state": "completed"}
        self._persist()
