"""Canonical normalized transaction/event record schema for offline Sniper research."""
from __future__ import annotations
from dataclasses import dataclass, asdict
from typing import Any
@dataclass(frozen=True)
class CanonicalEvent:
    signature:str; slot:int; transaction_index:int|None; event_index:int; event_type:str
    mint:str|None; chain_time_ms:int|None; observed_at_ms:int|None; provider:str|None
    provenance:str; payload:dict[str,Any]; causal_eligible:bool
def normalize_event(record:dict[str,Any])->CanonicalEvent:
    if not isinstance(record,dict): raise ValueError("record must be a mapping")
    for k in ("signature","slot","event_index","event_type","payload"):
        if k not in record or record[k] is None: raise ValueError(f"missing required field: {k}")
    for k in ("signature","event_type"):
        if not isinstance(record[k],str) or not record[k].strip(): raise ValueError(f"{k} must be non-empty")
    if not isinstance(record["payload"],dict): raise ValueError("payload must be a mapping")
    for k in ("slot","event_index"):
        v=record[k]
        if not isinstance(v,int) or isinstance(v,bool) or v<0: raise ValueError(f"{k} must be non-negative integer")
    for k in ("transaction_index","chain_time_ms","observed_at_ms"):
        v=record.get(k)
        if v is not None and (not isinstance(v,int) or isinstance(v,bool) or v<0): raise ValueError(f"{k} must be non-negative integer or null")
    prov=record.get("provenance","forward_observation")
    if prov not in {"forward_observation","delayed_recovery","offline_import"}: raise ValueError("unsupported provenance label")
    if prov=="forward_observation" and record.get("observed_at_ms") is None: raise ValueError("forward observations require observed_at_ms")
    eligible=prov=="forward_observation" and record.get("causal_eligible",True) is True
    return CanonicalEvent(record["signature"],record["slot"],record.get("transaction_index"),record["event_index"],record["event_type"],record.get("mint"),record.get("chain_time_ms"),record.get("observed_at_ms"),record.get("provider"),prov,dict(record["payload"]),eligible)
def to_dict(event:CanonicalEvent)->dict[str,Any]: return asdict(event)
def ordering_key(event:CanonicalEvent)->tuple[int,int,int,str]:
    txi=event.transaction_index if event.transaction_index is not None else 2**63-1
    return (event.slot,txi,event.event_index,event.signature)
