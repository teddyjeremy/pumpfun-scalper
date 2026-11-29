"""Provenance-aware schema for delayed transaction recovery; never feeds strategy signals."""
from __future__ import annotations
from dataclasses import dataclass
from typing import Any

@dataclass(frozen=True)
class RecoveredEvent:
    signature: str
    slot: int
    transaction_index: int | None
    provider: str
    fetched_at_ms: int
    chain_time_ms: int | None
    event_index: int
    event_type: str
    mint: str | None
    payload: dict[str, Any]
    provenance: str = "delayed_recovery"
    causal_eligible: bool = False

def validate_recovered_event(record: dict[str, Any]) -> RecoveredEvent:
    """Validate provenance and normalize a recovered event as non-causal."""
    required = ("signature", "slot", "provider", "fetched_at_ms", "event_index", "event_type", "payload")
    missing = [k for k in required if k not in record or record[k] is None]
    if missing:
        raise ValueError("missing recovery fields: " + ", ".join(missing))
    for key in ("signature", "provider", "event_type"):
        if not isinstance(record[key], str) or not record[key].strip():
            raise ValueError(f"{key} must be a non-empty string")
    for key in ("slot", "fetched_at_ms", "event_index"):
        if not isinstance(record[key], int) or isinstance(record[key], bool) or record[key] < 0:
            raise ValueError(f"{key} must be a non-negative integer")
    for key in ("transaction_index", "chain_time_ms"):
        value = record.get(key)
        if value is not None and (not isinstance(value, int) or isinstance(value, bool) or value < 0):
            raise ValueError(f"{key} must be a non-negative integer or null")
    if not isinstance(record["payload"], dict):
        raise ValueError("payload must be a mapping")
    return RecoveredEvent(record["signature"], record["slot"], record.get("transaction_index"),
        record["provider"], record["fetched_at_ms"], record.get("chain_time_ms"),
        record["event_index"], record["event_type"], record.get("mint"),
        dict(record["payload"]), "delayed_recovery", False)

def recovered_event_to_dict(event: RecoveredEvent) -> dict[str, Any]:
    """Serialize while preserving explicit exclusion from forward causal input."""
    return {"signature": event.signature, "slot": event.slot,
        "transaction_index": event.transaction_index, "provider": event.provider,
        "fetched_at_ms": event.fetched_at_ms, "chain_time_ms": event.chain_time_ms,
        "event_index": event.event_index, "event_type": event.event_type,
        "mint": event.mint, "payload": event.payload,
        "provenance": "delayed_recovery", "causal_eligible": False}
