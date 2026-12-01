from pumpbot.forward_recovery import ForwardSlotRecovery


def test_recovery_capacity_can_be_sized_for_high_volume_observation():
    recovery = ForwardSlotRecovery(
        "test-key", lambda *args: None,
        fetcher=lambda *args, **kwargs: {},
        max_pending_slots=8192,
        max_fetch_concurrency=16,
        retained_signatures=500000,
        retained_slots=100000,
    )
    assert recovery.queue.maxsize == 8192
    assert recovery.max_fetch_concurrency == 16
    assert recovery.retained_signatures == 500000
    assert recovery.retained_slots == 100000
