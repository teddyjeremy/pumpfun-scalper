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

class EventIntegrityAudit:
    """Audits feed-level duplicate and ordering properties; does not reorder events."""
    def __init__(self, capacity: int=200_000):
        if capacity < 1: raise ValueError("capacity must be positive")
        self.capacity=capacity
        self.seen: OrderedDict[tuple[str,int],None]=OrderedDict()
        self.last_slot: int|None=None
        self.last_received_ms: int|None=None
        self.counts={}
        self.records=[]
        self.total_events=0

    def ingest(self, e: Envelope):
        issues=[]
        if not e.signature: issues.append("missing_signature")
        if e.slot is None or e.slot < 0: issues.append("missing_or_invalid_slot")
        if e.received_ms < 0: issues.append("invalid_receive_time")
        if e.event_index < 0: issues.append("invalid_event_index")
        if not e.event_type: issues.append("missing_event_type")
        key=(e.signature,e.event_index)
        if e.signature and key in self.seen:
            issues.append("duplicate_event")
        if e.slot is not None and self.last_slot is not None and e.slot < self.last_slot:
            issues.append("slot_regression")
        if self.last_received_ms is not None and e.received_ms < self.last_received_ms:
            issues.append("receive_time_regression")
        if e.signature and key not in self.seen:
            self.seen[key]=None
            if len(self.seen)>self.capacity:
                self.seen.popitem(last=False)
        if e.slot is not None and (self.last_slot is None or e.slot>self.last_slot):
            self.last_slot=e.slot
        if self.last_received_ms is None or e.received_ms>self.last_received_ms:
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
