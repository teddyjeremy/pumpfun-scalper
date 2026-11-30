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


def test_audit_record_retention_is_bounded_but_total_count_tracks():
    a=EventIntegrityAudit(capacity=2)
    for i in range(3):
        a.ingest(Envelope(f"s{i}",i+1,i+1,0,"trade"))
    report=a.report()
    assert report["events_seen"]==3
    assert report["records_retained"]==2
    assert [r["envelope"]["signature"] for r in report["records"]]==["s1","s2"]


def test_conflicting_duplicate_event_payload_is_distinguished():
    a = EventIntegrityAudit()
    first = Envelope("sig", 1, 100, 0, "trade", "mint", "digest-a", "endpoint-a")
    conflict = Envelope("sig", 1, 101, 0, "trade", "mint", "digest-b", "endpoint-b")
    assert a.ingest(first)["issues"] == []
    assert "conflicting_duplicate_event" in a.ingest(conflict)["issues"]

def test_invalid_event_type_and_wrong_numeric_types_are_flagged():
    a = EventIntegrityAudit()
    record = a.ingest(Envelope("sig", True, True, False, "unknown"))
    assert set(record["issues"]) == {
        "missing_or_invalid_slot", "invalid_receive_time",
        "invalid_event_index", "invalid_event_type",
    }


def test_envelope_metadata_types_are_validated():
    a = EventIntegrityAudit()
    e = Envelope("sig", 1, 100, 0, "trade", mint=123, payload_digest=None, source_endpoint=9)
    assert set(a.ingest(e)["issues"]) == {
        "invalid_mint", "invalid_payload_digest", "invalid_source_endpoint"
    }
