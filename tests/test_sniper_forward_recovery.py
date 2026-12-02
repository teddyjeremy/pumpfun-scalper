import asyncio

from pumpbot import forward_recovery


def _transaction(signature):
    return {
        "transaction": {"signatures": [signature]},
        "meta": {"logMessages": None, "innerInstructions": [{"index": 0, "instructions": []}]},
    }


def test_confirmed_slot_dispatches_cpi_only_transactions_in_block_order(monkeypatch):
    decoded = {
        "mint": "mint",
        "timestamp": 100,
        "virtual_sol_reserves": 10,
        "virtual_token_reserves": 20,
    }
    monkeypatch.setattr(
        forward_recovery, "events_from_transaction",
        lambda tx: [("create", {**decoded, "mint": tx["transaction"]["signatures"][0]})],
    )
    seen = []
    block = {"transactions": [_transaction("sig-b"), _transaction("sig-a")]}

    def fetcher(slot, api_key, delay_seconds=0):
        assert slot == 77
        assert api_key == "test-key"
        return block

    async def scenario():
        coordinator = forward_recovery.ForwardSlotRecovery(
            "test-key", lambda *args: seen.append(args), fetcher=fetcher,
        )
        coordinator.enqueue([], "sig-a", 77, 10.0, "provider-a")
        coordinator.enqueue([], "sig-b", 77, 9.0, "provider-b")
        assert coordinator.queue.qsize() == 1
        worker = asyncio.create_task(coordinator.run())
        await asyncio.wait_for(coordinator.queue.join(), timeout=2)
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)
        report = await coordinator.stop()
        assert report["slots_recovered"] == 1
        assert report["events_dispatched"] == 2

    asyncio.run(scenario())
    assert [args[1] for args in seen] == ["sig-b", "sig-a"]
    assert seen[0][4] == "provider-b"
    assert seen[0][5]["transaction_index"] == 0
    assert seen[1][5]["transaction_index"] == 1
    assert seen[1][5]["order_source"] == "helius_getBlock_confirmed"


def test_failed_confirmed_slot_is_quarantined_and_worker_survives(monkeypatch):
    monkeypatch.setattr(forward_recovery, "events_from_transaction", lambda tx: [("create", {"mint": "mint"})])
    telemetry = []
    seen = []

    def fetcher(slot, api_key, delay_seconds=0):
        if slot == 10:
            raise RuntimeError("not confirmed")
        return {"transactions": [_transaction("sig-ok")]}

    async def scenario():
        coordinator = forward_recovery.ForwardSlotRecovery(
            "test-key", lambda *args: seen.append(args),
            telemetry=telemetry.append, fetcher=fetcher,
            max_fetch_attempts=2, retry_base_seconds=0,
        )
        coordinator.enqueue([], "sig-fail", 10, 1.0)
        coordinator.enqueue([], "sig-ok", 11, 2.0)
        worker = asyncio.create_task(coordinator.run())
        await asyncio.wait_for(coordinator.queue.join(), timeout=2)
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)
        report = await coordinator.stop()
        assert report["fetch_failures"] == 1
        assert report["fetch_retry_attempts"] == 1
        assert report["terminal_fetch_failures"] == 1
        assert report["slots_recovered"] == 1

    asyncio.run(scenario())
    assert [item[1] for item in seen] == ["sig-ok"]
    assert any(item["status"] == "confirmed_block_fetch_retry" for item in telemetry)
    assert any(item["status"] == "confirmed_block_fetch_failed" for item in telemetry)



