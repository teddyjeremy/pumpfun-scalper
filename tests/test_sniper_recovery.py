import pytest
from pumpbot.sniper_recovery import validate_recovered_event, recovered_event_to_dict

def sample():
    return {"signature":"signature-abc","slot":123,"transaction_index":7,
        "provider":"rpc-provider","fetched_at_ms":2000,"chain_time_ms":1000,
        "event_index":0,"event_type":"trade","mint":"mint-abc","payload":{"side":"buy"}}

def test_non_causal_recovery_metadata():
    out=recovered_event_to_dict(validate_recovered_event(sample()))
    assert out["provenance"]=="delayed_recovery" and out["causal_eligible"] is False
    assert out["signature"]=="signature-abc"

@pytest.mark.parametrize("field",["signature","slot","provider","fetched_at_ms","event_index","event_type","payload"])
def test_required_fields(field):
    r=sample(); r.pop(field)
    with pytest.raises(ValueError): validate_recovered_event(r)

@pytest.mark.parametrize("field,value",[("slot",-1),("fetched_at_ms",-1),("event_index",-1),("slot",True)])
def test_invalid_nonnegative_integer(field,value):
    r=sample(); r[field]=value
    with pytest.raises(ValueError): validate_recovered_event(r)

def test_non_mapping_payload():
    r=sample(); r["payload"]=[]
    with pytest.raises(ValueError): validate_recovered_event(r)
