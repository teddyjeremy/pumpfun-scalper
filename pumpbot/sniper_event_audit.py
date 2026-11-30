"""Integrity auditing for forward Sniper event envelopes. No signal or execution logic."""
from __future__ import annotations
from collections import OrderedDict
from dataclasses import dataclass, asdict

@dataclass
class Envelope:
    signature: str
    slot: int | None
    received_ms: int
    event_index: int
    event_type: str
    mint: str | None = None
    payload_digest: str = ""
    source_endpoint: str = ""

class EventIntegrityAudit:
    """Audits feed-level duplicate and ordering properties; does not reorder events."""
    def __init__(self, capacity: int=200_000):
        if capacity < 1: raise ValueError("capacity must be positive")
        self.capacity=capacity
        self.seen: OrderedDict[tuple[str,int],str]=OrderedDict()
        self.last_slot: int|None=None
        self.last_received_ms: int|None=None
        self.counts={}
        self.records=[]
        self.total_events=0

    def ingest(self, e: Envelope):
        issues=[]
        if not isinstance(e.signature, str) or not e.signature: issues.append("missing_signature")
        if not isinstance(e.slot, int) or isinstance(e.slot, bool) or e.slot < 0: issues.append("missing_or_invalid_slot")
        if not isinstance(e.received_ms, int) or isinstance(e.received_ms, bool) or e.received_ms < 0: issues.append("invalid_receive_time")
        if not isinstance(e.event_index, int) or isinstance(e.event_index, bool) or e.event_index < 0: issues.append("invalid_event_index")
        if not isinstance(e.event_type, str) or not e.event_type: issues.append("missing_event_type")
        elif e.event_type not in ("create", "trade", "complete"): issues.append("invalid_event_type")
        if not isinstance(e.payload_digest, str): issues.append("invalid_payload_digest")
        if not isinstance(e.source_endpoint, str): issues.append("invalid_source_endpoint")
        if e.mint is not None and not isinstance(e.mint, str): issues.append("invalid_mint")
        key=(e.signature,e.event_index)
        previous_digest = self.seen.get(key) if e.signature and isinstance(e.event_index, int) else None
        if previous_digest is not None:
            if e.payload_digest and previous_digest and e.payload_digest != previous_digest:
                issues.append("conflicting_duplicate_event")
            else:
                issues.append("duplicate_event")
        if isinstance(e.slot, int) and not isinstance(e.slot, bool) and e.slot >= 0 and self.last_slot is not None and e.slot < self.last_slot:
            issues.append("slot_regression")
        if isinstance(e.received_ms, int) and not isinstance(e.received_ms, bool) and e.received_ms >= 0 and self.last_received_ms is not None and e.received_ms < self.last_received_ms:
            issues.append("receive_time_regression")
        if e.signature and isinstance(e.event_index, int) and not isinstance(e.event_index, bool) and key not in self.seen:
            self.seen[key]=e.payload_digest or ""
            if len(self.seen)>self.capacity:
                self.seen.popitem(last=False)
        if isinstance(e.slot, int) and not isinstance(e.slot, bool) and e.slot >= 0 and (self.last_slot is None or e.slot>self.last_slot):
            self.last_slot=e.slot
        if isinstance(e.received_ms, int) and not isinstance(e.received_ms, bool) and e.received_ms >= 0 and (self.last_received_ms is None or e.received_ms>self.last_received_ms):
            self.last_received_ms=e.received_ms
        for issue in issues: self.counts[issue]=self.counts.get(issue,0)+1
        record={"envelope":asdict(e),"issues":issues}
        self.total_events += 1
        self.records.append(record)
        if len(self.records) > self.capacity:
            self.records.pop(0)
        return record

    def report(self):
        return {"events_seen":self.total_events,"records_retained":len(self.records),"issue_counts":dict(sorted(self.counts.items())),
                "records":self.records}
