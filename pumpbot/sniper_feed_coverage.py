"""Cross-provider intake reconciliation. Reports observed coverage, never claims completeness."""
from __future__ import annotations
from collections import defaultdict, OrderedDict


class FeedCoverage:
    def __init__(self, capacity: int = 100_000):
        if capacity < 1:
            raise ValueError("capacity must be positive")
        self.capacity = capacity
        self.signatures = OrderedDict()  # signature -> record
        self.endpoint_slots = defaultdict(lambda: {"min_slot": None, "max_slot": None, "notifications": 0})
        self.endpoint_signature_counts = defaultdict(int)
        self.duplicates_cross_provider = 0
        self.evictions = 0

    def observe(self, endpoint: str, signature: str, slot: int | None, event_count: int = 0):
        if not endpoint or not signature:
            return {"status": "untracked", "reason": "endpoint_or_signature_missing"}
        stats = self.endpoint_slots[endpoint]
        stats["notifications"] += 1
        if slot is not None and slot >= 0:
            stats["min_slot"] = slot if stats["min_slot"] is None else min(stats["min_slot"], slot)
            stats["max_slot"] = slot if stats["max_slot"] is None else max(stats["max_slot"], slot)
        self.endpoint_signature_counts[endpoint] += 1
        record = self.signatures.get(signature)
        if record is None:
            record = {"slot": slot, "providers": {}, "event_count_by_provider": {}}
            self.signatures[signature] = record
            status = "first_observation"
        elif endpoint in record["providers"]:
            status = "duplicate_same_provider"
        else:
            self.duplicates_cross_provider += 1
            status = "cross_provider_match"
        record["providers"][endpoint] = slot
        record["event_count_by_provider"][endpoint] = event_count
        self.signatures.move_to_end(signature)
        if len(self.signatures) > self.capacity:
            self.signatures.popitem(last=False)
            self.evictions += 1
        return {"status": status, "signature": signature, "slot": slot,
                "providers_seen": sorted(record["providers"])}

    def report(self):
        return {"retained_signatures": len(self.signatures), "capacity": self.capacity,
                "evicted_signatures": self.evictions, "cross_provider_matches": self.duplicates_cross_provider,
                "endpoint_slot_ranges": {k: dict(v) for k, v in self.endpoint_slots.items()},
                "endpoint_signature_counts": dict(self.endpoint_signature_counts),
                "completeness_claim": False,
                "limitations": ["slot ranges are observations, not proofs of slot completeness",
                               "retention is bounded; old signatures are evicted",
                               "signature matching cannot detect transactions unseen by all providers"]}
