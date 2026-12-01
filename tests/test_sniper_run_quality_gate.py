from scripts.sniper_run_quality_gate import quality_errors


def complete_recovery():
    return {
        "drain_timed_out": False,
        "unresolved_slots_at_shutdown": [],
        "overflow_backlog": [],
        "failed_reconciliation_ranges": [],
        "automatic_reconciliation_pending": [],
        "pending_slots": [],
        "prefetch_tasks_at_shutdown": 0,
        "terminal_fetch_failures": 0,
        "dispatch_failures": 0,
        "highest_notified_slot": 500,
        "last_recovered_slot": 500,
    }


def test_quality_gate_accepts_complete_confirmed_slot_capture():
    assert quality_errors(complete_recovery(), [{"execution_status": "applied", "feed_age_seconds": 2.2}]) == []


def test_quality_gate_rejects_unresolved_slots_and_timeout():
    report = complete_recovery()
    report["drain_timed_out"] = True
    report["unresolved_slots_at_shutdown"] = [498, 499]
    errors = quality_errors(report)
    assert any("drain" in item for item in errors)
    assert any("2 confirmed slots" in item for item in errors)


def test_quality_gate_rejects_incomplete_recovery_watermark():
    report = complete_recovery()
    report["last_recovered_slot"] = 499
    assert any("did not reach highest notified slot" in item for item in quality_errors(report))


def test_quality_gate_rejects_stale_strategy_dispatch():
    errors = quality_errors(complete_recovery(), [
        {"execution_status": "applied", "feed_age_seconds": 4.5},
    ])
    assert any("stale confirmed transactions" in item for item in errors)
