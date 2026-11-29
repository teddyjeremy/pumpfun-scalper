from pumpbot.sniper_event_audit import Envelope, EventIntegrityAudit

def test_duplicate_signature_event_index():
    a=EventIntegrityAudit()
    assert a.ingest(Envelope("sig",1,100,0,"trade"))["issues"]==[]
    assert "duplicate_event" in a.ingest(Envelope("sig",1,101,0,"trade"))["issues"]

def test_slot_and_receive_regression_flagged_not_reordered():
    a=EventIntegrityAudit()
    a.ingest(Envelope("s1",10,100,0,"trade"))
    r=a.ingest(Envelope("s2",9,99,0,"trade"))
    assert set(r["issues"])=={"slot_regression","receive_time_regression"}
    assert [x["envelope"]["signature"] for x in a.report()["records"]]==["s1","s2"]

def test_missing_fields_and_negative_index():
    a=EventIntegrityAudit()
    r=a.ingest(Envelope("",None,-1,-2,""))
    assert set(r["issues"])=={"missing_signature","missing_or_invalid_slot","invalid_receive_time","invalid_event_index","missing_event_type"}

def test_capacity_eviction_is_bounded():
    a=EventIntegrityAudit(capacity=1)
    a.ingest(Envelope("one",1,1,0,"trade"))
    a.ingest(Envelope("two",2,2,0,"trade"))
    assert len(a.seen)==1