def test_confirmed_slot_fetch_retries_and_recovers_on_transient_error(monkeypatch):
    monkeypatch.setattr(forward_recovery, "events_from_transaction", lambda tx: [("create", {"mint": "mint"})])
    seen = []
    telemetry = []
    attempts = 0

    def fetcher(slot, api_key, delay_seconds=0):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("temporary RPC failure")
        return {"transactions": [_transaction("sig-recovered")]}

    async def scenario():
        coordinator = forward_recovery.ForwardSlotRecovery(
            "test-key", lambda *args: seen.append(args),
            telemetry=telemetry.append, fetcher=fetcher,
            max_fetch_attempts=3, retry_base_seconds=0,
        )
        coordinator.enqueue([], "sig-recovered", 12, 1.0)
        worker = asyncio.create_task(coordinator.run())
        await asyncio.wait_for(coordinator.queue.join(), timeout=2)
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)
        report = await coordinator.stop()
        assert report["fetch_retry_attempts"] == 1
        assert report["slots_recovered"] == 1
        assert report["terminal_fetch_failures"] == 0

    asyncio.run(scenario())
    assert attempts == 2
    assert [item[1] for item in seen] == ["sig-recovered"]
    assert any(item["status"] == "confirmed_block_fetch_retry" for item in telemetry)


def test_recovery_queue_is_bounded_and_reports_overflow():
    telemetry = []

    async def scenario():
        coordinator = forward_recovery.ForwardSlotRecovery(
            "test-key", lambda *args: None, telemetry=telemetry.append,
            fetcher=lambda *args, **kwargs: {"transactions": []},
            max_pending_slots=1,
        )
        coordinator.enqueue([], "sig-1", 1, 1.0)
        coordinator.enqueue([], "sig-2", 2, 2.0)
        assert coordinator.queue.qsize() == 1
        report = await coordinator.stop()
        assert report["queue_overflow"] == 1
        assert report["queued_slots_at_shutdown"] == [1]

    asyncio.run(scenario())
    assert any(item["status"] == "slot_queue_overflow" for item in telemetry)

def test_failed_chain_transaction_is_never_dispatched(monkeypatch):
    monkeypatch.setattr(
        forward_recovery, "events_from_transaction",
        lambda tx: [("create", {"mint": tx["transaction"]["signatures"][0]})],
    )
    seen = []

    async def scenario():
        block = {"transactions": [
            {**_transaction("sig-failed"), "meta": {"err": {"InstructionError": [0, "Custom"]}}},
            _transaction("sig-success"),
        ]}
        coordinator = forward_recovery.ForwardSlotRecovery(
            "test-key", lambda *args: seen.append(args),
            fetcher=lambda *args, **kwargs: block,
        )
        coordinator.enqueue([], "sig-failed", 90, 1.0)
        worker = asyncio.create_task(coordinator.run())
        await asyncio.wait_for(coordinator.queue.join(), timeout=2)
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)

    asyncio.run(scenario())
    assert [item[1] for item in seen] == ["sig-success"]


def test_dispatch_failure_quarantines_slot_and_worker_continues(monkeypatch):
    monkeypatch.setattr(
        forward_recovery, "events_from_transaction",
        lambda tx: [("create", {"mint": tx["transaction"]["signatures"][0]})],
    )
    seen = []
    telemetry = []

    def dispatch(events, signature, *args):
        if signature == "sig-bad":
            raise ValueError("test dispatch failure")
        seen.append(signature)

    def fetcher(slot, api_key, delay_seconds=0):
        signature = "sig-bad" if slot == 91 else "sig-good"
        return {"transactions": [_transaction(signature)]}

    async def scenario():
        coordinator = forward_recovery.ForwardSlotRecovery(
            "test-key", dispatch, telemetry=telemetry.append, fetcher=fetcher,
        )
        coordinator.enqueue([], "sig-bad", 91, 1.0)
        coordinator.enqueue([], "sig-good", 92, 2.0)
        worker = asyncio.create_task(coordinator.run())
        await asyncio.wait_for(coordinator.queue.join(), timeout=2)
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)
        report = await coordinator.stop()
        assert report["dispatch_failures"] == 1
        assert report["slots_recovered"] == 1

    asyncio.run(scenario())
    assert seen == ["sig-good"]
    assert any(item["status"] == "canonical_event_dispatch_failed" for item in telemetry)


