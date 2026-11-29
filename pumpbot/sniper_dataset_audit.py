"""Integrity-only audit for canonical event datasets; does not assess strategies."""
from __future__ import annotations
from collections import Counter
from typing import Any

IDENTITY=("signature","event_index","event_type")

def audit_records(records:list[dict[str,Any]])->dict[str,Any]:
    """Summarize quality flags without repairing, ordering, or inferring missing data."""
    if not isinstance(records,list):
        raise ValueError("records must be a list")
    issues=Counter()
    seen=set()
    providers=Counter()
    provenance=Counter()
    slots=[]
    forward=0
    causal=0
    for i,r in enumerate(records):
        if not isinstance(r,dict):
            issues["non_mapping_record"]+=1
            continue
        for k in ("signature","slot","event_index","event_type"):
            if k not in r or r[k] is None: issues["missing_"+k]+=1
        prov=r.get("provenance")
        provenance[str(prov or "missing")] +=1
        if prov not in ("forward_observation","delayed_recovery","offline_import"):
            issues["unknown_or_missing_provenance"]+=1
        if prov=="forward_observation":
            forward+=1
            if r.get("observed_at_ms") is None: issues["forward_missing_observation_time"]+=1
            if r.get("causal_eligible") is not True: issues["forward_not_causal_eligible"]+=1
        else:
            if r.get("causal_eligible") is True: issues["non_forward_marked_causal"]+=1
        if r.get("transaction_index") is None: issues["missing_transaction_index"]+=1
        key=tuple(r.get(k) for k in IDENTITY)
        if all(v is not None for v in key):
            if key in seen: issues["duplicate_identity"]+=1
            seen.add(key)
        if isinstance(r.get("slot"),int) and not isinstance(r.get("slot"),bool) and r["slot"]>=0:
            slots.append(r["slot"])
        else: issues["invalid_slot"]+=1
        provider=r.get("provider")
        if isinstance(provider,str) and provider.strip(): providers[provider]+=1
        else: issues["missing_provider"]+=1
        observed=r.get("observed_at_ms")
        chain=r.get("chain_time_ms")
        if observed is not None and (not isinstance(observed,int) or isinstance(observed,bool) or observed<0):
            issues["invalid_observation_timestamp"]+=1
        if chain is not None and (not isinstance(chain,int) or isinstance(chain,bool) or chain<0):
            issues["invalid_chain_timestamp"]+=1
        if isinstance(observed,int) and isinstance(chain,int) and observed<chain:
            issues["observation_before_chain_timestamp"]+=1
    return {
        "record_count":len(records),
        "valid_mapping_count":len(records)-issues["non_mapping_record"],
        "forward_observation_count":forward,
        "provenance_counts":dict(provenance),
        "provider_counts":dict(providers),
        "slot_min":min(slots) if slots else None,
        "slot_max":max(slots) if slots else None,
        "issue_counts":dict(sorted(issues.items())),
        "quality_flags_present":bool(issues),
        "completeness_proven":False,
        "statement":"This audit flags observed data issues only; it cannot prove feed completeness, causality, or correctness.",
    }
