from pumpbot.feed import Feed


def test_feed_dedupe_and_snapshot_counts():
    f = Feed(["wss://example.invalid"], lambda *args: None)
    assert f._dedupe("sig1")
    assert not f._dedupe("sig1")
    assert f.duplicates == 0  # duplicate metric increments in notification handling
    f.signatures = 1
    f.decoded_events = 2
    f.notification_count = 2
    snap = f.snapshot()
    assert snap["unique_signatures"] == 1
    assert snap["decoded_events"] == 2
    assert snap["notifications"] == 2


def test_feed_telemetry_callback_receives_record():
    records = []
    f = Feed(["wss://example.invalid"], lambda *args: None, on_telemetry=records.append)
    f._telemetry("endpoint", "disconnected", error_type="TestError", retry_seconds=1)
    assert records[0]["endpoint"] == "endpoint"
    assert records[0]["status"] == "disconnected"
    assert records[0]["error_type"] == "TestError"


def test_signature_payload_classification_uses_decoded_event_payloads():
    f = Feed(["wss://example.invalid"], lambda *args: None)
    first_events = [("trade", {"mint": "M", "sol_amount": 100, "user": "buyer"})]
    changed_events = [("trade", {"mint": "M", "sol_amount": 200, "user": "buyer"})]
    first = f._payload_fingerprint(first_events)
    changed = f._payload_fingerprint(changed_events)
    assert f._classify_signature("sig1", first, len(first_events)) == "new"
    assert f._classify_signature("sig1", first, len(first_events)) == "duplicate"
    assert f._classify_signature("sig1", changed, len(changed_events)) == "conflict"


def test_signature_with_no_decoded_events_can_be_upgraded_by_second_provider():
    f = Feed(["wss://example.invalid"], lambda *args: None)
    empty = f._payload_fingerprint([])
    decoded_events = [("trade", {"mint": "M", "sol_amount": 100, "user": "buyer"})]
    decoded = f._payload_fingerprint(decoded_events)
    assert f._classify_signature("sig1", empty, 0) == "new"
    assert f._classify_signature("sig1", decoded, len(decoded_events)) == "upgrade"
    assert f.upgraded_signatures == 0  # metric increments in notification handling
    assert f._classify_signature("sig1", decoded, len(decoded_events)) == "duplicate"