def test_dispatch_ledger_integrated_skips_duplicate_signature_across_slots(monkeypatch, tmp_path):
    monkeypatch.setattr(forward_recovery, "events_from_transaction", lambda tx: [("create", {"mint": "m"})])
    seen = []
    block = {"transactions": [_transaction("sig-ledger")]}
    async def scenario():
        coordinator = forward_recovery.ForwardSlotRecovery(
            "test-key", lambda *args: seen.append(args),
            fetcher=lambda *args, **kwargs: block,
            ledger_path=str(tmp_path / "dispatch.json"),
        )
        coordinator.enqueue([], "sig-ledger", 101, 1.0)
        worker = asyncio.create_task(coordinator.run())
        await asyncio.wait_for(coordinator.queue.join(), timeout=2)
        coordinator.enqueue([], "sig-ledger", 102, 2.0)
        await asyncio.wait_for(coordinator.queue.join(), timeout=2)
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)
        report = await coordinator.stop()
        assert report["ledger_duplicates"] == 1
    asyncio.run(scenario())
    assert len(seen) == 1


def test_integrated_dispatch_ledger_quarantines_restart_claim(monkeypatch, tmp_path):
    monkeypatch.setattr(forward_recovery, "events_from_transaction", lambda tx: [("create", {"mint": "m"})])
    from pumpbot.transaction_dispatch_ledger import TransactionDispatchLedger
    payload = [{"kind": "create", "event": {"mint": "m"}}]
    path = str(tmp_path / "dispatch.json")
    ledger = TransactionDispatchLedger(path)
    assert ledger.claim("sig-stale", payload) == "claimed"
    seen = []
    async def scenario():
        coordinator = forward_recovery.ForwardSlotRecovery(
            "test-key", lambda *args: seen.append(args),
            fetcher=lambda *args, **kwargs: {"transactions": [_transaction("sig-stale")]},
            ledger_path=path,
        )
        coordinator.enqueue([], "sig-stale", 103, 1.0)
        worker = asyncio.create_task(coordinator.run())
        await asyncio.wait_for(coordinator.queue.join(), timeout=2)
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)
        report = await coordinator.stop()
        assert report["ledger_quarantines"] == 1
    asyncio.run(scenario())
    assert not seen


def test_confirmed_slot_range_helper_sorts_and_validates():
    from pumpbot.slot_order import fetch_confirmed_slots
    import json
    class Response:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def read(self): return json.dumps({"result": [104, 100, 102]}).encode()
    assert fetch_confirmed_slots(100, 104, "key", opener=lambda *a, **k: Response()) == [100, 102, 104]


def test_confirmed_slot_range_helper_rejects_duplicates_and_invalid_bounds():
    from pumpbot.slot_order import fetch_confirmed_slots
    import json, pytest
    class Response:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def read(self): return json.dumps({"result": [100, 100]}).encode()
    with pytest.raises(RuntimeError):
        fetch_confirmed_slots(100, 101, "key", opener=lambda *a, **k: Response())
    with pytest.raises(ValueError):
        fetch_confirmed_slots(True, 101, "key")


def test_coverage_journal_integrated_records_dispatch_success(monkeypatch, tmp_path):
    monkeypatch.setattr(forward_recovery, "events_from_transaction", lambda tx: [("create", {"mint": "m"})])
    async def scenario():
        coordinator = forward_recovery.ForwardSlotRecovery(
            "key", lambda *args: None, fetcher=lambda *args, **kwargs: {"transactions": [_transaction("sig")]},
            coverage_path=str(tmp_path / "coverage.json"),
        )
        coordinator.enqueue([], "sig", 55, 1)
        worker = asyncio.create_task(coordinator.run())
        await asyncio.wait_for(coordinator.queue.join(), timeout=2)
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)
        report = await coordinator.stop()
        assert report["coverage"]["slots"][55] == "complete"
        assert report["coverage"]["watermark"] == 55
    asyncio.run(scenario())


