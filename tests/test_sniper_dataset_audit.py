import pytest
from pumpbot.sniper_dataset_audit import audit_records

def sample():
    return {"signature":"s","slot":5,"event_index":1,"event_type":"trade",
            "transaction_index":0,"provider":"p","provenance":"forward_observation",
            "observed_at_ms":100,"chain_time_ms":90,"causal_eligible":True}

def test_clean_record_summary():
    report=audit_records([sample()])
    assert report["record_count"]==1 and not report["issue_counts"]
    assert report["completeness_proven"] is False

def test_duplicate_identity_detected():
    r=sample()
    report=audit_records([r,r.copy()])
    assert report["issue_counts"]["duplicate_identity"]==1

def test_recovered_event_causal_flag_detected():
    r=sample();r["provenance"]="delayed_recovery";r["causal_eligible"]=True
    assert audit_records([r])["issue_counts"]["non_forward_marked_causal"]==1

def test_forward_missing_observation_time_and_index():
    r=sample();r.pop("observed_at_ms");r.pop("transaction_index")
    flags=audit_records([r])["issue_counts"]
    assert flags["forward_missing_observation_time"]==1
    assert flags["missing_transaction_index"]==1

def test_invalid_record_shape_and_timestamp():
    report=audit_records([None,{"slot":True,"observed_at_ms":-1}])
    assert report["issue_counts"]["non_mapping_record"]==1
    assert report["issue_counts"]["invalid_slot"]==1

def test_reject_non_list():
    with pytest.raises(ValueError): audit_records({})
