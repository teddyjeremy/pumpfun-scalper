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


def test_signature_payload_classification_distinguishes_exact_and_conflicting_duplicates():
    f = Feed(["wss://example.invalid"], lambda *args: None)
    first = f._payload_fingerprint(["Program data: abc"])
    changed = f._payload_fingerprint(["Program data: xyz"])
    assert f._classify_signature("sig1", first) == "new"
    assert f._classify_signature("sig1", first) == "duplicate"
    assert f._classify_signature("sig1", changed) == "conflict"