def test_coverage_integrated_quarantines_dispatch_failure(monkeypatch, tmp_path):
    monkeypatch.setattr(forward_recovery, "events_from_transaction", lambda tx: [("create", {"mint": "m"})])
    async def scenario():
        coordinator = forward_recovery.ForwardSlotRecovery(
            "key", lambda *args: (_ for _ in ()).throw(RuntimeError("partial apply")),
            fetcher=lambda *args, **kwargs: {"transactions": [_transaction("sig")]},
            coverage_path=str(tmp_path / "coverage.json"),
        )
        coordinator.enqueue([], "sig", 56, 1)
        worker = asyncio.create_task(coordinator.run())
        await asyncio.wait_for(coordinator.queue.join(), timeout=2)
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)
        report = await coordinator.stop()
        assert report["coverage"]["slots"][56] == "quarantined"
        assert report["coverage"]["watermark"] is None
    asyncio.run(scenario())


def test_explicit_range_reconciliation_discovers_and_queues_slots(monkeypatch):
    from pumpbot import slot_order
    monkeypatch.setattr(slot_order, "fetch_confirmed_slots", lambda start, end, key: [start, start + 2])
    async def scenario():
        coordinator = forward_recovery.ForwardSlotRecovery(
            "test-key", lambda *args: None, fetcher=lambda *a, **k: {"transactions": []},
            max_pending_slots=1,
        )
        report = await coordinator.reconcile_range(200, 202)
        assert report["produced_slots"] == [200, 202]
        assert report["queued"] == 1 and report["deferred"] == 1
        assert coordinator.queue.get_nowait() == 200
        coordinator.queue.task_done()
        assert 202 in coordinator.overflow_backlog
    asyncio.run(scenario())


def test_range_reconciliation_rejects_unbounded_or_invalid_ranges():
    async def scenario():
        coordinator = forward_recovery.ForwardSlotRecovery(
            "test-key", lambda *args: None, fetcher=lambda *a, **k: {"transactions": []},
        )
        import pytest
        with pytest.raises(ValueError):
            await coordinator.reconcile_range(True, 5)
        with pytest.raises(ValueError):
            await coordinator.reconcile_range(1, 1001, max_range=1000)
    asyncio.run(scenario())




def test_ordinary_pump_notification_slot_gaps_do_not_trigger_chain_backfill(monkeypatch):
    from pumpbot import slot_order
    calls = []
    monkeypatch.setattr(
        slot_order, "fetch_confirmed_slots",
        lambda start, end, key: calls.append((start, end)) or list(range(start, end + 1)),
    )
    async def scenario():
        coordinator = forward_recovery.ForwardSlotRecovery(
            "key", lambda *args: None, fetcher=lambda *a, **k: {"transactions": []},
            max_pending_slots=8,
        )
        coordinator.enqueue([], "sig-1", 10, 1.0)
        coordinator.enqueue([], "sig-4", 13, 4.0)
        await asyncio.sleep(0.05)
        assert calls == []
        assert coordinator.queue.qsize() == 2
        assert list(coordinator.queue._queue) == [10, 13]
        await coordinator.stop()
    asyncio.run(scenario())


def test_actual_websocket_reconnect_gap_triggers_bounded_backfill(monkeypatch):
    from pumpbot import slot_order
    calls = []
    monkeypatch.setattr(
        slot_order, "fetch_confirmed_slots",
        lambda start, end, key: calls.append((start, end)) or list(range(start, end + 1)),
    )
    async def scenario():
        coordinator = forward_recovery.ForwardSlotRecovery(
            "key", lambda *args: None, fetcher=lambda *a, **k: {"transactions": []},
            max_pending_slots=8,
        )
        coordinator.enqueue([], "sig-before", 10, 1.0, "provider")
        coordinator.note_feed_reconnect("provider", 10)
        coordinator.enqueue([], "sig-after", 13, 2.0, "provider")
        await asyncio.sleep(0.05)
        assert calls == [(11, 12)]
        assert set(coordinator.queue._queue) == {10, 11, 12, 13}
        await coordinator.stop()
    asyncio.run(scenario())


