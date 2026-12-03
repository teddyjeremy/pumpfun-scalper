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



def test_complete_transaction_payload_upgrades_partial_logs_and_logs_cannot_replace_it():
    f = Feed(["wss://mainnet.helius-rpc.com"], lambda *args: None)
    partial = f._payload_fingerprint([("trade", {"mint": "M", "user": "buyer-a"})])
    complete = f._payload_fingerprint([
        ("create", {"mint": "M", "creator": "creator"}),
        ("trade", {"mint": "M", "user": "buyer-a"}),
        ("trade", {"mint": "M", "user": "buyer-b"}),
    ])
    assert f._classify_signature("sig-cpi", partial, 1, "logs") == "new"
    assert f._classify_signature("sig-cpi", complete, 3, "transaction") == "upgrade"
    assert f._classify_signature("sig-cpi", partial, 1, "logs") == "superseded"


def test_empty_enhanced_notification_does_not_discard_decoded_logs():
    f = Feed(["wss://mainnet.helius-rpc.com"], lambda *args: None)
    empty = f._payload_fingerprint([])
    decoded = f._payload_fingerprint([("trade", {"mint": "M", "user": "buyer"})])
    assert f._classify_signature("sig-empty", empty, 0, "transaction") == "new"
    assert f._classify_signature("sig-empty", decoded, 1, "logs") == "upgrade"


def test_transaction_notification_uses_full_inner_instruction_decoder():
    from pumpbot.feed import Feed
    from pumpbot.events import events_from_transaction
    from tests.test_pumpix_events import _trade_event, MINT, P
    import base58
    from pumpbot.events import ANCHOR_EVENT_IX_TAG

    raw_event = _trade_event()
    transaction = {
        "transaction": {
            "message": {
                "accountKeys": [{"pubkey": PUMP_PROGRAM_ID}],
                "instructions": [],
            }
        },
        "meta": {
            "err": None,
            "loadedAddresses": {"writable": [], "readonly": []},
            "innerInstructions": [{
                "index": 0,
                "instructions": [{
                    "programIdIndex": 0,
                    "accounts": [],
                    "data": base58.b58encode(ANCHOR_EVENT_IX_TAG + raw_event).decode(),
                }],
            }],
            "logMessages": [],
        },
    }
    message = {"method": "transactionNotification", "params": {"result": {
        "signature": "full-cpi-signature", "slot": 123, "transaction": transaction,
    }}}
    signature, slot, events, source = Feed._decode_notification(message)
    assert signature == "full-cpi-signature"
    assert slot == 123
    assert source == "transaction"
    assert len(events) == 1 and events[0][0] == "trade"
    assert events[0][1]["mint"] == MINT


def test_enhanced_subscription_is_only_attempted_for_helius_hosts():
    assert Feed._is_helius_endpoint("wss://mainnet.helius-rpc.com/?api-key=x")
    assert Feed._is_helius_endpoint("wss://devnet.helius-rpc.com")
    assert not Feed._is_helius_endpoint("wss://rpc.example.com")
