from scripts.sniper_run_quality_gate import quality_errors, quality_warnings


def recovery_report():
    return {
        "drain_timed_out": True,
        "unresolved_slots_at_shutdown": [498, 499],
        "overflow_backlog": [501, 502],
        "failed_reconciliation_ranges": [],
        "nonblocking_gap_ranges": [[400, 500]],
        "automatic_reconciliation_pending": [],
        "pending_slots": [503],
        "prefetch_tasks_at_shutdown": 1,
        "terminal_fetch_failures": 0,
        "dispatch_failures": 0,
        "highest_notified_slot": 600,
        "last_recovered_slot": 500,
    }


def processed_dispatches():
    return [
        {
            "signature": "sig-1",
            "source_mode": "processed_websocket",
            "execution_status": "applied",
            "feed_age_seconds": 1.2,
            "processing_feed_age_seconds": 1.3,
        },
        {
            "signature": "sig-2",
            "source_mode": "processed_websocket",
            "execution_status": "applied",
            "feed_age_seconds": 2.0,
            "processing_feed_age_seconds": 2.1,
        },
    ]


def observer_report():
    return {
        "source_mode": "processed_websocket",
        "processed_feed_errors": 0,
        "observer_poisoned": False,
    }


def test_quality_gate_accepts_fast_paper_path_with_canonical_recovery_warnings():
    report = recovery_report()
    events = [{"signature": "sig-1"}, {"signature": "sig-2"}]
    report_observer = {**observer_report(), "applied_transactions": 2}
    assert quality_errors(report, processed_dispatches(), report_observer, events) == []
    warnings = quality_warnings(report)
    assert any("canonical slots remain unresolved" in item for item in warnings)
    assert any("large websocket reconnect gaps" in item for item in warnings)


def test_quality_gate_rejects_missing_processed_feed_dispatch():
    assert any(
        "no processed-websocket" in item
        for item in quality_errors(recovery_report(), [], observer_report())
    )


def test_quality_gate_rejects_failed_processed_feed_transaction():
    rows = processed_dispatches()
    rows.append({
        "source_mode": "processed_websocket",
        "execution_status": "failed",
        "feed_age_seconds": 0.5,
        "processing_feed_age_seconds": 0.6,
    })
    assert any(
        "failed observer application" in item
        for item in quality_errors(recovery_report(), rows, observer_report())
    )


def test_quality_gate_rejects_stale_source_or_processing_age():
    rows = processed_dispatches()
    rows[0]["processing_feed_age_seconds"] = 4.5
    assert any(
        "exceeded the freshness limit" in item
        for item in quality_errors(recovery_report(), rows, observer_report())
    )


def test_quality_gate_rejects_poisoned_or_erroring_observer():
    report = observer_report()
    report["processed_feed_errors"] = 1
    report["observer_poisoned"] = True
    errors = quality_errors(recovery_report(), processed_dispatches(), report)
    assert any("callback errors" in item for item in errors)
    assert any("poisoned" in item for item in errors)



def test_quality_gate_warns_on_feed_disconnects_and_conflicting_payloads():
    warnings = quality_warnings(
        {},
        [
            {"status": "disconnected"} for _ in range(12)
        ] + [
            {"status": "conflicting_duplicate_signature"} for _ in range(3)
        ] + [
            {"status": "signature_payload_upgraded"} for _ in range(2)
        ],
    )
    assert any("12 websocket disconnects" in item for item in warnings)
    assert any("3 conflicting decoded payloads" in item for item in warnings)
    assert any("2 empty notifications were upgraded" in item for item in warnings)


def test_quality_gate_rejects_missing_exact_processed_event_journal():
    errors = quality_errors(recovery_report(), processed_dispatches(), observer_report(), [])
    assert any("exact processed-event journal" in item for item in errors)


def test_quality_gate_rejects_dispatch_without_exact_payload_and_count_mismatch():
    report = {**observer_report(), "applied_transactions": 3}
    errors = quality_errors(
        recovery_report(), processed_dispatches(), report, [{"signature": "sig-1"}]
    )
    assert any("lack exact event journal rows" in item for item in errors)
    assert any("does not match dispatch journal" in item for item in errors)


def test_quality_gate_rejects_processed_event_dispatch_clock_mismatch():
    rows = processed_dispatches()
    events = [
        {"signature": "sig-1", "decision_received_ms": 1000},
        {"signature": "sig-2", "decision_received_ms": 2000},
    ]
    assert any(
        "disagree with exact processed-event decision timestamps" in item
        for item in quality_errors(
            recovery_report(), rows, {**observer_report(), "applied_transactions": 2}, events
        )
    )