def test_stop_waits_for_automatic_gap_discovery_and_reports_failure(monkeypatch):
    from pumpbot import slot_order
    events = []
    def fail(start, end, key):
        raise RuntimeError("provider unavailable")
    monkeypatch.setattr(slot_order, "fetch_confirmed_slots", fail)
    async def scenario():
        coordinator = forward_recovery.ForwardSlotRecovery(
            "key", lambda *args: None, fetcher=lambda *a, **k: {"transactions": []},
            telemetry=events.append,
        )
        coordinator.enqueue([], "sig-a", 20, 1.0, "provider")
        coordinator.note_feed_reconnect("provider", 20)
        coordinator.enqueue([], "sig-b", 23, 2.0, "provider")
        report = await coordinator.stop()
        assert report["automatic_reconciliation_pending"] == []
        assert any(item["status"] == "automatic_slot_gap_reconciliation_failed" for item in events)
        assert coordinator._auto_reconcile_tasks == set()
    asyncio.run(scenario())


def test_persisted_failed_gap_barrier_blocks_later_slot_after_restart(tmp_path):
    import json
    from pumpbot.slot_coverage_store import SlotCoverageStore

    path = tmp_path / "coverage.json"
    store = SlotCoverageStore(str(path))
    store.add_failed_range(11, 12)
    store.record(13, "unresolved")
    fetched = []

    async def scenario():
        coordinator = forward_recovery.ForwardSlotRecovery(
            "key", lambda *args: None,
            fetcher=lambda slot, *args, **kwargs: fetched.append(slot) or {"transactions": []},
            coverage_path=str(path), max_pending_slots=4,
        )
        assert coordinator._failed_auto_reconcile_ranges == {(11, 12)}
        worker = asyncio.create_task(coordinator.run())
        await asyncio.sleep(0.05)
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)
        report = await coordinator.stop()
        assert 13 in coordinator.overflow_backlog
        assert 13 not in fetched
        assert report["failed_reconciliation_ranges"] == [(11, 12)]

    asyncio.run(scenario())


def test_graceful_stop_drains_queue_and_overflow_backlog_before_return():
    async def scenario():
        fetched = []
        coordinator = forward_recovery.ForwardSlotRecovery(
            "test-key", lambda *args: None,
            fetcher=lambda slot, *args, **kwargs: fetched.append(slot) or {"transactions": []},
            max_pending_slots=1,
        )
        coordinator.enqueue([], "sig-1", 1, 1.0)
        coordinator.enqueue([], "sig-2", 2, 2.0)
        coordinator.enqueue([], "sig-3", 3, 3.0)
        worker = asyncio.create_task(coordinator.run())
        try:
            await asyncio.sleep(0)
            report = await asyncio.wait_for(
                coordinator.stop(drain_timeout_seconds=2.0), timeout=3.0
            )
            assert fetched == [1, 2, 3]
            assert report["slots_recovered"] == 3
            assert report["overflow_backlog"] == []
            assert report["unresolved_slots_at_shutdown"] == []
            assert report["drain_timed_out"] is False
        finally:
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)

    asyncio.run(scenario())


def test_failed_gap_barrier_keeps_deferred_slot_without_requeue_spin():
    async def scenario():
        coordinator = forward_recovery.ForwardSlotRecovery(
            "test-key", lambda *args: None,
            fetcher=lambda *args, **kwargs: {"transactions": []},
            max_pending_slots=1,
        )
        coordinator._failed_auto_reconcile_ranges.add((10, 12))
        coordinator.enqueue([], "sig-13", 13, 1.0)
        worker = asyncio.create_task(coordinator.run())
        try:
            for _ in range(100):
                if 13 in coordinator.overflow_backlog:
                    break
                await asyncio.sleep(0.01)
            report = await coordinator.stop(drain_timeout_seconds=1.0)
            assert report["overflow_backlog"] == [13]
            assert report["unresolved_slots_at_shutdown"] == [13]
            assert report["drain_timed_out"] is False
        finally:
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)

    asyncio.run(scenario())


