import pytest
from pumpbot.sniper_canonical import normalize_event, ordering_key, to_dict
def base():
 return {"signature":"sig","slot":10,"transaction_index":2,"event_index":0,"event_type":"trade","mint":"mint","chain_time_ms":1000,"observed_at_ms":1100,"provider":"p","payload":{"side":"buy"}}
def test_forward(): 
 e=normalize_event(base()); assert e.causal_eligible and to_dict(e)["signature"]=="sig"
def test_recovery_noncausal():
 r=base();r["provenance"]="delayed_recovery";r["causal_eligible"]=True
 assert not normalize_event(r).causal_eligible
def test_offline_import_noncausal():
 r=base();r["provenance"]="offline_import";assert not normalize_event(r).causal_eligible
@pytest.mark.parametrize("field",["signature","slot","event_index","event_type","payload"])
def test_missing(field):
 r=base();r.pop(field)
 with pytest.raises(ValueError):normalize_event(r)
@pytest.mark.parametrize("field,value",[("slot",-1),("event_index",True),("transaction_index",-1),("chain_time_ms",-1),("observed_at_ms",-1)])
def test_bad_integer(field,value):
 r=base();r[field]=value
 with pytest.raises(ValueError):normalize_event(r)
def test_forward_requires_observation_timestamp():
 r=base();r.pop("observed_at_ms")
 with pytest.raises(ValueError):normalize_event(r)
def test_unknown_provenance():
 r=base();r["provenance"]="retroactive_guess"
 with pytest.raises(ValueError):normalize_event(r)
def test_unknown_tx_index_sorts_after_known():
 a=normalize_event(base());r=base();r["transaction_index"]=None;r["signature"]="other";b=normalize_event(r)
 assert ordering_key(a)<ordering_key(b)