def test_confirmed_blocks_prefetch_concurrently_but_dispatch_in_slot_order(monkeypatch):
    import threading
    import time

    monkeypatch.setattr(
        forward_recovery,
        "events_from_transaction",
        lambda tx: [("create", {"mint": tx["transaction"]["signatures"][0]})],
    )
    lock = threading.Lock()
    active = 0
    maximum_active = 0
    dispatched_slots = []

    def fetcher(slot, api_key, delay_seconds=0):
        nonlocal active, maximum_active
        with lock:
            active += 1
            maximum_active = max(maximum_active, active)
        time.sleep(0.05)
        with lock:
            active -= 1
        return {"transactions": [_transaction(f"sig-{slot}")]}

    async def scenario():
        coordinator = forward_recovery.ForwardSlotRecovery(
            "test-key",
            lambda events, signature, slot, *args: dispatched_slots.append(slot),
            fetcher=fetcher,
            max_fetch_concurrency=4,
            max_pending_slots=16,
        )
        for slot in range(100, 106):
            coordinator.enqueue([], f"sig-{slot}", slot, float(slot))
        worker = asyncio.create_task(coordinator.run())
        await asyncio.wait_for(coordinator.queue.join(), timeout=3)
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)
        report = await coordinator.stop()
        assert report["slots_recovered"] == 6
        assert report["prefetch_started"] >= 3

    asyncio.run(scenario())
    assert maximum_active >= 2
    assert dispatched_slots == list(range(100, 106))

def test_deferred_backlog_refills_queue_for_parallel_prefetch():
    import threading
    import time

    lock = threading.Lock()
    active = 0
    max_active = 0

    def fetcher(slot, api_key, delay_seconds=0):
        nonlocal active, max_active
        with lock:
            active += 1
            max_active = max(max_active, active)
        time.sleep(0.025)
        with lock:
            active -= 1
        return {"transactions": []}

    async def scenario():
        coordinator = forward_recovery.ForwardSlotRecovery(
            "test-key", lambda *args: None, fetcher=fetcher,
            max_pending_slots=4, max_fetch_concurrency=4,
        )
        # Simulate out-of-order arrivals: higher slots filled the live queue
        # before older notifications arrived and were placed in the backlog.
        for slot in (20, 21, 22, 23):
            coordinator.queue.put_nowait(slot)
            coordinator.pending_slots.add(slot)
        coordinator.overflow_backlog.update((10, 11))
        worker = asyncio.create_task(coordinator.run())
        await asyncio.wait_for(coordinator.queue.join(), timeout=5)
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)
        report = await coordinator.stop()
        assert report["slots_recovered"] == 6
        assert not report["unresolved_slots_at_shutdown"]
        assert not coordinator.overflow_backlog

    asyncio.run(scenario())
    assert max_active > 1



def test_large_reconnect_gap_is_nonblocking_persisted_and_quality_gated(tmp_path):
    from pumpbot.forward_recovery import ForwardSlotRecovery
    from scripts.sniper_run_quality_gate import quality_warnings

    coverage_path = str(tmp_path / "coverage.json")
    make = lambda: ForwardSlotRecovery(
        "test-key", lambda *args: None,
        fetcher=lambda *args, **kwargs: {"transactions": []},
        max_pending_slots=8,
        max_auto_reconcile_slots=10,
        coverage_path=coverage_path,
    )
    coordinator = make()
    coordinator.note_feed_reconnect("provider", 100)
    coordinator.enqueue([], "sig-resume", 1000, 1.0, "provider")

    # The 899-slot historical outage is recorded, not inserted ahead of the
    # newly resumed live slot in the canonical dispatch queue.
    assert coordinator.queue.get_nowait() == 1000
    assert coordinator.nonblocking_gap_ranges == {(101, 999)}
    assert coordinator._failed_auto_reconcile_ranges == set()
    assert coordinator.coverage.failed_ranges == {(101, 999)}

    restored = make()
    assert restored.nonblocking_gap_ranges == {(101, 999)}
    assert restored._failed_auto_reconcile_ranges == set()
    report = restored.shutdown_report(drain_timed_out=False)
    assert report["nonblocking_gap_ranges"] == [[101, 999]]

    warnings = quality_warnings({
        "drain_timed_out": False,
        "highest_notified_slot": 1000,
        "last_recovered_slot": 1000,
        "nonblocking_gap_ranges": report["nonblocking_gap_ranges"],
    })
    assert any("large websocket reconnect gaps" in warning for warning in warnings)
